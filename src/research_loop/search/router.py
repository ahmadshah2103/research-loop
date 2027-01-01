"""Composite search manager: merge/fallback, URL dedupe, and per-cycle query budget."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from research_loop.config.models import SearchConfig
from research_loop.search.arxiv import ArxivAdapter
from research_loop.search.context_dev import ContextDevAdapter
from research_loop.search.errors import (
    QueryBudgetExceeded,
    SearchAuthError,
    SearchError,
    SearchRateLimitError,
)
from research_loop.search.fetch import FetchedPage, UrlFetcher
from research_loop.search.open_web import OpenWebAdapter
from research_loop.search.types import SearchAdapter, SearchResult
from research_loop.search.urls import canonicalize_url

logger = logging.getLogger(__name__)

VALID_SEARCH_MODES = ("merge", "fallback")


class SearchRouter:
    """Route queries across configured adapters without exceeding the cycle budget."""

    def __init__(
        self,
        adapters: list[SearchAdapter],
        *,
        max_queries_per_cycle: int = 3,
        max_results_per_query: int = 8,
        fetcher: UrlFetcher | None = None,
        mode: str | None = None,
    ) -> None:
        if max_queries_per_cycle < 1:
            raise ValueError("max_queries_per_cycle must be >= 1")
        self.adapters = list(adapters)
        self.max_queries_per_cycle = max_queries_per_cycle
        self.max_results_per_query = max_results_per_query
        self.fetcher = fetcher
        self.mode = _resolve_mode(mode, len(self.adapters))
        self.queries_used = 0
        self.history: list[dict[str, Any]] = []
        self.prior_art_query_budget = 0
        self.prior_art_queries_used = 0

    @property
    def remaining(self) -> int:
        return max(0, self.max_queries_per_cycle - self.queries_used)

    @property
    def prior_art_remaining(self) -> int:
        return max(0, self.prior_art_query_budget - self.prior_art_queries_used)

    def begin_cycle(self, *, queries_used: int = 0) -> None:
        self.queries_used = max(0, queries_used)
        if queries_used == 0:
            self.history = []
            self.prior_art_queries_used = 0

    def configure_prior_art(self, *, budget: int, used: int = 0) -> None:
        self.prior_art_query_budget = max(0, int(budget))
        self.prior_art_queries_used = max(0, int(used))

    def search(self, query: str, *, limit: int | None = None) -> list[SearchResult]:
        text = (query or "").strip()
        if not text:
            return []
        if self.remaining <= 0:
            raise QueryBudgetExceeded(
                f"Per-cycle query budget of {self.max_queries_per_cycle} is exhausted"
            )
        self.queries_used += 1
        cap = limit if limit is not None else self.max_results_per_query
        if self.mode == "merge":
            deduped, errors = self._search_merge(text, cap)
        else:
            deduped, errors = self._search_fallback(text, cap)
        self.history.append(
            {
                "query": text,
                "results": [item.to_dict() for item in deduped],
                "errors": errors,
                "mode": self.mode,
            }
        )
        return deduped

    def search_prior_art(self, query: str, *, limit: int | None = None) -> list[SearchResult]:
        """Search literature for the prior-art gate without consuming the explore/falsify budget."""
        text = (query or "").strip()
        if not text:
            return []
        if self.prior_art_remaining <= 0:
            raise QueryBudgetExceeded(
                f"Prior-art query budget of {self.prior_art_query_budget} is exhausted"
            )
        self.prior_art_queries_used += 1
        cap = limit if limit is not None else self.max_results_per_query
        if self.mode == "merge":
            deduped, errors = self._search_merge(text, cap)
        else:
            deduped, errors = self._search_fallback(text, cap)
        self.history.append(
            {
                "query": text,
                "results": [item.to_dict() for item in deduped],
                "errors": errors,
                "mode": self.mode,
                "prior_art": True,
            }
        )
        return deduped

    def fetch(self, url: str) -> FetchedPage | None:
        if self.fetcher is None:
            return None
        return self.fetcher.fetch(url)

    def close(self) -> None:
        for adapter in self.adapters:
            close = getattr(adapter, "close", None)
            if callable(close):
                close()
        if self.fetcher is not None:
            self.fetcher.close()

    def _search_fallback(self, text: str, cap: int) -> tuple[list[SearchResult], list[str]]:
        collected: list[SearchResult] = []
        errors: list[str] = []
        for adapter in self.adapters:
            batch, error = _query_adapter(adapter, text, cap)
            if error:
                errors.append(error)
                continue
            collected.extend(batch)
            if collected:
                break
        return dedupe_results(collected)[:cap], errors

    def _search_merge(self, text: str, cap: int) -> tuple[list[SearchResult], list[str]]:
        batches: list[list[SearchResult]] = []
        errors: list[str] = []
        for adapter in self.adapters:
            batch, error = _query_adapter(adapter, text, cap)
            if error:
                errors.append(error)
                continue
            batches.append(dedupe_results(batch))
        merged = interleave_results(batches, cap)
        return reserve_engineering_slots(merged, batches, cap), errors


def _query_adapter(
    adapter: SearchAdapter, text: str, cap: int
) -> tuple[list[SearchResult], str | None]:
    try:
        batch = adapter.search(text, limit=cap)
        return list(batch or []), None
    except SearchRateLimitError as exc:
        logger.info("Search adapter %s rate-limited; continuing", adapter.name)
        return [], f"{adapter.name}: rate-limited ({exc.retry_after})"
    except SearchAuthError as exc:
        logger.info("Search adapter %s unauthorized; continuing", adapter.name)
        return [], f"{adapter.name}: auth ({exc})"
    except SearchError as exc:
        logger.info("Search adapter %s failed; continuing: %s", adapter.name, exc)
        return [], f"{adapter.name}: {exc}"
    except Exception as exc:  # noqa: BLE001 — degrade instead of crashing a cycle
        logger.info("Search adapter %s crashed; continuing: %s", adapter.name, exc)
        return [], f"{adapter.name}: {exc}"


def _resolve_mode(mode: str | None, adapter_count: int) -> str:
    if mode is None:
        return "merge" if adapter_count > 1 else "fallback"
    value = str(mode).strip().lower()
    if value not in VALID_SEARCH_MODES:
        raise ValueError("search mode must be 'merge' or 'fallback'")
    return value


def dedupe_results(results: list[SearchResult]) -> list[SearchResult]:
    seen: set[str] = set()
    out: list[SearchResult] = []
    for item in results:
        key = canonicalize_url(item.url)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


_ACADEMIC_HOSTS = ("arxiv.org", "doi.org", "openalex.org")
MIN_ENGINEERING_SLOTS = 2


def is_academic_url(url: str) -> bool:
    canon = canonicalize_url(url)
    host = canon.split("/")[2] if "://" in canon else ""
    return any(host == academic or host.endswith("." + academic) for academic in _ACADEMIC_HOSTS)


def reserve_engineering_slots(
    merged: list[SearchResult],
    batches: list[list[SearchResult]],
    cap: int,
    *,
    min_slots: int = MIN_ENGINEERING_SLOTS,
) -> list[SearchResult]:
    """Keep at least *min_slots* non-academic engineering/web hits when they exist."""
    if cap <= 0:
        return []
    web_pool: list[SearchResult] = []
    seen_web: set[str] = set()
    for batch in batches:
        for item in batch:
            if is_academic_url(item.url):
                continue
            key = canonicalize_url(item.url)
            if key in seen_web:
                continue
            seen_web.add(key)
            web_pool.append(item)
    if not web_pool:
        return merged[:cap]
    reserved = min(min_slots, len(web_pool), cap)
    selected = list(merged[:cap])
    present = {canonicalize_url(item.url) for item in selected if not is_academic_url(item.url)}
    needed = [item for item in web_pool if canonicalize_url(item.url) not in present]
    while len(present) < reserved and needed:
        replacement = needed.pop(0)
        # Drop the last academic hit to free a slot, otherwise append if under cap.
        drop_at = next(
            (
                index
                for index in range(len(selected) - 1, -1, -1)
                if is_academic_url(selected[index].url)
            ),
            None,
        )
        if drop_at is None:
            if len(selected) < cap:
                selected.append(replacement)
            else:
                break
        else:
            selected[drop_at] = replacement
        present.add(canonicalize_url(replacement.url))
    return selected[:cap]


def interleave_results(batches: list[list[SearchResult]], cap: int) -> list[SearchResult]:
    """Round-robin across adapters, dropping canonical URL duplicates, up to *cap*."""
    seen: set[str] = set()
    out: list[SearchResult] = []
    index = 0
    while len(out) < cap:
        progressed = False
        for batch in batches:
            if index >= len(batch):
                continue
            progressed = True
            item = batch[index]
            key = canonicalize_url(item.url)
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
            if len(out) >= cap:
                return out
        if not progressed:
            break
        index += 1
    return out


def build_search_router(
    config: SearchConfig,
    *,
    client: httpx.Client | None = None,
    adapters: list[SearchAdapter] | None = None,
    clock_fn: Any = None,
    sleep_fn: Any = None,
) -> SearchRouter:
    if adapters is None:
        adapters = _adapters_from_config(
            config, client=client, clock_fn=clock_fn, sleep_fn=sleep_fn
        )
    fetcher = UrlFetcher(
        timeout_seconds=config.timeout_seconds,
        max_bytes=config.max_fetch_bytes,
        user_agent=config.user_agent,
        client=client,
    )
    mode = config.resolved_mode(len(adapters))
    return SearchRouter(
        adapters,
        max_queries_per_cycle=config.max_queries_per_cycle,
        max_results_per_query=config.max_results_per_query,
        fetcher=fetcher,
        mode=mode,
    )


def _adapters_from_config(
    config: SearchConfig,
    *,
    client: httpx.Client | None,
    clock_fn: Any,
    sleep_fn: Any,
) -> list[SearchAdapter]:
    built: list[SearchAdapter] = []
    names = list(config.adapters)
    if config.context_dev_api_key and "context_dev" not in names:
        names.insert(0, "context_dev")
    if not config.context_dev_api_key:
        names = [name for name in names if name != "context_dev"]
    # Always keep a zero-key fallback so the loop can run out of the box.
    for required in ("arxiv", "open_web"):
        if required not in names:
            names.append(required)
    for name in names:
        if name == "context_dev" and config.context_dev_api_key:
            built.append(
                ContextDevAdapter(
                    config.context_dev_api_key,
                    base_url=config.context_dev_base_url,
                    timeout_seconds=config.timeout_seconds,
                    max_retry_wait_seconds=config.max_retry_wait_seconds,
                    user_agent=config.user_agent,
                    client=client,
                    clock_fn=clock_fn,
                    sleep_fn=sleep_fn,
                )
            )
        elif name == "arxiv":
            built.append(
                ArxivAdapter(
                    timeout_seconds=config.timeout_seconds,
                    min_interval_seconds=config.arxiv_min_interval_seconds,
                    user_agent=config.user_agent,
                    client=client,
                    clock_fn=clock_fn,
                    sleep_fn=sleep_fn,
                )
            )
        elif name == "open_web":
            built.append(
                OpenWebAdapter(
                    timeout_seconds=config.timeout_seconds,
                    user_agent=config.user_agent,
                    client=client,
                    max_retry_wait_seconds=config.max_retry_wait_seconds,
                    clock_fn=clock_fn,
                    sleep_fn=sleep_fn,
                )
            )
    return built
