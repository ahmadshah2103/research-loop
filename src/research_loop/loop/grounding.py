"""Collect observed URLs and strip hallucinated citations from cycle outputs."""

from __future__ import annotations

import logging
import re
from typing import Any

from research_loop.search.urls import canonicalize_url, extract_http_urls, is_http_url
from research_loop.state.store import StateStore

logger = logging.getLogger(__name__)

_HTTP_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_QUANTITATIVE_RE = re.compile(
    r"(?:"
    r"\d+(?:\.\d+)?\s*(?:%|percent|ms|µs|us|ns|s|gb|mb|kb|tb|x|×)|"
    r"(?:p\d{2}|recall(?:@\d+)?|latency|throughput|qps|selectivity|dataset)"
    r".{0,24}\d|"
    r"\d.{0,24}(?:p\d{2}|recall(?:@\d+)?|latency|%|percent)|"
    r"\b\d+(?:\.\d+)?\b"
    r")",
    re.IGNORECASE,
)
_PUNCT_SPACE_RE = re.compile(r"\s*([,.;:!?()\[\]{}\"'`/\\-])\s*")
_WS_RE = re.compile(r"\s+")
LIVING_FILES = ("beliefs", "tensions", "analogies", "dead_ends", "discoveries")


def canonicalize_observed(url: str) -> str | None:
    if not is_http_url(url):
        return None
    try:
        return canonicalize_url(url)
    except Exception:
        return None


def collect_cycle_urls(
    *,
    search_results: list[dict[str, Any]] | None = None,
    fetched_pages: list[dict[str, Any]] | None = None,
    extra_results: list[dict[str, Any]] | None = None,
) -> set[str]:
    """Canonical URLs that actually appeared in this cycle's search/fetch evidence."""
    found: set[str] = set()
    for block in search_results or []:
        rows = block.get("results") if isinstance(block, dict) and "results" in block else None
        if rows is None and isinstance(block, dict) and block.get("url"):
            rows = [block]
        for item in rows or []:
            if isinstance(item, dict):
                _add_url(found, item.get("url"))
                _add_url(found, item.get("canonical_url"))
                metadata = item.get("metadata") or {}
                if isinstance(metadata, dict):
                    _add_url(found, metadata.get("canonical_url"))
    for page in fetched_pages or []:
        if isinstance(page, dict):
            _add_url(found, page.get("url"))
    for item in extra_results or []:
        if isinstance(item, dict):
            _add_url(found, item.get("url"))
    return found


def collect_living_urls(store: StateStore) -> set[str]:
    """URLs already recorded in living state or archive."""
    found: set[str] = set()
    for name in LIVING_FILES:
        for entry in store.read_entries(name) + store.read_archive(name):
            for url in extract_http_urls(entry.content):
                _add_url(found, url)
            sources = entry.metadata.get("sources") or []
            if isinstance(sources, str):
                sources = [sources]
            if isinstance(sources, list):
                for item in sources:
                    _add_url(found, str(item))
                    for url in extract_http_urls(str(item)):
                        _add_url(found, url)
    return found


def allowed_urls_for_cycle(
    store: StateStore,
    *,
    search_results: list[dict[str, Any]] | None = None,
    fetched_pages: list[dict[str, Any]] | None = None,
    extra_results: list[dict[str, Any]] | None = None,
    prior_grounded: list[str] | None = None,
) -> set[str]:
    allowed = collect_cycle_urls(
        search_results=search_results,
        fetched_pages=fetched_pages,
        extra_results=extra_results,
    )
    allowed |= collect_living_urls(store)
    for url in prior_grounded or []:
        _add_url(allowed, url)
    return allowed


def filter_url_list(urls: list[str], allowed: set[str]) -> tuple[list[str], list[str]]:
    kept: list[str] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        canon = canonicalize_observed(str(raw))
        if canon is None:
            dropped.append(str(raw))
            continue
        if canon not in allowed:
            dropped.append(str(raw))
            continue
        if canon not in seen:
            seen.add(canon)
            kept.append(canon)
    return kept, dropped


def strip_ungrounded_urls(text: str, allowed: set[str]) -> tuple[str, list[str]]:
    dropped: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        cleaned = raw.rstrip(".,;:)")
        canon = canonicalize_observed(cleaned)
        suffix = raw[len(cleaned) :]
        if canon is not None and canon in allowed:
            return raw
        dropped.append(cleaned)
        return suffix

    stripped = _HTTP_URL_RE.sub(_replace, text or "")
    stripped = re.sub(r"[ \t]{2,}", " ", stripped)
    stripped = re.sub(r" ?\n ?", "\n", stripped)
    return stripped.strip(), dropped


def ground_mapping_urls(row: dict[str, Any], allowed: set[str]) -> tuple[dict[str, Any], list[str]]:
    grounded = dict(row)
    dropped: list[str] = []
    sources = grounded.get("sources") or []
    if isinstance(sources, str):
        sources = [sources]
    kept, drop = filter_url_list([str(item) for item in sources], allowed)
    dropped.extend(drop)
    grounded["sources"] = kept
    if grounded.get("url"):
        kept_url, drop_url = filter_url_list([str(grounded["url"])], allowed)
        dropped.extend(drop_url)
        grounded["url"] = kept_url[0] if kept_url else ""
    for key in ("claim", "contradiction", "note"):
        if grounded.get(key):
            text, drop_text = strip_ungrounded_urls(str(grounded[key]), allowed)
            grounded[key] = text
            dropped.extend(drop_text)
    return grounded, dropped


def contains_quantitative_claim(text: str | None) -> bool:
    """Return True when *text* contains a numeric or metric claim."""
    return bool(_QUANTITATIVE_RE.search(text or ""))


def normalize_quote_text(text: str | None) -> str:
    """Case- and whitespace-normalize text, collapsing minor punctuation spacing."""
    lowered = (text or "").lower()
    collapsed = _WS_RE.sub(" ", lowered).strip()
    return _PUNCT_SPACE_RE.sub(r"\1", collapsed)


def collect_source_texts(
    *,
    search_results: list[dict[str, Any]] | None = None,
    fetched_pages: list[dict[str, Any]] | None = None,
    extra_results: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Map canonical source URLs to retrieved snippets and fetched page texts."""
    texts: dict[str, list[str]] = {}

    def _add(url: Any, blob: Any) -> None:
        canon = canonicalize_observed(str(url or ""))
        piece = str(blob or "").strip()
        if not canon or not piece:
            return
        texts.setdefault(canon, []).append(piece)

    for block in search_results or []:
        rows = block.get("results") if isinstance(block, dict) and "results" in block else None
        if rows is None and isinstance(block, dict) and block.get("url"):
            rows = [block]
        for item in rows or []:
            if not isinstance(item, dict):
                continue
            snippet = " ".join(
                part
                for part in (
                    str(item.get("title") or "").strip(),
                    str(item.get("snippet") or "").strip(),
                )
                if part
            )
            _add(item.get("url"), snippet)
            _add(item.get("canonical_url"), snippet)
            metadata = item.get("metadata") or {}
            if isinstance(metadata, dict):
                _add(metadata.get("canonical_url"), snippet)
    for page in fetched_pages or []:
        if isinstance(page, dict):
            _add(page.get("url"), page.get("text"))
    for item in extra_results or []:
        if isinstance(item, dict):
            snippet = " ".join(
                part
                for part in (
                    str(item.get("title") or "").strip(),
                    str(item.get("snippet") or "").strip(),
                    str(item.get("text") or "").strip(),
                )
                if part
            )
            _add(item.get("url"), snippet)
    return {url: "\n".join(parts) for url, parts in texts.items()}


def quote_in_cited_sources(
    quote: str | None,
    cited_urls: list[str],
    source_texts: dict[str, str],
) -> bool:
    """Return True when *quote* appears in the retrieved text of a cited source."""
    needle = normalize_quote_text(quote)
    if not needle or not cited_urls:
        return False
    compact_needle = needle.replace(" ", "")
    for raw in cited_urls:
        canon = canonicalize_observed(str(raw))
        haystack = source_texts.get(canon or "", "")
        if not haystack and canon:
            # Also accept texts stored under the original URL key.
            haystack = source_texts.get(str(raw), "")
        normalized = normalize_quote_text(haystack)
        if needle in normalized:
            return True
        if compact_needle and compact_needle in normalized.replace(" ", ""):
            return True
    return False


def quantitative_claim_is_grounded(
    statement: str,
    *,
    evidence_quote: str | None,
    sources: list[str],
    source_texts: dict[str, str],
) -> tuple[bool, str]:
    """Verify a quantitative claim against a verbatim quote in its cited sources."""
    if not contains_quantitative_claim(statement):
        return True, ""
    quote = (evidence_quote or "").strip()
    if not quote:
        return False, "quantitative claim lacked a required evidence_quote"
    if not sources:
        return False, "quantitative claim lacked grounded citations for evidence_quote"
    if not quote_in_cited_sources(quote, sources, source_texts):
        return False, "evidence_quote was not found in the cited source texts"
    return True, ""


def record_dropped(dropped: list[str], *, where: str) -> None:
    unique = []
    seen: set[str] = set()
    for url in dropped:
        if url and url not in seen:
            seen.add(url)
            unique.append(url)
    if unique:
        logger.info("Dropped ungrounded URLs in %s: %s", where, unique)


def _add_url(found: set[str], value: Any) -> None:
    if not value:
        return
    canon = canonicalize_observed(str(value))
    if canon:
        found.add(canon)
