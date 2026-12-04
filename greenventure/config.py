"""Runtime settings, read from environment variables (or a .env file in the project root)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    model: str = os.getenv("GV_MODEL", "claude-opus-5-5")
    # effort controls how long the model thinks: low = fastest replies for a live voice demo
    effort: str = os.getenv("GV_EFFORT", "low")
    # fast mode: same model, faster output, premium price. Falls back automatically if unavailable.
    fast: bool = _flag("GV_FAST", True)
    # short progress notes between tool calls, shown in the activity feed
    progress_notes: bool = _flag("GV_PROGRESS_NOTES", True)
    # server-side fallback model if a request is declined by a safety classifier
    refusal_fallback: bool = _flag("GV_REFUSAL_FALLBACK", True)
    # "free" = ddgs metasearch + Wikipedia (no key); "anthropic" = Claude's server-side web search tool
    search: str = os.getenv("GV_SEARCH", "free").lower()
    max_tokens: int = int(os.getenv("GV_MAX_TOKENS", "16000"))
    max_steps: int = int(os.getenv("GV_MAX_STEPS", "14"))
    facts_dir: Path = Path(os.getenv("GV_FACTS_DIR", str(ROOT / "data" / "facts")))
    log_dir: Path = Path(os.getenv("GV_LOG_DIR", str(ROOT / "logs")))
    host: str = os.getenv("GV_HOST", "127.0.0.1")
    port: int = int(os.getenv("GV_PORT", "8000"))


settings = Settings()
