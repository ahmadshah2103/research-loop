"""Composite search manager: fallback, URL dedupe, and per-cycle query budget."""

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


class SearchRouter:
    """Route queries across configured adapters without exceeding the cycle budget."""

    def __init__(
        self,
        adapters: list[SearchAdapter],
        *,
        max_queries_per_cycle: int = 3,
        max_results_per_query: int = 5,
        fetcher: UrlFetcher | None = None,
    ) -> None:
        if max_queries_per_cycle < 1:
            raise ValueError("max_queries_per_cycle must be >= 1")
        self.adapters = list(adapters)
        self.max_queries_per_cycle = max_queries_per_cycle
        self.max_results_per_query = max_results_per_query
        self.fetcher = fetcher
        self.queries_used = 0
        self.history: list[dict[str, Any]] = []

    @property
    def remaining(self) -> int:
        return max(0, self.max_queries_per_cycle - self.queries_used)

    def begin_cycle(self, *, queries_used: int = 0) -> None:
        self.queries_used = max(0, queries_used)
        if queries_used == 0:
            self.history = []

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
        collected: list[SearchResult] = []
        errors: list[str] = []
        for adapter in self.adapters:
            try:
                batch = adapter.search(text, limit=cap)
            except SearchRateLimitError as exc:
                errors.append(f"{adapter.name}: rate-limited ({exc.retry_after})")
                logger.info("Search adapter %s rate-limited; falling back", adapter.name)
                continue
            except SearchAuthError as exc:
                errors.append(f"{adapter.name}: auth ({exc})")
                logger.info("Search adapter %s unauthorized; falling back", adapter.name)
                continue
            except SearchError as exc:
                errors.append(f"{adapter.name}: {exc}")
                logger.info("Search adapter %s failed; falling back: %s", adapter.name, exc)
                continue
            except Exception as exc:  # noqa: BLE001 — degrade instead of crashing a cycle
                errors.append(f"{adapter.name}: {exc}")
                logger.info("Search adapter %s crashed; falling back: %s", adapter.name, exc)
                continue
            collected.extend(batch or [])
            if collected:
                break
        deduped = dedupe_results(collected)[:cap]
        self.history.append(
            {
                "query": text,
                "results": [item.to_dict() for item in deduped],
                "errors": errors,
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
    return SearchRouter(
        adapters,
        max_queries_per_cycle=config.max_queries_per_cycle,
        max_results_per_query=config.max_results_per_query,
        fetcher=fetcher,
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
