"""arXiv Atom API adapter. Free, no API key, polite request pacing."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import httpx

from research_loop.search.errors import SearchError, SearchRateLimitError
from research_loop.search.types import SearchResult
from research_loop.search.urls import is_http_url

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
DEFAULT_BASE_URL = "https://export.arxiv.org/api/query"

ClockFn = Callable[[], float]
SleepFn = Callable[[float], None]


class ArxivAdapter:
    """Query the public arXiv API and parse Atom XML into grounded results."""

    name = "arxiv"

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 20.0,
        min_interval_seconds: float = 3.0,
        user_agent: str = "research-loop/0.2",
        client: httpx.Client | None = None,
        clock_fn: ClockFn | None = None,
        sleep_fn: SleepFn | None = None,
    ) -> None:
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.min_interval_seconds = max(0.0, min_interval_seconds)
        self.user_agent = user_agent
        self._client = client
        self._owns_client = client is None
        self.clock_fn: ClockFn = clock_fn or time.time
        self.sleep_fn: SleepFn = sleep_fn or time.sleep
        self._last_request_at: float | None = None

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        text = (query or "").strip()
        if not text:
            return []
        self._pace()
        params = {
            "search_query": f"all:{text}",
            "start": "0",
            "max_results": str(max(1, min(limit, 20))),
        }
        url = f"{self.base_url}?{urlencode(params)}"
        client = self._ensure_client()
        try:
            response = client.get(
                url,
                headers={"User-Agent": self.user_agent, "Accept": "application/atom+xml"},
                timeout=self.timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise SearchError(f"arXiv transport error: {exc}") from exc
        self._last_request_at = self.clock_fn()
        if response.status_code == 429:
            raise SearchRateLimitError("arXiv rate-limited the request", retry_after=3.0)
        if response.status_code >= 400:
            raise SearchError(f"arXiv request failed ({response.status_code})")
        return parse_arxiv_atom(response.text, limit=limit)

    def _pace(self) -> None:
        if self._last_request_at is None or self.min_interval_seconds <= 0:
            return
        elapsed = self.clock_fn() - self._last_request_at
        wait = self.min_interval_seconds - elapsed
        if wait > 0:
            self.sleep_fn(wait)

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client()
            self._owns_client = True
        return self._client


def parse_arxiv_atom(xml_text: str, *, limit: int = 5) -> list[SearchResult]:
    """Parse an arXiv Atom feed into SearchResult rows with canonical abs URLs."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise SearchError(f"arXiv Atom XML was not parseable: {exc}") from exc

    results: list[SearchResult] = []
    for entry in root.findall("atom:entry", ATOM_NS):
        parsed = _entry_to_result(entry)
        if parsed is None:
            continue
        results.append(parsed)
        if len(results) >= limit:
            break
    return results


def _entry_to_result(entry: ET.Element) -> SearchResult | None:
    title = _text(entry.find("atom:title", ATOM_NS))
    summary = _collapse(_text(entry.find("atom:summary", ATOM_NS)))
    published = _text(entry.find("atom:published", ATOM_NS)) or None
    authors = [
        _text(author.find("atom:name", ATOM_NS))
        for author in entry.findall("atom:author", ATOM_NS)
    ]
    authors = [name for name in authors if name]
    url = _canonical_entry_url(entry)
    if not url:
        return None
    snippet = summary[:600]
    metadata: dict[str, Any] = {
        "authors": authors,
        "arxiv_id": _arxiv_id_from_url(url),
    }
    primary = entry.find("arxiv:primary_category", ATOM_NS)
    if primary is not None and primary.get("term"):
        metadata["primary_category"] = primary.get("term")
    return SearchResult(
        title=_collapse(title) or url,
        url=url,
        snippet=snippet,
        published_at=published,
        source="arxiv",
        metadata=metadata,
    )


def _canonical_entry_url(entry: ET.Element) -> str | None:
    html_url: str | None = None
    abs_url: str | None = None
    for link in entry.findall("atom:link", ATOM_NS):
        href = (link.get("href") or "").strip()
        if not href:
            continue
        if href.startswith("http://"):
            href = "https://" + href[len("http://") :]
        rel = (link.get("rel") or "").lower()
        title = (link.get("title") or "").lower()
        if "arxiv.org/abs/" in href:
            abs_url = href.split("?")[0]
        elif rel == "alternate" or title == "html":
            html_url = href
    entry_id = _text(entry.find("atom:id", ATOM_NS))
    if entry_id.startswith("http://"):
        entry_id = "https://" + entry_id[len("http://") :]
    candidate = abs_url or html_url or entry_id
    if candidate and "arxiv.org/pdf/" in candidate:
        candidate = candidate.replace("/pdf/", "/abs/").removesuffix(".pdf")
    if not is_http_url(candidate):
        return None
    return candidate


def _arxiv_id_from_url(url: str) -> str:
    marker = "/abs/"
    if marker in url:
        return url.split(marker, 1)[1].rstrip("/")
    return url.rsplit("/", 1)[-1]


def _text(node: ET.Element | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _collapse(text: str) -> str:
    return " ".join((text or "").split())
