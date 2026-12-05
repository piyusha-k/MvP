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


DEFAULT_MODELS = {"gemini": "gemini-3.8-flash", "anthropic": "claude-opus-5-5"}


@dataclass
class Settings:
    # which language model service runs the agent: "gemini" (Google, GEMINI_API_KEY) or "anthropic" (Claude)
    provider: str = os.getenv("GV_PROVIDER", "gemini").strip().lower()
    model: str = os.getenv("GV_MODEL", "")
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
    # Gemini free tier allows a few requests per minute: wait and retry this many times per reply
    rate_limit_retries: int = int(os.getenv("GV_RATE_LIMIT_RETRIES", "3"))
    rate_limit_max_wait: float = float(os.getenv("GV_RATE_LIMIT_MAX_WAIT", "65"))
    facts_dir: Path = Path(os.getenv("GV_FACTS_DIR", str(ROOT / "data" / "facts")))
    log_dir: Path = Path(os.getenv("GV_LOG_DIR", str(ROOT / "logs")))
    host: str = os.getenv("GV_HOST", "127.0.0.1")
    port: int = int(os.getenv("GV_PORT", "8000"))

    def __post_init__(self) -> None:
        if self.provider not in DEFAULT_MODELS:
            raise ValueError(f"GV_PROVIDER must be one of {list(DEFAULT_MODELS)}, not '{self.provider}'")
        if not self.model:
            self.model = DEFAULT_MODELS[self.provider]
        if self.provider == "gemini" and self.search == "anthropic":
            self.search = "free"  # Claude's server-side search is not available on Gemini


settings = Settings()
