"""Per-conversation state: message history, business model, plan and evidence trail."""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from .tools.business_model import SOURCE_KINDS, BusinessModel
from .tools.facts import FactStore
from .tools.sources import turn_sources


def _norm_url(url: str) -> str:
    url = url.strip().strip("<>\"'")
    url = re.sub(r"#.*$", "", url)
    return url.rstrip("/").lower()


class Session:
    def __init__(self, facts: FactStore, session_id: Optional[str] = None, log_dir: Optional[Path] = None):
        self.id = session_id or uuid.uuid4().hex[:12]
        self.facts = facts
        self.messages: list[dict[str, Any]] = []  # append-only Claude conversation history
        self.model = BusinessModel()
        self.plan: list[dict[str, str]] = []
        self.seen_urls: dict[str, str] = {}  # normalised -> original
        self.facts_used: set[str] = set()
        self.calculations: list[dict[str, Any]] = []
        self.activity: list[dict[str, Any]] = []  # tool calls shown on screen
        self.transcript: list[dict[str, Any]] = []
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "api_calls": 0}
        self.created = time.time()
        # turn control
        self.lock = asyncio.Lock()
        self.interrupt = asyncio.Event()
        self.task: Optional[asyncio.Task] = None
        self.log_path = (log_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.id}.jsonl") if log_dir else None

    # ------------------------------------------------------------- evidence
    def remember_url(self, url: str) -> None:
        if url:
            self.seen_urls[_norm_url(url)] = url

    def validate_source(self, source: str) -> tuple[bool, str, str]:
        """Check a citation against the evidence actually gathered in this conversation."""
        s = (source or "").strip()
        kind, _, rest = s.partition(":")
        kind = kind.strip().lower()
        if kind not in SOURCE_KINDS:
            return False, "", (
                f"source '{source}' is not valid: use user, fact:<ID>, web:<URL>, calc or assumption"
            )
        if kind == "fact":
            ids = [x for x in re.split(r"[\s,;+&]+", rest.strip()) if x]
            if not ids:
                return False, kind, "fact source needs an ID, e.g. fact:EN-01"
            missing = [i for i in ids if not self.facts.get(i)]
            if missing:
                return False, kind, f"fact ID(s) {missing} do not exist in the fact sheet - use lookup_facts"
            self.facts_used.update(i.upper() for i in ids)
        if kind == "web":
            url = rest.strip()
            if _norm_url(url) not in self.seen_urls:
                return False, kind, (
                    "web citations must be URLs returned by web_search or read_webpage in this conversation; "
                    f"'{url}' was not retrieved"
                )
        return True, kind, ""

    def reply_sources(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        """The 'Sources' line for one reply, from that turn's tool results."""
        return turn_sources(entries, self.facts, lambda u: _norm_url(u) in self.seen_urls)

    # ------------------------------------------------------------- dashboard
    def dashboard(self) -> dict[str, Any]:
        return {
            "session_id": self.id,
            "plan": self.plan,
            "model": self.model.to_dict(),
            "facts_used": [
                {"id": fid, "title": f.title, "source": f.source, "url": f.url}
                for fid in sorted(self.facts_used)
                if (f := self.facts.get(fid))
            ],
            "web_sources": list(self.seen_urls.values())[-30:],
            "activity": self.activity[-60:],
            "transcript": self.transcript,
            "usage": self.usage,
        }

    # ------------------------------------------------------------- logging
    def log(self, event: dict[str, Any]) -> None:
        if not self.log_path:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": round(time.time() - self.created, 2), **event}, default=str) + "\n")
        except OSError:
            pass
