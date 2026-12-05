"""The GreenVenture agent loop.

One entrepreneur turn = a loop of Claude calls:

    user words -> Claude (plans, asks, or calls tools) -> run tools -> results -> Claude -> ... -> spoken answer

We own the loop (Messages API + tool use) rather than using a hosted agent so
that (a) every step can be streamed to the screen and the speaker as it
happens, (b) tools run locally next to the session state they change, and
(c) judges can read exactly how the agent decides and acts.

Events are yielded as plain dicts and forwarded to the browser over SSE:
turn_start, text, note, tool_start, tool_call, tool_result, state, error, turn_end.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator, Optional

import anthropic

from .config import Settings, settings as default_settings
from .prompts import ANTHROPIC_SEARCH_NOTE, build_system_prompt
from .session import Session
from .tools import run_tool, summarise, tool_definitions
from .tools.facts import FactStore

READ_ONLY_TOOLS = {"lookup_facts", "web_search", "read_webpage", "calculate"}
STATEFUL_TOOLS = {"update_plan", "update_business_model", "rate_sustainability", "flag_risk"}
OPTIONAL_FEATURES = ("fast", "notes", "fallback")

FRIENDLY_ERRORS = {
    "auth": "I can't reach my language model: the API key is missing or invalid. Please check the setup.",
    "rate": "The language model service is busy right now. Give me a moment and say that again.",
    "connection": "I lost my connection to the language model. Please check the internet connection and repeat that.",
    "server": "The language model service had a hiccup. Please say that again.",
    "unknown": "Something went wrong on my side. Please say that again.",
}


class GreenVentureAgent:
    def __init__(
        self,
        facts: FactStore,
        client: Optional[Any] = None,
        config: Optional[Settings] = None,
    ):
        self.cfg = config or default_settings
        self.facts = facts
        self.client = client or anthropic.AsyncAnthropic(timeout=90.0, max_retries=2)
        self.disabled: set[str] = set()  # optional API features the account/endpoint rejected
        if not self.cfg.fast:
            self.disabled.add("fast")
        if not self.cfg.progress_notes:
            self.disabled.add("notes")
        if not self.cfg.refusal_fallback:
            self.disabled.add("fallback")

        tools = tool_definitions(eager_input_streaming=True)
        system = build_system_prompt(facts.index_text())
        if self.cfg.search == "anthropic":
            tools = [t for t in tools if t["name"] not in ("web_search", "read_webpage")]
            tools += [
                {"type": "web_search_20260209", "name": "web_search", "max_uses": 4},
                {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 3},
            ]
            system += ANTHROPIC_SEARCH_NOTE
        self.tools = tools  # fixed for the whole process: a stable prefix keeps the cache and thinking valid
        self.system = system

    # ------------------------------------------------------------------ request
    def _request(self, session: Session) -> tuple[Any, dict[str, Any]]:
        params: dict[str, Any] = {
            "model": self.cfg.model,
            "max_tokens": self.cfg.max_tokens,
            "system": [{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            "tools": self.tools,
            "messages": session.messages,
            "output_config": {"effort": self.cfg.effort},
            "cache_control": {"type": "ephemeral"},  # also cache the growing conversation
        }
        thinking: dict[str, Any] = {"type": "adaptive"}
        betas: list[str] = []
        if "notes" not in self.disabled:
            thinking["display"] = "updates"  # short progress notes between tool calls
            betas.append("thinking-display-updates-2026-08-18")
        if "fallback" not in self.disabled:
            params["fallbacks"] = "default"
            betas.append("server-side-fallback-2026-07-01")
        if "fast" not in self.disabled:
            params["speed"] = "fast"
        params["thinking"] = thinking
        if betas:
            params["betas"] = betas
            return self.client.beta.messages, params
        return self.client.messages, params

    def _degrade(self, exc: Exception) -> bool:
        """Turn off the optional feature an API error points at. Returns False if nothing is left to turn off."""
        message = str(getattr(exc, "message", exc)).lower()
        remaining = [f for f in OPTIONAL_FEATURES if f not in self.disabled]
        if not remaining:
            return False
        hints = {"fast": ("speed", "fast"), "notes": ("display", "updates"), "fallback": ("fallback",)}
        hit = [f for f in remaining if any(h in message for h in hints[f])]
        self.disabled.update(hit or remaining)
        return True

    # --------------------------------------------------------------------- turn
    async def run_turn(self, session: Session, user_text: str) -> AsyncIterator[dict[str, Any]]:
        started = time.time()
        turn_tools: list[dict[str, Any]] = []  # this turn's tool results, for the Sources line
        session.interrupt.clear()
        session.messages.append({"role": "user", "content": user_text})
        session.transcript.append({"role": "user", "text": user_text})
        session.log({"event": "user", "text": user_text})
        yield {"type": "turn_start"}

        spoken: list[str] = []
        bad_json_retries = 0
        step = 0
        while step < self.cfg.max_steps:
            step += 1
            endpoint, params = self._request(session)
            step_text: list[str] = []
            block_kinds: dict[int, str] = {}
            response = None
            interrupted = False
            try:
                async with endpoint.stream(**params) as stream:
                    async for event in stream:
                        if session.interrupt.is_set():
                            interrupted = True
                            break
                        etype = getattr(event, "type", "")
                        if etype == "content_block_start":
                            block = event.content_block
                            block_kinds[event.index] = block.type
                            if block.type in ("tool_use", "server_tool_use"):
                                yield {"type": "tool_start", "id": block.id, "name": block.name}
                            elif block.type == "fallback":
                                yield {"type": "note", "delta": "(switched to a fallback model for this reply)\n"}
                        elif etype == "content_block_delta":
                            dtype = event.delta.type
                            if dtype == "text_delta":
                                step_text.append(event.delta.text)
                                yield {"type": "text", "delta": event.delta.text}
                            elif dtype == "thinking_delta" and event.delta.thinking:
                                yield {"type": "note", "delta": event.delta.thinking}
                        elif etype == "content_block_stop":
                            if block_kinds.get(event.index) == "thinking":
                                yield {"type": "note", "delta": "\n"}
                    if not interrupted:
                        response = await stream.get_final_message()
            except ValueError as exc:
                # eager input streaming: tool JSON the SDK could not parse at all; re-issue the call
                bad_json_retries += 1
                session.log({"event": "bad_tool_json", "error": str(exc)})
                if bad_json_retries <= 2:
                    step -= 1
                    continue
                yield self._error("unknown", exc, session)
                break
            except anthropic.BadRequestError as exc:
                session.log({"event": "bad_request", "error": str(exc), "disabled": sorted(self.disabled)})
                if not step_text and self._degrade(exc):
                    yield {"type": "note", "delta": f"(adjusting API settings: {sorted(self.disabled)} off)\n"}
                    step -= 1
                    continue
                yield self._error("unknown", exc, session)
                break
            except anthropic.RateLimitError as exc:
                if "fast" not in self.disabled and not step_text:
                    self.disabled.add("fast")  # fast mode has its own limit: fall back to standard speed
                    step -= 1
                    continue
                yield self._error("rate", exc, session)
                break
            except anthropic.AuthenticationError as exc:
                yield self._error("auth", exc, session)
                break
            except anthropic.PermissionDeniedError as exc:
                if not step_text and self._degrade(exc):
                    step -= 1
                    continue
                yield self._error("auth", exc, session)
                break
            except anthropic.APIStatusError as exc:
                yield self._error("server", exc, session)
                break
            except anthropic.APIConnectionError as exc:
                yield self._error("connection", exc, session)
                break
            except Exception as exc:  # e.g. no credentials (the SDK raises TypeError) or an unexpected bug
                kind = "auth" if "authentication" in str(exc).lower() else "unknown"
                yield self._error(kind, exc, session)
                break

            if interrupted or response is None:
                session.log({"event": "interrupted"})
                yield {"type": "note", "delta": "(interrupted)\n"}
                break

            self._account(session, response)
            spoken.append("".join(step_text))

            if response.stop_reason == "refusal":
                msg = "I'm sorry, I can't help with that part. Shall we get back to the business plan?"
                spoken.append(msg)
                yield {"type": "text", "delta": msg}
                session.log({"event": "refusal", "details": str(getattr(response, "stop_details", ""))})
                break  # the refused turn is not added to history

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            self._record_server_tools(session, response)

            if response.stop_reason == "pause_turn":
                session.messages.append({"role": "assistant", "content": response.content})
                continue

            if not tool_uses:
                session.messages.append({"role": "assistant", "content": response.content})
                break

            if response.stop_reason == "max_tokens":
                # a tool input was cut off: don't run anything, tell the model
                results = [
                    {"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                     "content": "Tool input was truncated (output limit). Send a smaller update."}
                    for b in tool_uses
                ]
                session.messages.append({"role": "assistant", "content": response.content})
                session.messages.append({"role": "user", "content": results})
                continue

            # run the tools, then append the assistant turn and all results together (history stays valid)
            results_by_id: dict[str, dict[str, Any]] = {}
            for b in tool_uses:
                yield {"type": "tool_call", "id": b.id, "name": b.name, "input": b.input}
            read_only = [b for b in tool_uses if b.name in READ_ONLY_TOOLS]
            outcomes = await asyncio.gather(*(run_tool(b.name, b.input, session) for b in read_only))
            for b, (result, is_error) in zip(read_only, outcomes):
                results_by_id[b.id] = (result, is_error)
            for b in tool_uses:
                if b.id not in results_by_id:
                    if not isinstance(b.input, dict):
                        results_by_id[b.id] = ({"error": "Invalid tool input", "INVALID_JSON": json.dumps(b.input)}, True)
                    else:
                        results_by_id[b.id] = await run_tool(b.name, b.input, session)

            tool_results = []
            state_changed = False
            for b in tool_uses:
                result, is_error = results_by_id[b.id]
                summary = summarise(b.name, b.input if isinstance(b.input, dict) else {}, result, is_error)
                entry = {"id": b.id, "name": b.name, "ok": not is_error, "summary": summary, "input": b.input,
                         "result": result}
                session.activity.append({k: entry[k] for k in ("name", "ok", "summary")})
                session.log({"event": "tool", **entry})
                turn_tools.append(entry)
                yield {"type": "tool_result", **entry}
                if b.name in STATEFUL_TOOLS and not is_error:
                    state_changed = True
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": b.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                    **({"is_error": True} if is_error else {}),
                })
            session.messages.append({"role": "assistant", "content": response.content})
            session.messages.append({"role": "user", "content": tool_results})
            if state_changed:
                yield {"type": "state", "state": session.dashboard()}
            if session.interrupt.is_set():
                yield {"type": "note", "delta": "(interrupted)\n"}
                break
        else:
            msg = "I've done a lot of work on that. Shall I summarise where we are?"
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
    def _error(self, kind: str, exc: Exception, session: Session) -> dict[str, Any]:
        session.log({"event": "error", "kind": kind, "error": f"{type(exc).__name__}: {exc}"})
        return {"type": "error", "kind": kind, "message": FRIENDLY_ERRORS[kind], "detail": f"{type(exc).__name__}: {exc}"[:400]}

    @staticmethod
    def _account(session: Session, response: Any) -> None:
        usage = getattr(response, "usage", None)
        session.usage["api_calls"] += 1
        if usage is None:
            return
        for key in ("input_tokens", "output_tokens", "cache_read_input_tokens"):
            session.usage[key] += getattr(usage, key, 0) or 0

    @staticmethod
    def _record_server_tools(session: Session, response: Any) -> None:
        """Remember URLs returned by Claude's built-in web tools, so they can be cited."""
        def walk(obj: Any) -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k == "url" and isinstance(v, str):
                        session.remember_url(v)
                    else:
                        walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        for block in response.content:
            if block.type in ("web_search_tool_result", "web_fetch_tool_result"):
                walk(block.model_dump() if hasattr(block, "model_dump") else block)
                session.activity.append({"name": block.type.replace("_tool_result", ""), "ok": True, "summary": "server tool"})
