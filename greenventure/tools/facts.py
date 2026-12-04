"""Fact-sheet store and search.

Drop the organisers' fact sheet (PDF, Markdown, text or JSON) into
``data/facts/`` and it is indexed at start-up. Every entry gets a stable ID
that the agent must cite (``fact:<ID>``) when it uses a number from it; the
business-model engine rejects IDs that do not exist.

Markdown entries look like this (see data/facts/starter_fact_sheet.md)::

    ## EN-01 · DEWA commercial electricity tariff
    Text with the figure...
    Source: Dubai Electricity & Water Authority (DEWA)
    URL: https://www.dewa.gov.ae/...

Files without ``## ID · title`` headings (and PDFs) are split into
paragraph-sized chunks with generated IDs such as ``OFS-p2-3``.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

_HEADING = re.compile(r"^##\s+([A-Za-z]{1,8}-?\d{1,4}[a-z]?)\s*(?:[·•|:\-–—]\s*)?(.*)$")
_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_STOP = set(
    "a an the of and or to in on for per by with is are be at as from this that it its into than "
    "what how much many does do which about over under vs".split()
)
# light query expansion so spoken questions find written entries
_SYNONYMS = {
    "electricity": ["power", "kwh", "tariff", "dewa", "grid"],
    "power": ["electricity", "kwh"],
    "energy": ["electricity", "kwh"],
    "tariff": ["price", "rate"],
    "price": ["tariff", "cost", "rate"],
    "cost": ["price", "capex"],
    "water": ["desalination", "gallon", "m3"],
    "carbon": ["co2", "co2e", "emission", "emissions", "ghg"],
    "co2": ["carbon", "emission", "emissions", "co2e"],
    "emissions": ["co2", "carbon", "co2e"],
    "solar": ["pv", "photovoltaic", "shams"],
    "pv": ["solar"],
    "ev": ["electric", "vehicle", "charging", "charger"],
    "charging": ["charger", "ev"],
    "car": ["vehicle", "petrol"],
    "petrol": ["gasoline", "fuel"],
    "fuel": ["petrol", "diesel"],
    "waste": ["landfill", "recycling"],
    "landfill": ["waste", "tipping"],
    "plastic": ["single", "use", "packaging"],
    "tax": ["vat", "corporate"],
    "food": ["waste", "restaurant"],
}


def _tokens(text: str) -> list[str]:
    toks = _TOKEN.findall(text.lower())
    out = []
    for t in toks:
        if t in _STOP:
            continue
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]  # crude plural folding
        out.append(t)
    return out


@dataclass
class Fact:
    id: str
    title: str
    text: str
    source: str = ""
    url: str = ""
    file: str = ""
    tokens: Counter = field(default_factory=Counter, repr=False)

    def as_result(self) -> dict:
        d = {"id": self.id, "title": self.title, "text": self.text.strip()}
        if self.source:
            d["source"] = self.source
        if self.url:
            d["url"] = self.url
        d["file"] = self.file
        return d


class FactStore:
    def __init__(self, facts: Iterable[Fact] = ()):
        self.facts: dict[str, Fact] = {}
        for f in facts:
            self.add(f)
        self._reindex()

    # ------------------------------------------------------------ loading
    @classmethod
    def from_directory(cls, directory: str | Path) -> "FactStore":
        store = cls()
        directory = Path(directory)
        if directory.exists():
            for path in sorted(directory.iterdir()):
                if path.name.startswith((".", "_")) or path.name.lower() == "readme.md":
                    continue
                try:
                    for fact in _load_file(path):
                        store.add(fact)
                except Exception as exc:  # a bad file must not stop the agent starting
                    print(f"[facts] could not load {path.name}: {exc}")
        store._reindex()
        return store

    def add(self, fact: Fact) -> None:
        key = fact.id.upper()
        n = 2
        while key in self.facts:  # keep IDs unique across files
            key = f"{fact.id.upper()}-{n}"
            n += 1
        fact.id = key
        self.facts[key] = fact

    def _reindex(self) -> None:
        self._df: Counter = Counter()
        for f in self.facts.values():
            f.tokens = Counter(_tokens(f.title) * 2 + _tokens(f.text) + _tokens(f.source))
            self._df.update(set(f.tokens))
        n = max(len(self.facts), 1)
        self._avgdl = sum(sum(f.tokens.values()) for f in self.facts.values()) / n if self.facts else 1.0

    # ------------------------------------------------------------ queries
    def get(self, fact_id: str) -> Fact | None:
        return self.facts.get(fact_id.strip().upper())

    def __len__(self) -> int:
        return len(self.facts)

    def index_text(self, limit: int = 200) -> str:
        """Compact 'ID: title' list for the system prompt, so the agent knows what exists."""
        lines = [f"{f.id}: {f.title}" for f in list(self.facts.values())[:limit]]
        if len(self.facts) > limit:
            lines.append(f"... and {len(self.facts) - limit} more entries (search with lookup_facts)")
        return "\n".join(lines) if lines else "(no fact sheet loaded)"

    def search(self, query: str, k: int = 5) -> list[dict]:
        q = _tokens(query)
        direct = [self.get(t) for t in re.findall(r"\b[A-Za-z]{1,8}(?:-[A-Za-z]?\d{1,4})+[a-z]?\b", query)]
        expanded = list(q)
        for t in q:
            expanded += _SYNONYMS.get(t, [])
        weights = Counter()
        for t in q:
            weights[t] += 1.0
        for t in expanded:
            weights[t] += 0.0 if t in q else 0.4
        n = max(len(self.facts), 1)
        k1, b = 1.4, 0.75
        scored = []
        for f in self.facts.values():
            dl = sum(f.tokens.values()) or 1
            score = 0.0
            for t, w in weights.items():
                tf = f.tokens.get(t, 0)
                if not tf:
                    continue
                idf = math.log(1 + (n - self._df[t] + 0.5) / (self._df[t] + 0.5))
                score += w * idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / self._avgdl))
            if score > 0:
                scored.append((score, f))
        scored.sort(key=lambda x: x[0], reverse=True)
        results = [f for f in direct if f] + [f for _, f in scored if f not in direct]
        return [f.as_result() for f in results[:k]]


# ---------------------------------------------------------------- file loaders
def _meta(text: str) -> tuple[str, str]:
    src = re.search(r"^\s*[-*]?\s*Source:\s*(.+)$", text, re.I | re.M)
    url = re.search(r"https?://\S+", text)
    return (src.group(1).strip() if src else "", url.group(0).rstrip(").,") if url else "")


def _prefix(path: Path) -> str:
    words = re.findall(r"[A-Za-z]+", path.stem)
    initials = "".join(w[0] for w in words)[:4].upper()
    return initials or "DOC"


def _chunk_paragraphs(text: str, prefix: str, file: str, target: int = 700) -> list[Fact]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, buf = [], ""
    for p in paras:
        if buf and len(buf) + len(p) > target:
            chunks.append(buf)
            buf = p
        else:
            buf = f"{buf}\n\n{p}" if buf else p
    if buf:
        chunks.append(buf)
    facts = []
    for i, c in enumerate(chunks, 1):
        first = re.sub(r"\s+", " ", c.split("\n", 1)[0]).strip("#*- ")
        src, url = _meta(c)
        facts.append(Fact(id=f"{prefix}-{i}", title=first[:90], text=c, source=src, url=url, file=file))
    return facts


def _load_markdown(text: str, path: Path) -> list[Fact]:
    facts: list[Fact] = []
    current: Fact | None = None
    body: list[str] = []
    preamble: list[str] = []
    for line in text.splitlines():
        m = _HEADING.match(line.strip())
        if m:
            if current:
                current.text = "\n".join(body).strip()
                current.source, current.url = _meta(current.text)
                facts.append(current)
            current = Fact(id=m.group(1), title=m.group(2).strip() or m.group(1), text="", file=path.name)
            body = []
        elif current:
            body.append(line)
        else:
            preamble.append(line)
    if current:
        current.text = "\n".join(body).strip()
        current.source, current.url = _meta(current.text)
        facts.append(current)
    if not facts:  # free-form document
        return _chunk_paragraphs(text, _prefix(path), path.name)
    return facts


def _load_pdf(path: Path) -> list[Fact]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    prefix = _prefix(path)
    facts: list[Fact] = []
    for page_no, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        if not text.strip():
            continue
        # many PDFs have no blank lines between paragraphs; break on sentence-ending lines
        text = re.sub(r"([.:;])\n", r"\1\n\n", text)
        for fact in _chunk_paragraphs(text, f"{prefix}-p{page_no}", path.name, target=600):
            facts.append(fact)
    return facts


def _load_json(path: Path) -> list[Fact]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("facts", [])
    facts = []
    for i, item in enumerate(data, 1):
        text = item.get("text") or "; ".join(
            f"{k}: {v}" for k, v in item.items() if k not in ("id", "title", "source", "url")
        )
        facts.append(Fact(
            id=str(item.get("id") or f"{_prefix(path)}-{i}"),
            title=str(item.get("title") or item.get("label") or text[:80]),
            text=text,
            source=str(item.get("source", "")),
            url=str(item.get("url", "")),
            file=path.name,
        ))
    return facts


def _load_file(path: Path) -> list[Fact]:
    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown"):
        return _load_markdown(path.read_text(encoding="utf-8"), path)
    if suffix == ".txt":
        return _load_markdown(path.read_text(encoding="utf-8"), path)
    if suffix == ".pdf":
        return _load_pdf(path)
    if suffix == ".json":
        return _load_json(path)
    return []
