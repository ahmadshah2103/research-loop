"""Context.dev web search adapter with 429 / Retry-After handling."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from research_loop.config.secrets import mask_secret, redact_secrets
from research_loop.router.headers import parse_retry_after
from research_loop.search.errors import SearchAuthError, SearchError, SearchRateLimitError
from research_loop.search.types import SearchResult
from research_loop.search.urls import is_http_url

DEFAULT_BASE_URL = "https://api.context.dev/v1"

ClockFn = Callable[[], float]
SleepFn = Callable[[float], None]


class ContextDevAdapter:
    """Grounded web search via Context.dev. Degrades instead of crashing."""

    name = "context_dev"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 20.0,
        max_retry_wait_seconds: float = 5.0,
        user_agent: str = "research-loop/0.7 (https://github.com/ahmadshah2103/research-loop)",
        client: httpx.Client | None = None,
        clock_fn: ClockFn | None = None,
        sleep_fn: SleepFn | None = None,
    ) -> None:
        self.api_key = api_key or ""
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retry_wait_seconds = max(0.0, max_retry_wait_seconds)
        self.user_agent = user_agent
        self._client = client
        self._owns_client = client is None
        self.clock_fn: ClockFn = clock_fn or time.time
        self.sleep_fn: SleepFn = sleep_fn or time.sleep

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        text = (query or "").strip()
        if not text:
            return []
        if not self.api_key:
            raise SearchAuthError("CONTEXT_DEV_API_KEY is not configured")
        try:
            return self._search_once(text, limit=limit, allow_retry=True)
        except SearchRateLimitError:
            # Caller (SearchRouter) falls back to the next adapter.
            raise
        except SearchAuthError:
            raise
        except SearchError:
            return []

    def _search_once(self, query: str, *, limit: int, allow_retry: bool) -> list[SearchResult]:
        client = self._ensure_client()
        payload = {
            "query": query[:500],
            "limit": max(1, min(limit, 10)),
            "index": {"id": "web"},
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }
        try:
            response = client.post(
                f"{self.base_url}/search",
                json=payload,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise SearchError(
                redact_secrets(f"Context.dev transport error: {exc}", [self.api_key])
            ) from exc

        if response.status_code == 429:
            retry_after = parse_retry_after(
                response.headers.get("Retry-After"), now=self.clock_fn()
            )
            if (
                allow_retry
                and retry_after is not None
                and retry_after <= self.max_retry_wait_seconds
            ):
                self.sleep_fn(retry_after)
                return self._search_once(query, limit=limit, allow_retry=False)
            raise SearchRateLimitError(
                "Context.dev rate-limited the request",
                retry_after=retry_after,
            )
        if response.status_code in {401, 403}:
            raise SearchAuthError(
                f"Context.dev auth failed ({response.status_code}) for key "
                f"{mask_secret(self.api_key)}"
            )
        if response.status_code >= 400:
            raise SearchError(f"Context.dev search failed ({response.status_code})")
        try:
            body = response.json()
        except ValueError as exc:
            raise SearchError("Context.dev returned non-JSON") from exc
        return parse_context_dev_results(body, limit=limit)

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client()
            self._owns_client = True
        return self._client


def parse_context_dev_results(body: Any, *, limit: int = 5) -> list[SearchResult]:
    rows: list[Any]
    if isinstance(body, dict):
        rows = list(body.get("results") or [])
    elif isinstance(body, list):
        rows = body
    else:
        return []
    results: list[SearchResult] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not is_http_url(url):
            continue
        snippet = str(
            item.get("description") or item.get("snippet") or item.get("markdown") or ""
        )
        if isinstance(item.get("markdown"), dict):
            snippet = str(item["markdown"].get("markdown") or snippet)
        published = item.get("published_at")
        metadata = {
            "relevance": item.get("relevance"),
            "entities": item.get("entities") or [],
        }
        results.append(
            SearchResult(
                title=str(item.get("title") or url),
                url=url,
                snippet=snippet[:800],
                published_at=str(published) if published else None,
                source="context_dev",
                metadata=metadata,
            )
        )
        if len(results) >= limit:
            break
    return results
