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


STAGES = (("questions", "Questions"), ("research", "Research"), ("money", "Money"), ("nature", "Nature"),
          ("greener", "Greener plan"), ("done", "Done"))
RESEARCH_TOOLS = {"lookup_facts", "web_search", "read_webpage", "web_fetch"}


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

    # ------------------------------------------------------------- progress
    def progress(self) -> dict[str, Any]:
        """Where the advisor is: Questions > Research > Money > Nature > Greener plan > Done.

        Each stage is 'done' when its evidence is on the board, not when the agent says so. A stage
        passed over on the way to a later one is 'skipped'; the first stage after the last done one is
        'current'."""
        variants = self.model.variants
        rated = [n for n, v in variants.items() if v.sustainability]
        greener = [n for n in variants if n != "baseline" and variants[n].results.get("financials")]
        steps = [s for s in self.plan if s.get("status") not in ("skipped",)]
        reached = {
            "questions": any(t.get("role") == "user" for t in self.transcript)
                         or any(k != "currency" for k in self.model.profile),
            "research": bool(self.facts_used or self.seen_urls)
                        or any(a.get("name") in RESEARCH_TOOLS and a.get("ok") for a in self.activity),
            "money": any(v.results.get("financials") and v.lines for v in variants.values()),
            "nature": bool(rated),
            "greener": bool(greener),
            "done": bool(greener) and any(n in rated for n in greener)
                    and bool(steps) and all(s.get("status") == "done" for s in steps),
        }
        last = max((i for i, (k, _) in enumerate(STAGES) if reached[k]), default=-1)
        stages = []
        for i, (key, label) in enumerate(STAGES):
            status = "done" if reached[key] else "skipped" if i < last else "current" if i == last + 1 else "todo"
            stages.append({"key": key, "label": label, "status": status})
        # questions only count as answered once the advisor has moved on to something else
        if stages[0]["status"] == "done" and last == 0:
            stages[0]["status"], stages[1]["status"] = "current", "todo"
        return {"stages": stages}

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
            "progress": self.progress(),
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
