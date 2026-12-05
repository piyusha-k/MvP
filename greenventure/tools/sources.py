"""The "Sources" line shown under each reply.

Built from the tool calls of one turn, strongest evidence first:

1. sources the agent cited in the business model or scorecard (``fact:<ID>``, ``web:<URL>``),
2. web pages it actually read,
3. the best fact-sheet match for each lookup.

Search-result snippets are not listed: they were not read. Only citations that
exist (a real fact ID, a URL retrieved this conversation) are shown.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlparse

from .facts import FactStore

_CITE = re.compile(r"\b(fact|web):\s*(\S+)", re.IGNORECASE)
_FACT_ID = re.compile(r"[A-Za-z]{1,8}-?\d{1,4}[a-z]?")


def _domain(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host or url


def _strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def turn_sources(
    entries: list[dict[str, Any]],
    facts: FactStore,
    url_seen: Optional[Callable[[str], bool]] = None,
) -> dict[str, Any]:
    """entries: this turn's tool results ({name, ok, input, result}). Returns {items, tools_used}."""
    items: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_fact(fid: str) -> None:
        f = facts.get(fid)
        if not f or f"fact:{f.id}" in seen:
            return
        seen.add(f"fact:{f.id}")
        items.append({"kind": "fact", "id": f.id, "label": f.title, "publisher": f.source, "url": f.url})

    def add_web(url: str, title: str = "") -> None:
        url = url.rstrip(").,;")
        key = "web:" + url.lower().rstrip("/")
        if not url.startswith("http") or key in seen:
            return
        seen.add(key)
        items.append({"kind": "web", "id": "", "label": (title or _domain(url))[:90],
                      "publisher": _domain(url), "url": url})

    ok = [e for e in entries if e.get("ok")]
    # 1. citations inside the model / scorecard updates
    for e in ok:
        if e.get("name") not in ("update_business_model", "rate_sustainability"):
            continue
        for s in _strings(e.get("input")):
            for kind, rest in _CITE.findall(s):
                if kind.lower() == "fact":
                    for fid in _FACT_ID.findall(rest):
                        add_fact(fid)
                elif url_seen is None or url_seen(rest):
                    add_web(rest)
    # 2. pages read in full
    for e in ok:
        if e.get("name") == "read_webpage":
            r = e.get("result") or {}
            add_web(str(r.get("url") or (e.get("input") or {}).get("url", "")), str(r.get("title", "")))
    # 3. best fact-sheet match per lookup
    for e in ok:
        if e.get("name") == "lookup_facts":
            hits = (e.get("result") or {}).get("results") or []
            if hits:
                add_fact(str(hits[0].get("id", "")))

    return {"items": items, "tools_used": len(entries)}
