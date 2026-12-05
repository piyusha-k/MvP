"""Text-mode GreenVenture (no microphone needed) and a setup self-check.

    python -m greenventure.cli            # chat in the terminal
    python -m greenventure.cli --check    # verify fact sheet, tools, web search and the language model API
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .agent import GreenVentureAgent
from .gemini_agent import GeminiAgent, gemini_api_key
from .config import settings
from .session import Session
from .tools.facts import FactStore

DIM, GREEN, YELLOW, RED, RESET = "\033[2m", "\033[32m", "\033[33m", "\033[31m", "\033[0m"


async def chat() -> None:
    facts = FactStore.from_directory(settings.facts_dir)
    agent = GeminiAgent(facts) if settings.provider == "gemini" else GreenVentureAgent(facts)
    session = Session(facts, log_dir=settings.log_dir)
    print(f"{GREEN}GreenVenture{RESET} - {len(facts)} fact-sheet entries. Describe your business idea. "
          f"Type 'state' to see the model, 'quit' to exit.\n")
    while True:
        try:
            text = input(f"{YELLOW}you>{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text.lower() in ("quit", "exit"):
            break
        if text.lower() == "state":
            print(json.dumps(session.dashboard()["model"], indent=2, default=str)[:6000])
            continue
        print(f"{GREEN}advisor>{RESET} ", end="", flush=True)
        async for ev in agent.run_turn(session, text):
            t = ev["type"]
            if t == "text":
                print(ev["delta"], end="", flush=True)
            elif t == "tool_result":
                mark = "ok" if ev["ok"] else "FAILED"
                print(f"\n{DIM}  [{ev['name']} {mark}: {ev['summary']}]{RESET}", flush=True)
            elif t == "error":
                print(f"\n{RED}{ev['message']} ({ev.get('detail', '')}){RESET}")
            elif t == "turn_end":
                print(f"\n{DIM}  ({ev['seconds']} s){RESET}\n")


async def check() -> int:
    ok = True

    def report(name: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok &= passed
        print(f"  {'PASS' if passed else 'FAIL'}  {name}{(' - ' + detail) if detail else ''}")

    print("GreenVenture self-check")
    facts = FactStore.from_directory(settings.facts_dir)
    report("fact sheet loaded", len(facts) > 0, f"{len(facts)} entries from {settings.facts_dir}")

    from .tools.calculator import evaluate
    report("calculator", evaluate("1,200 * 20% + 2^3") == 248.0)

    from .tools.search import web_search
    try:
        res = await web_search("DEWA electricity tariff")
        report("web search (optional)", bool(res["results"]), res["provider"])
    except Exception as exc:
        print(f"  WARN  web search unavailable ({exc}); the agent will rely on the fact sheet")

    if settings.provider == "gemini":
        ok &= await check_gemini(report)
    else:
        ok &= await check_claude(report)
    print("All good." if ok else "Some checks failed - see README 'Troubleshooting'.")
    return 0 if ok else 1


async def check_gemini(report) -> bool:
    if not gemini_api_key():
        report("Gemini API", False, "no key: put GEMINI_API_KEY=... in .env (get one at aistudio.google.com)")
        return False
    from google import genai

    try:
        client = genai.Client(api_key=gemini_api_key())
        resp = await client.aio.models.generate_content(model=settings.model, contents="Reply with the single word: ready")
        text = (resp.text or "").strip()
        report("Gemini API", bool(text), f"{settings.model} replied '{text[:30]}'")
        return bool(text)
    except Exception as exc:
        msg = str(exc)
        if "api key" in msg.lower() or getattr(exc, "code", None) in (401, 403):
            report("Gemini API", False, "the key was rejected: check GEMINI_API_KEY in .env")
        elif getattr(exc, "code", None) == 404:
            report("Gemini API", False, f"model '{settings.model}' not found: set GV_MODEL in .env")
        else:
            report("Gemini API", False, f"{type(exc).__name__}: {msg[:200]}")
        return False


async def check_claude(report) -> bool:
    import anthropic
    try:
        client = anthropic.AsyncAnthropic(timeout=60.0)
        msg = await client.messages.create(
            model=settings.model, max_tokens=200, output_config={"effort": "low"},
            messages=[{"role": "user", "content": "Reply with the single word: ready"}],
        )
        text = "".join(b.text for b in msg.content if b.type == "text").strip()
        report("Claude API", bool(text), f"{settings.model} replied '{text[:30]}'")
        return bool(text)
    except anthropic.AuthenticationError:
        report("Claude API", False, "the API key was rejected: check ANTHROPIC_API_KEY in .env")
    except Exception as exc:
        if "authentication" in str(exc).lower():
            report("Claude API", False, "no credentials found: run `ant auth login`, or set ANTHROPIC_API_KEY in .env")
        else:
            report("Claude API", False, f"{type(exc).__name__}: {str(exc)[:200]}")
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="run the setup self-check")
    args = parser.parse_args()
    if args.check:
        sys.exit(asyncio.run(check()))
    asyncio.run(chat())


if __name__ == "__main__":
    main()
