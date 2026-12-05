"""FastAPI server: serves the voice UI and streams agent events to it (Server-Sent Events).

Run:  python -m greenventure.server      then open http://127.0.0.1:8000 in Chrome or Edge.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent import GreenVentureAgent
from .gemini_agent import GeminiAgent, gemini_api_key
from .config import ROOT, settings
from .session import Session
from .tools.facts import FactStore

STATIC = ROOT / "static"

app = FastAPI(title="GreenVenture")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

facts = FactStore.from_directory(settings.facts_dir)
_agent: Optional[Any] = None
sessions: dict[str, Session] = {}


def agent() -> Any:
    global _agent
    if _agent is None:
        _agent = GeminiAgent(facts) if settings.provider == "gemini" else GreenVentureAgent(facts)
    return _agent


def get_session(session_id: Optional[str], create: bool = True) -> Session:
    if session_id and session_id in sessions:
        return sessions[session_id]
    if not create:
        raise HTTPException(404, "unknown session")
    session = Session(facts, session_id=session_id or None, log_dir=settings.log_dir)
    sessions[session.id] = session
    return session


class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    text: str


class SessionRequest(BaseModel):
    session_id: Optional[str] = None


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    if settings.provider == "gemini":
        has_credentials = bool(gemini_api_key())
        key_name = "GEMINI_API_KEY"
    else:
        # an API key, an auth token, or an `ant auth login` profile on disk
        has_credentials = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")) or os.path.isdir(
            os.path.expanduser("~/.config/anthropic")
        )
        key_name = "ANTHROPIC_API_KEY"
    a = _agent
    return {
        "ok": True,
        "provider": settings.provider,
        "key_name": key_name,
        "model": settings.model,
        "effort": settings.effort,
        "fast_mode": settings.provider == "anthropic" and settings.fast and not (a and "fast" in a.disabled),
        "search": settings.search,
        "fact_sheet_entries": len(facts),
        "fact_files": sorted({f.file for f in facts.facts.values()}),
        "credentials_found": bool(has_credentials),
        "disabled_features": sorted(a.disabled) if a else [],
    }


@app.get("/api/state")
async def state(session_id: str) -> dict[str, Any]:
    return get_session(session_id, create=False).dashboard()


@app.post("/api/reset")
async def reset(req: SessionRequest) -> dict[str, Any]:
    old = sessions.pop(req.session_id or "", None)
    if old and old.task and not old.task.done():
        old.interrupt.set()
    session = get_session(None)
    return session.dashboard()


class WhatIfRequest(BaseModel):
    session_id: str
    variant: str = "baseline"
    overrides: dict[str, float] = {}


@app.post("/api/whatif")
async def what_if(req: WhatIfRequest) -> dict[str, Any]:
    """Recalculate the likely case with some inputs changed, without touching the model (for the sliders)."""
    session = get_session(req.session_id, create=False)
    try:
        return session.model.what_if(req.variant, req.overrides)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/demo")
async def demo(req: SessionRequest) -> dict[str, Any]:
    """Start a fresh session pre-filled with a sample business (works without an API key)."""
    from .demo import load_demo

    old = sessions.pop(req.session_id or "", None)
    if old and old.task and not old.task.done():
        old.interrupt.set()
    session = get_session(None)
    load_demo(session)
    return session.dashboard()


@app.post("/api/interrupt")
async def interrupt(req: SessionRequest) -> dict[str, Any]:
    session = sessions.get(req.session_id or "")
    if session and session.task and not session.task.done():
        session.interrupt.set()
        return {"interrupted": True}
    return {"interrupted": False}


@app.post("/api/chat")
async def chat(req: ChatRequest) -> StreamingResponse:
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "empty message")
    session = get_session(req.session_id)

    # barge-in: if a turn is still running, stop it at the next safe point first
    if session.task and not session.task.done():
        session.interrupt.set()
        try:
            await asyncio.wait_for(asyncio.shield(session.task), timeout=45)
        except (asyncio.TimeoutError, Exception):
            pass

    queue: asyncio.Queue = asyncio.Queue()

    async def run() -> None:
        # runs independently of the HTTP connection, so a closed tab never leaves half a turn in history
        try:
            async with session.lock:
                async for event in agent().run_turn(session, text):
                    await queue.put(event)
        except Exception as exc:  # never let the stream die silently
            await queue.put({"type": "error", "kind": "unknown", "message": "Something went wrong on my side. "
                             "Please say that again.", "detail": f"{type(exc).__name__}: {exc}"[:400]})
        finally:
            await queue.put(None)

    session.task = asyncio.create_task(run())

    async def stream():
        yield f"data: {json.dumps({'type': 'session', 'session_id': session.id})}\n\n"
        while True:
            event = await queue.get()
            if event is None:
                break
            yield f"data: {json.dumps(event, default=str, ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.exception_handler(Exception)
async def unhandled(_, exc: Exception) -> JSONResponse:
    return JSONResponse({"error": f"{type(exc).__name__}: {exc}"}, status_code=500)


def main() -> None:
    import uvicorn

    print(f"GreenVenture: {len(facts)} fact-sheet entries loaded from {settings.facts_dir}")
    print(f"Provider {settings.provider} | model {settings.model} | effort {settings.effort} | fast mode {'on' if settings.fast else 'off'} "
          f"| search {settings.search}")
    print(f"Open http://{settings.host}:{settings.port} in Chrome or Edge (microphone access needed).")
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
