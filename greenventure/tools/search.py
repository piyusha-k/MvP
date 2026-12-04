"""Free web evidence tools: search + page reader.

web_search   : DuckDuckGo/Bing/Brave... via the free `ddgs` metasearch package,
               falling back to Wikipedia's public search API.
read_webpage : downloads one page (HTML or PDF) and returns the passages most
               relevant to what the agent is looking for, so it can quote a
               figure and name the publisher.

Every URL these tools return is remembered by the session; the business-model
engine only accepts ``web:<URL>`` citations for URLs that were actually
retrieved, so the agent cannot cite a source it never saw.
"""

from __future__ import annotations

import asyncio
import io
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx

USER_AGENT = "Mozilla/5.0 (compatible; GreenVentureAdvisor/1.0; +research assistant)"
SEARCH_TIMEOUT = 10.0
FETCH_TIMEOUT = 12.0


class ToolUnavailable(RuntimeError):
    """A tool could not reach its service; the agent should say so, not guess."""


# ----------------------------------------------------------------- web search
def _ddgs_search(query: str, max_results: int) -> list[dict]:
    from ddgs import DDGS  # imported lazily: optional at import time

    rows = DDGS(timeout=int(SEARCH_TIMEOUT)).text(query, max_results=max_results, region="wt-wt", backend="auto")
    return [
        {"title": r.get("title", ""), "url": r.get("href") or r.get("url", ""), "snippet": r.get("body", "")}
        for r in rows
        if r.get("href") or r.get("url")
    ]


async def _wikipedia_search(query: str, max_results: int) -> list[dict]:
    params = {
        "action": "query", "list": "search", "srsearch": query, "format": "json",
        "srlimit": max_results, "utf8": 1,
    }
    async with httpx.AsyncClient(timeout=SEARCH_TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
        resp = await client.get("https://en.wikipedia.org/w/api.php", params=params)
        resp.raise_for_status()
        hits = resp.json().get("query", {}).get("search", [])
    return [
        {
            "title": h["title"],
            "url": "https://en.wikipedia.org/wiki/" + h["title"].replace(" ", "_"),
            "snippet": unescape(re.sub(r"<[^>]+>", "", h.get("snippet", ""))),
        }
        for h in hits
    ]


async def web_search(query: str, max_results: int = 5) -> dict:
    max_results = max(1, min(int(max_results or 5), 8))
    errors = []
    try:
        rows = await asyncio.wait_for(asyncio.to_thread(_ddgs_search, query, max_results), SEARCH_TIMEOUT + 5)
        if rows:
            return {"provider": "ddgs (DuckDuckGo/Bing/Brave metasearch)", "results": rows}
        errors.append("metasearch returned no results")
    except Exception as exc:  # network, rate limit, timeout
        errors.append(f"metasearch failed: {type(exc).__name__}")
    try:
        rows = await _wikipedia_search(query, max_results)
        if rows:
            return {"provider": "Wikipedia search (fallback)", "results": rows, "note": "; ".join(errors)}
        errors.append("wikipedia returned no results")
    except Exception as exc:
        errors.append(f"wikipedia failed: {type(exc).__name__}")
    raise ToolUnavailable("Web search unavailable (" + "; ".join(errors) + ")")


# --------------------------------------------------------------- page reader
class _TextExtractor(HTMLParser):
    _SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}
    _BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "section", "article", "br", "td", "th", "table"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(html)
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return parser.title.strip(), text.strip()


def pdf_to_text(data: bytes, max_pages: int = 40) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for i, page in enumerate(reader.pages[:max_pages], 1):
        pages.append(f"[page {i}]\n" + (page.extract_text() or ""))
    return "\n\n".join(pages)


def best_passages(text: str, focus: str, limit_chars: int = 3500) -> list[str]:
    """Return the paragraphs that best match the focus words (numbers get a bonus)."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[A-Z0-9•\-])", text) if len(p.strip()) > 30]
    words = {w for w in re.findall(r"[a-z0-9]+", focus.lower()) if len(w) > 2}
    scored = []
    for idx, p in enumerate(paras):
        low = p.lower()
        score = sum(low.count(w) for w in words)
        if score and re.search(r"\d", p):
            score += 1.5
        if score:
            scored.append((score, idx, p))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, used = [], 0
    for _, _, p in scored:
        p = p[:900]
        if used + len(p) > limit_chars:
            break
        out.append(p)
        used += len(p)
    return out


async def read_webpage(url: str, focus: str = "") -> dict:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("url must be a full http(s) URL")
    host = parsed.hostname or ""
    if host in ("localhost",) or host.startswith(("127.", "10.", "192.168.", "169.254.")) or host.endswith(".local"):
        raise ValueError("local/private addresses are not allowed")
    try:
        async with httpx.AsyncClient(
            timeout=FETCH_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise ToolUnavailable(f"Could not fetch page: {type(exc).__name__} {getattr(exc, 'response', '') or ''}") from exc

    ctype = resp.headers.get("content-type", "").lower()
    if "pdf" in ctype or url.lower().endswith(".pdf"):
        title, text = url.rsplit("/", 1)[-1], await asyncio.to_thread(pdf_to_text, resp.content)
    else:
        title, text = html_to_text(resp.text[:2_000_000])
    if not text:
        raise ToolUnavailable("Page had no readable text")
    passages = best_passages(text, focus) if focus else []
    if not passages:
        passages = [text[:3500]]
    return {
        "url": str(resp.url),
        "requested_url": url,
        "publisher_domain": urlparse(str(resp.url)).hostname,
        "title": title[:200],
        "passages": passages,
        "note": "Quote figures exactly as written and cite as web:<url>. If the figure you need is not here, say so.",
    }
