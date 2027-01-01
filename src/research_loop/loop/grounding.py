"""Collect observed URLs and strip hallucinated citations from cycle outputs."""

from __future__ import annotations

import logging
import re
from typing import Any

from research_loop.search.urls import canonicalize_url, extract_http_urls, is_http_url
from research_loop.state.store import StateStore

logger = logging.getLogger(__name__)

_HTTP_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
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
