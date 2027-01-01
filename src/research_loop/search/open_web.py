"""Zero-key open web fallback: DuckDuckGo HTML/lite, OpenAlex, Wikipedia."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx

from research_loop.router.headers import parse_retry_after
from research_loop.search.errors import SearchError
from research_loop.search.types import SearchResult
from research_loop.search.urls import is_http_url

DDG_HTML = "https://html.duckduckgo.com/html/"
DDG_LITE = "https://lite.duckduckgo.com/lite/"
OPENALEX = "https://api.openalex.org/works"
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
DEFAULT_USER_AGENT = "research-loop/0.3 (https://github.com/ahmadshah2103/research-loop)"
_DDG_BLOCK_STATUSES = {202, 403, 429}
_DDG_CHALLENGE_MARKERS = (
    "anomaly-modal",
    "bots use duckduckgo too",
    "challenge-form",
    "anomaly.js",
)

ClockFn = Callable[[], float]
SleepFn = Callable[[float], None]


class OpenWebAdapter:
    """Best-effort public search that works without any API key."""

    name = "open_web"

    def __init__(
        self,
        *,
        timeout_seconds: float = 20.0,
        user_agent: str = DEFAULT_USER_AGENT,
        client: httpx.Client | None = None,
        mailto: str | None = None,
        max_retry_wait_seconds: float = 5.0,
        clock_fn: ClockFn | None = None,
        sleep_fn: SleepFn | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.user_agent = user_agent
        self._client = client
        self._owns_client = client is None
        self.mailto = (mailto if mailto is not None else os.environ.get("OPENALEX_MAILTO", "")).strip()
        self.max_retry_wait_seconds = max(0.0, max_retry_wait_seconds)
        self.clock_fn: ClockFn = clock_fn or time.time
        self.sleep_fn: SleepFn = sleep_fn or time.sleep
        self._ddg_consecutive_202 = 0
        self._ddg_skip_remaining = 0
        self._ddg_cooldown_until = 0.0
        self.ddg_cooldown_queries = 6
        self.ddg_cooldown_seconds = 600.0

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        text = (query or "").strip()
        if not text:
            return []
        collected: list[SearchResult] = []
        producers = []
        if not self._ddg_in_cooldown():
            producers.extend((self._duckduckgo_html, self._duckduckgo_lite))
        elif self._ddg_skip_remaining > 0:
            self._ddg_skip_remaining -= 1
        producers.extend((self._openalex, self._wikipedia))
        for producer in producers:
            try:
                batch = producer(text, limit=limit)
            except (SearchError, httpx.HTTPError, ValueError, json.JSONDecodeError):
                batch = []
            collected.extend(batch)
            if len(_dedupe(collected)) >= limit:
                break
        return _dedupe(collected)[:limit]

    def _duckduckgo_html(self, query: str, *, limit: int) -> list[SearchResult]:
        response = self._get_ddg(DDG_HTML, params={"q": query})
        if response is None or is_ddg_challenge(response.text, response.status_code):
            return []
        self._ddg_consecutive_202 = 0
        return parse_ddg_html(response.text, limit=limit)

    def _duckduckgo_lite(self, query: str, *, limit: int) -> list[SearchResult]:
        response = self._get_ddg(DDG_LITE, params={"q": query})
        if response is None or is_ddg_challenge(response.text, response.status_code):
            return []
        self._ddg_consecutive_202 = 0
        return parse_ddg_lite(response.text, limit=limit)

    def _ddg_in_cooldown(self) -> bool:
        if self._ddg_skip_remaining > 0:
            return True
        return self.clock_fn() < self._ddg_cooldown_until

    def _note_ddg_status(self, status_code: int | None) -> None:
        if status_code == 202:
            self._ddg_consecutive_202 += 1
            if self._ddg_consecutive_202 >= 2:
                self._ddg_skip_remaining = self.ddg_cooldown_queries
                self._ddg_cooldown_until = self.clock_fn() + self.ddg_cooldown_seconds
                self._ddg_consecutive_202 = 0
            return
        if status_code == 200:
            self._ddg_consecutive_202 = 0

    def _get_ddg(self, url: str, *, params: dict[str, str]) -> httpx.Response | None:
        response = self._send(url, params=params, accept="text/html")
        if response is None:
            return None
        self._note_ddg_status(response.status_code)
        if response.status_code != 200:
            return None
        return response

    def _openalex(self, query: str, *, limit: int) -> list[SearchResult]:
        params = {"search": query, "per-page": str(max(1, min(limit, 10)))}
        if self.mailto:
            params["mailto"] = self.mailto
        response = self._get(
            OPENALEX,
            params=params,
            accept="application/json",
            retry_rate_limit=True,
        )
        if response is None:
            return []
        try:
            body = response.json()
        except ValueError:
            return []
        return parse_openalex(body, limit=limit)

    def _wikipedia(self, query: str, *, limit: int) -> list[SearchResult]:
        response = self._get(
            WIKIPEDIA,
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": str(max(1, min(limit, 10))),
                "format": "json",
                "utf8": "1",
            },
            accept="application/json",
        )
        if response is None:
            return []
        try:
            body = response.json()
        except ValueError:
            return []
        return parse_wikipedia(body, limit=limit)

    def _get(
        self,
        url: str,
        *,
        params: dict[str, str],
        accept: str = "*/*",
        retry_rate_limit: bool = False,
    ) -> httpx.Response | None:
        response = self._send(url, params=params, accept=accept)
        if response is None:
            return None
        if retry_rate_limit and response.status_code == 429:
            for _ in range(2):
                wait = parse_retry_after(
                    response.headers.get("Retry-After"), now=self.clock_fn()
                )
                if wait is None:
                    # OpenAlex shared-budget 429s often omit Retry-After.
                    wait = 2.0
                if not (0 < wait <= self.max_retry_wait_seconds):
                    break
                self.sleep_fn(wait)
                response = self._send(url, params=params, accept=accept)
                if response is None:
                    return None
                if response.status_code != 429:
                    break
        # DuckDuckGo answers automated clients with HTTP 202 challenge pages.
        # Treat any non-200 as a miss so later producers (OpenAlex) still run.
        if response.status_code != 200:
            return None
        return response

    def _send(self, url: str, *, params: dict[str, str], accept: str) -> httpx.Response | None:
        client = self._ensure_client()
        try:
            return client.get(
                url,
                params=params,
                headers={"User-Agent": self.user_agent, "Accept": accept},
                timeout=self.timeout_seconds,
                follow_redirects=True,
            )
        except httpx.HTTPError:
            return None

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client()
            self._owns_client = True
        return self._client


def is_ddg_challenge(html: str, status_code: int | None = None) -> bool:
    """Return True when DuckDuckGo served a bot-challenge or rate-limit page."""
    if status_code in _DDG_BLOCK_STATUSES:
        return True
    lowered = (html or "").lower()
    return any(marker in lowered for marker in _DDG_CHALLENGE_MARKERS)


def parse_ddg_html(html: str, *, limit: int = 5) -> list[SearchResult]:
    if is_ddg_challenge(html):
        return []
    parser = _DDGHTMLParser()
    parser.feed(html or "")
    parser.close()
    results: list[SearchResult] = []
    for item in parser.results:
        url = unwrap_ddg_url(item.get("url") or "")
        if not is_http_url(url):
            continue
        results.append(
            SearchResult(
                title=item.get("title") or url,
                url=url,
                snippet=item.get("snippet") or "",
                source="duckduckgo",
            )
        )
        if len(results) >= limit:
            break
    return results


def parse_ddg_lite(html: str, *, limit: int = 5) -> list[SearchResult]:
    if is_ddg_challenge(html):
        return []
    parser = _DDGLiteParser()
    parser.feed(html or "")
    parser.close()
    results: list[SearchResult] = []
    for item in parser.results:
        url = unwrap_ddg_url(item.get("url") or "")
        if not is_http_url(url):
            continue
        results.append(
            SearchResult(
                title=item.get("title") or url,
                url=url,
                snippet=item.get("snippet") or "",
                source="duckduckgo_lite",
            )
        )
        if len(results) >= limit:
            break
    return results


def parse_openalex(body: Any, *, limit: int = 5) -> list[SearchResult]:
    works = body.get("results") if isinstance(body, dict) else None
    if not isinstance(works, list):
        return []
    results: list[SearchResult] = []
    for work in works:
        if not isinstance(work, dict):
            continue
        url = _openalex_url(work)
        if not url:
            continue
        title = str(work.get("display_name") or work.get("title") or url)
        snippet = _openalex_abstract(work) or str(work.get("title") or "")
        published = work.get("publication_date")
        results.append(
            SearchResult(
                title=title,
                url=url,
                snippet=snippet[:800],
                published_at=str(published) if published else None,
                source="openalex",
                metadata={"openalex_id": work.get("id")},
            )
        )
        if len(results) >= limit:
            break
    return results


def parse_wikipedia(body: Any, *, limit: int = 5) -> list[SearchResult]:
    query = body.get("query") if isinstance(body, dict) else None
    rows = query.get("search") if isinstance(query, dict) else None
    if not isinstance(rows, list):
        return []
    results: list[SearchResult] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        slug = quote_plus(title.replace(" ", "_")).replace("+", "_")
        url = f"https://en.wikipedia.org/wiki/{slug}"
        snippet = _strip_tags(str(row.get("snippet") or ""))
        results.append(
            SearchResult(
                title=title,
                url=url,
                snippet=snippet,
                published_at=str(row.get("timestamp") or "") or None,
                source="wikipedia",
            )
        )
        if len(results) >= limit:
            break
    return results


def unwrap_ddg_url(url: str) -> str:
    raw = (url or "").strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urlparse(raw)
    if "duckduckgo.com" in (parsed.netloc or "") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        if target:
            return unquote(target)
    return raw


def _openalex_url(work: dict[str, Any]) -> str | None:
    doi = str(work.get("doi") or "").strip()
    if doi:
        if doi.startswith("http"):
            return doi if is_http_url(doi) else None
        return f"https://doi.org/{doi.removeprefix('https://doi.org/')}"
    landing = ""
    primary = work.get("primary_location") or {}
    if isinstance(primary, dict):
        landing = str(primary.get("landing_page_url") or "")
    if is_http_url(landing):
        return landing
    oid = str(work.get("id") or "")
    if is_http_url(oid):
        return oid
    return None


def _openalex_abstract(work: dict[str, Any]) -> str:
    inverted = work.get("abstract_inverted_index")
    if not isinstance(inverted, dict) or not inverted:
        return ""
    positions: list[tuple[int, str]] = []
    for word, indexes in inverted.items():
        if not isinstance(indexes, list):
            continue
        for index in indexes:
            try:
                positions.append((int(index), str(word)))
            except (TypeError, ValueError):
                continue
    positions.sort()
    return " ".join(word for _, word in positions)


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


def _dedupe(results: list[SearchResult]) -> list[SearchResult]:
    seen: set[str] = set()
    out: list[SearchResult] = []
    for item in results:
        key = item.canonical_url
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


class _DDGHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._capture: str | None = None
        self._current: dict[str, str] | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k: (v or "") for k, v in attrs}
        classes = attr.get("class", "")
        if tag == "a" and "result__a" in classes:
            self._current = {"url": attr.get("href", ""), "title": "", "snippet": ""}
            self._capture = "title"
            self._buf = []
        elif tag == "a" and "result__snippet" in classes and self._current is not None:
            self._capture = "snippet"
            self._buf = []
        elif tag in {"td", "div"} and "result__snippet" in classes and self._current is not None:
            self._capture = "snippet"
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if self._capture and tag in {"a", "td", "div"}:
            text = " ".join("".join(self._buf).split())
            if self._current is not None:
                self._current[self._capture] = text
                if self._capture == "snippet" or (
                    self._capture == "title" and self._current.get("url")
                ):
                    if self._capture == "snippet" or self._current.get("title"):
                        if self._current.get("url") and self._current not in self.results:
                            if self._capture == "snippet":
                                self.results.append(self._current)
            self._capture = None
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buf.append(data)


class _DDGLiteParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._in_link = False
        self._href = ""
        self._buf: list[str] = []
        self._last: dict[str, str] | None = None
        self._capture_snippet = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k: (v or "") for k, v in attrs}
        if tag == "a" and attr.get("href"):
            href = attr["href"]
            if href.startswith("http") or "uddg=" in href or href.startswith("//"):
                self._in_link = True
                self._href = href
                self._buf = []
        elif tag == "td" and "result-snippet" in attr.get("class", ""):
            self._capture_snippet = True
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_link:
            title = " ".join("".join(self._buf).split())
            if title and self._href:
                self._last = {"url": self._href, "title": title, "snippet": ""}
                self.results.append(self._last)
            self._in_link = False
            self._buf = []
        elif tag == "td" and self._capture_snippet:
            snippet = " ".join("".join(self._buf).split())
            if self._last is not None:
                self._last["snippet"] = snippet
            self._capture_snippet = False
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_link or self._capture_snippet:
            self._buf.append(data)
