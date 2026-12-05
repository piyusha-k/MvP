"""The GreenVenture agent loop on Google Gemini.

Same behaviour and the same browser events as the Claude loop in agent.py:

    user words -> Gemini (plans, asks, or calls functions) -> run tools -> results -> Gemini -> ... -> spoken answer

The tools, the business-model engine, the citation checks and the system prompt are shared. We own the loop
(automatic function calling is switched off) so every step streams to the screen and the speaker, tools run
next to the session state, and an interrupt never leaves half a turn in the history.

History is stored in `session.messages` as Gemini `Content` objects. Model turns are kept exactly as
received (including thought signatures), which Gemini needs to continue a multi-step tool-calling turn.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, AsyncIterator, Optional

from .agent import FRIENDLY_ERRORS, READ_ONLY_TOOLS, STATEFUL_TOOLS

FRIENDLY_ERRORS = {
    **FRIENDLY_ERRORS,
    "quota": "I've used up today's free Gemini allowance for this model. Turn on billing for the key in Google AI "
             "Studio, choose another model in the settings, or try again tomorrow.",
}
from .config import Settings, settings as default_settings
from .prompts import build_system_prompt
from .session import Session
from .tools import TOOL_SCHEMAS, run_tool, summarise
from .tools.facts import FactStore

GEMINI_OPTIONAL_FEATURES = ("notes", "thinking_level")
BLOCKED_REASONS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}


def gemini_api_key() -> Optional[str]:
    return os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or None


def pick_flash_model(names: list[str]) -> Optional[str]:
    """The newest plain 'gemini-<version>-flash' model in a model list (no lite / image / preview variants)."""
    best: Optional[tuple[tuple[int, ...], str]] = None
    for name in names:
        short = name.split("/")[-1]
        m = re.fullmatch(r"gemini-(\d+(?:\.\d+)*)-flash", short)
        if m:
            version = tuple(int(x) for x in m.group(1).split("."))
            if best is None or version > best[0]:
                best = (version, short)
    return best[1] if best else None


def retry_delay(exc: Exception) -> Optional[float]:
    """Seconds Google asks us to wait after a 429 ('Please retry in 38.6s' / retryDelay '38s'), else None."""
    text = str(exc)
    m = re.search(r"retry in ([0-9.]+)\s*s", text) or re.search(r"retryDelay'?\"?:\s*'?\"?([0-9.]+)s", text)
    if m:
        return float(m.group(1)) + 1.0
    return 20.0 if getattr(exc, "code", None) == 429 else None


class GeminiAgent:
    def __init__(self, facts: FactStore, client: Optional[Any] = None, config: Optional[Settings] = None):
        from google.genai import types

        self.types = types
        self.cfg = config or default_settings
        self.facts = facts
        self.client = client
        self.client_error: Optional[str] = None
        if self.client is None:
            key = gemini_api_key()
            if not key:
                self.client_error = "GEMINI_API_KEY is not set"
            else:
                from google import genai

                self.client = genai.Client(api_key=key)
        self.model = self.cfg.model
        self.model_resolved = False
        self.disabled: set[str] = {"fast", "fallback"}  # Claude-only features, reported as off in /api/health
        if not self.cfg.progress_notes:
            self.disabled.add("notes")
        self.system = build_system_prompt(facts.index_text())
        self.tools = [types.Tool(function_declarations=[
            types.FunctionDeclaration(name=t["name"], description=t["description"],
                                      parameters_json_schema=t["input_schema"])
            for t in TOOL_SCHEMAS
        ])]

    # ------------------------------------------------------------------ request
    def _config(self) -> Any:
        types = self.types
        thinking: dict[str, Any] = {}
        if "notes" not in self.disabled:
            thinking["include_thoughts"] = True  # short progress notes in the activity feed
        if "thinking_level" not in self.disabled and self.cfg.effort in ("low", "medium", "high"):
            thinking["thinking_level"] = self.cfg.effort
        return types.GenerateContentConfig(
            system_instruction=self.system,
            tools=self.tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            max_output_tokens=self.cfg.max_tokens,
            thinking_config=types.ThinkingConfig(**thinking) if thinking else None,
        )

    def _degrade(self, message: str) -> bool:
        remaining = [f for f in GEMINI_OPTIONAL_FEATURES if f not in self.disabled]
        if not remaining:
            return False
        hints = {"notes": ("include_thoughts", "thought"), "thinking_level": ("thinking_level", "thinking level", "thinking")}
        hit = [f for f in remaining if any(h in message.lower() for h in hints[f])]
        self.disabled.update(hit or remaining)
        return True

    @staticmethod
    def _classify(exc: Exception) -> str:
        code = getattr(exc, "code", None)
        text = str(exc).lower()
        if "api key" in text or "api_key" in text or code in (401, 403):
            return "auth"
        if code == 429:
            return "quota" if "perday" in text.replace("_", "") else "rate"
        if isinstance(code, int) and code >= 500:
            return "server"
        if type(exc).__module__.split(".")[0] in ("httpx", "httpcore", "aiohttp") or isinstance(exc, (ConnectionError, TimeoutError)):
            return "connection"
        return "unknown"

    # --------------------------------------------------------------------- turn
    async def run_turn(self, session: Session, user_text: str) -> AsyncIterator[dict[str, Any]]:
        types = self.types
        started = time.time()
        turn_tools: list[dict[str, Any]] = []  # this turn's tool results, for the Sources line
        session.interrupt.clear()
        session.messages.append(types.Content(role="user", parts=[types.Part.from_text(text=user_text)]))
        session.transcript.append({"role": "user", "text": user_text})
        session.log({"event": "user", "text": user_text})
        yield {"type": "turn_start"}

        spoken: list[str] = []
        step = 0
        rate_waits = 0
        if self.client is None:
            yield self._error("auth", RuntimeError(self.client_error or "no client"), session)
        while self.client is not None and step < self.cfg.max_steps:
            step += 1
            step_text: list[str] = []
            parts: list[Any] = []
            finish_reason = None
            usage = None
            interrupted = False
            in_thought = False
            try:
                stream = await self.client.aio.models.generate_content_stream(
                    model=self.model, contents=session.messages, config=self._config())
                async for chunk in stream:
                    if session.interrupt.is_set():
                        interrupted = True
                        break
                    usage = getattr(chunk, "usage_metadata", None) or usage
                    cands = getattr(chunk, "candidates", None) or []
                    if not cands:
                        continue
                    cand = cands[0]
                    if getattr(cand, "finish_reason", None):
                        finish_reason = str(getattr(cand.finish_reason, "name", cand.finish_reason))
                    for part in (getattr(cand.content, "parts", None) or []) if cand.content else []:
                        parts.append(part)
                        if getattr(part, "thought", False):
                            if part.text:
                                in_thought = True
                                yield {"type": "note", "delta": part.text}
                            continue
                        if in_thought:
                            in_thought = False
                            yield {"type": "note", "delta": "\n"}
                        if part.function_call:
                            fc = part.function_call
                            fc_id = fc.id or f"call_{fc.name}_{len(parts)}"
                            yield {"type": "tool_start", "id": fc_id, "name": fc.name}
                        elif part.text:
                            step_text.append(part.text)
                            yield {"type": "text", "delta": part.text}
            except Exception as exc:  # google.genai.errors.APIError, network errors, bugs
                kind = self._classify(exc)
                session.log({"event": "api_error", "kind": kind, "error": f"{type(exc).__name__}: {exc}",
                             "disabled": sorted(self.disabled)})
                if (kind == "unknown" and getattr(exc, "code", None) == 400 and not step_text
                        and self._degrade(str(exc))):
                    yield {"type": "note", "delta": f"(adjusting API settings: {sorted(self.disabled)} off)\n"}
                    step -= 1
                    continue
                delay = retry_delay(exc) if kind == "rate" else None
                if delay is not None and not step_text and rate_waits < self.cfg.rate_limit_retries \
                        and delay <= self.cfg.rate_limit_max_wait:
                    # free-tier per-minute limits: wait as Google asks, then carry on with the same step
                    rate_waits += 1
                    yield {"type": "note", "delta": f"(request limit reached - waiting {round(delay)} s, then continuing)\n"}
                    waited = 0.0
                    while waited < delay and not session.interrupt.is_set():
                        await asyncio.sleep(0.5)
                        waited += 0.5
                    if session.interrupt.is_set():
                        yield {"type": "note", "delta": "(interrupted)\n"}
                        break
                    step -= 1
                    continue
                if getattr(exc, "code", None) == 404 and not step_text and not self.model_resolved:
                    self.model_resolved = True  # try once: switch to the newest Flash model this key can use
                    replacement = await self._newest_flash()
                    if replacement and replacement != self.model:
                        yield {"type": "note", "delta": f"(model '{self.model}' unavailable - using '{replacement}')\n"}
                        session.log({"event": "model_fallback", "from": self.model, "to": replacement})
                        self.model = replacement
                        step -= 1
                        continue
                if getattr(exc, "code", None) == 404:
                    exc = RuntimeError(f"model '{self.model}' was not found - set GV_MODEL in .env ({exc})")
                yield self._error(kind, exc, session)
                break

            if interrupted:
                session.log({"event": "interrupted"})
                yield {"type": "note", "delta": "(interrupted)\n"}
                break

            self._account(session, usage)
            spoken.append("".join(step_text))

            if finish_reason in BLOCKED_REASONS and not step_text:
                msg = "I'm sorry, I can't help with that part. Shall we get back to the business plan?"
                spoken.append(msg)
                yield {"type": "text", "delta": msg}
                session.log({"event": "refusal", "details": finish_reason})
                break  # the blocked turn is not added to history

            calls = [p.function_call for p in parts if p.function_call and not getattr(p, "thought", False)]
            if parts:
                session.messages.append(types.Content(role="model", parts=parts))
            if not calls:
                if not parts and not spoken[-1]:
                    yield self._error("server", RuntimeError(f"empty reply (finish reason {finish_reason})"), session)
                break

            if finish_reason == "MAX_TOKENS":
                session.messages.append(types.Content(role="user", parts=[
                    types.Part.from_function_response(name=fc.name, response={
                        "error": "Tool input was truncated (output limit). Send a smaller update."})
                    for fc in calls]))
                continue

            # run the tools; read-only ones in parallel, stateful ones in order
            ids = [fc.id or f"call_{fc.name}_{i}" for i, fc in enumerate(calls)]
            for fc_id, fc in zip(ids, calls):
                yield {"type": "tool_call", "id": fc_id, "name": fc.name, "input": dict(fc.args or {})}
            results: dict[int, tuple[dict[str, Any], bool]] = {}
            ro = [i for i, fc in enumerate(calls) if fc.name in READ_ONLY_TOOLS]
            outcomes = await asyncio.gather(*(run_tool(calls[i].name, dict(calls[i].args or {}), session) for i in ro))
            results.update(zip(ro, outcomes))
            for i, fc in enumerate(calls):
                if i not in results:
                    results[i] = await run_tool(fc.name, dict(fc.args or {}), session)

            response_parts = []
            state_changed = False
            for i, (fc_id, fc) in enumerate(zip(ids, calls)):
                result, is_error = results[i]
                args = dict(fc.args or {})
                entry = {"id": fc_id, "name": fc.name, "ok": not is_error,
                         "summary": summarise(fc.name, args, result, is_error), "input": args, "result": result}
                session.activity.append({k: entry[k] for k in ("name", "ok", "summary")})
                session.log({"event": "tool", **entry})
                turn_tools.append(entry)
                yield {"type": "tool_result", **entry}
                if fc.name in STATEFUL_TOOLS and not is_error:
                    state_changed = True
                payload = json.loads(json.dumps(result, ensure_ascii=False, default=str))
                part = types.Part.from_function_response(
                    name=fc.name, response={"error": payload} if is_error else {"output": payload})
                if fc.id:
                    part.function_response.id = fc.id
                response_parts.append(part)
            session.messages.append(types.Content(role="user", parts=response_parts))
            if state_changed:
                yield {"type": "state", "state": session.dashboard()}
            if session.interrupt.is_set():
                yield {"type": "note", "delta": "(interrupted)\n"}
                break
        else:
            if self.client is None:
                msg = ""  # the missing-key error was already reported
            else:
                msg = "I've done a lot of work on that. Shall I summarise where we are?"
            if msg:
                spoken.append(msg)
                yield {"type": "text", "delta": msg}

        text = "".join(spoken).strip()
        sources = session.reply_sources(turn_tools)
        if text:
            session.transcript.append({"role": "assistant", "text": text, "sources": sources})
        session.log({"event": "assistant", "text": text, "seconds": round(time.time() - started, 1)})
        yield {"type": "state", "state": session.dashboard()}
        yield {"type": "turn_end", "text": text, "seconds": round(time.time() - started, 1),
               "usage": session.usage, "disabled_features": sorted(self.disabled),
               "sources": sources}

    # ------------------------------------------------------------------ helpers
    async def _newest_flash(self) -> Optional[str]:
        try:
            pager = await self.client.aio.models.list()
            names = [m.name async for m in pager]
        except Exception:
            return None
        return pick_flash_model(names)

    def _error(self, kind: str, exc: Exception, session: Session) -> dict[str, Any]:
        session.log({"event": "error", "kind": kind, "error": f"{type(exc).__name__}: {exc}"})
        return {"type": "error", "kind": kind, "message": FRIENDLY_ERRORS[kind],
                "detail": f"{type(exc).__name__}: {exc}"[:400]}

    @staticmethod
    def _account(session: Session, usage: Any) -> None:
        session.usage["api_calls"] += 1
        if usage is None:
            return
        session.usage["input_tokens"] += getattr(usage, "prompt_token_count", 0) or 0
        session.usage["output_tokens"] += (getattr(usage, "candidates_token_count", 0) or 0) + (
            getattr(usage, "thoughts_token_count", 0) or 0)
        session.usage["cache_read_input_tokens"] += getattr(usage, "cached_content_token_count", 0) or 0
