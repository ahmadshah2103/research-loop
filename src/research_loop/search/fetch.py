"""Bounded URL fetcher with HTML-to-text extraction."""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

import httpx

from research_loop.search.errors import InvalidSearchURL, UnsafeFetchURL
from research_loop.search.urls import canonicalize_url, require_safe_http_url

_SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe"}
_TEXT_PREFIXES = (
    "text/",
    "application/json",
    "application/xml",
    "application/xhtml",
    "application/atom+xml",
    "application/rss+xml",
)


@dataclass
class FetchedPage:
    url: str
    text: str
    content_type: str
    status_code: int
    truncated: bool = False


class UrlFetcher:
    """Fetch a page with timeout and byte cap; skip non-text responses."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 20.0,
        max_bytes: int = 500_000,
        user_agent: str = "research-loop/0.3 (https://github.com/ahmadshah2103/research-loop)",
        client: httpx.Client | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        self._client = client
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def fetch(self, url: str) -> FetchedPage | None:
        try:
            target = require_safe_http_url(url)
        except (UnsafeFetchURL, InvalidSearchURL, ValueError):
            return None
        html_url = arxiv_html_url(target)
        if html_url:
            page = self._fetch_once(html_url)
            if page is not None:
                return page
        return self._fetch_once(target)

    def _fetch_once(self, url: str) -> FetchedPage | None:
        try:
            target = require_safe_http_url(url)
        except (UnsafeFetchURL, InvalidSearchURL, ValueError):
            return None
        client = self._ensure_client()
        status_code = 0
        content_type = ""
        final_url = target
        truncated = False
        raw = b""
        try:
            with client.stream(
                "GET",
                target,
                headers={"User-Agent": self.user_agent, "Accept": "text/html, text/plain, */*"},
                follow_redirects=True,
                timeout=self.timeout_seconds,
            ) as response:
                status_code = response.status_code
                content_type = (response.headers.get("content-type") or "").split(";")[0].strip()
                final_url = str(response.url) if response.url else target
                if status_code >= 400:
                    return None
                if content_type and not _is_text_type(content_type):
                    return None
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    if not chunk:
                        continue
                    remaining = self.max_bytes - total
                    if remaining <= 0:
                        truncated = True
                        break
                    if len(chunk) > remaining:
                        chunks.append(chunk[:remaining])
                        truncated = True
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                raw = b"".join(chunks)
        except (httpx.HTTPError, ValueError):
            return None

        if not raw or _looks_binary(raw):
            return None
        text = _decode(raw)
        if "html" in content_type.lower() or _looks_html(text):
            text = html_to_text(text)
        text = _normalize_fetched_text(text)
        if not text:
            return None
        try:
            final_url = require_safe_http_url(final_url)
        except (UnsafeFetchURL, InvalidSearchURL, ValueError):
            return None
        if urlparse(final_url).scheme not in {"http", "https"}:
            final_url = target
        return FetchedPage(
            url=final_url,
            text=text[: self.max_bytes],
            content_type=content_type or "text/plain",
            status_code=status_code,
            truncated=truncated,
        )

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client()
            self._owns_client = True
        return self._client


def _normalize_fetched_text(text: str) -> str:
    """Collapse intra-line whitespace while preserving paragraph and heading breaks."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    collapsed: list[str] = []
    blank = False
    for line in lines:
        if not line:
            if collapsed and not blank:
                collapsed.append("")
            blank = True
            continue
        collapsed.append(line)
        blank = False
    return "\n".join(collapsed).strip()


def html_to_text(html: str) -> str:
    parser = _HTMLTextExtractor()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return html or ""
    return parser.text()


def _is_text_type(content_type: str) -> bool:
    lowered = content_type.lower()
    return any(lowered.startswith(prefix) for prefix in _TEXT_PREFIXES)


def _looks_html(text: str) -> bool:
    head = text.lstrip()[:200].lower()
    return head.startswith("<!doctype html") or head.startswith("<html") or "<body" in head


def _looks_binary(raw: bytes) -> bool:
    return b"\x00" in raw[:1024]


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _SKIP_TAGS:
            self._skip += 1
        elif tag.lower() in {"p", "div", "br", "li", "h1", "h2", "h3", "tr"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in _SKIP_TAGS and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip and data:
            self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts)


def arxiv_html_url(url: str) -> str | None:
    """Return the arXiv HTML full-text URL for an abs/pdf/html citation, else None."""
    try:
        canon = canonicalize_url(url)
    except Exception:
        return None
    prefix = "https://arxiv.org/abs/"
    if not canon.startswith(prefix):
        return None
    paper_id = canon[len(prefix) :]
    if not paper_id:
        return None
    return f"https://arxiv.org/html/{paper_id}"


def fetched_to_dict(page: FetchedPage) -> dict[str, Any]:
    return {
        "url": page.url,
        "text": page.text,
        "content_type": page.content_type,
        "status_code": page.status_code,
        "truncated": page.truncated,
    }
