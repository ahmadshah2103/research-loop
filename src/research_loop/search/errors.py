"""Typed errors for grounded search adapters and the search router."""

from __future__ import annotations


class SearchError(Exception):
    """Base error for search adapter or router failures."""


class SearchRateLimitError(SearchError):
    """Adapter hit HTTP 429 or an equivalent quota wall."""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class SearchAuthError(SearchError):
    """Adapter credentials are missing, invalid, or unauthorized."""


class QueryBudgetExceeded(SearchError):
    """Raised when a cycle has already used its configured query cap."""


class InvalidSearchURL(SearchError):
    """Raised when a result URL is missing or is not http(s)."""


class UnsafeFetchURL(SearchError):
    """Raised when a URL is blocked by SSRF or scheme checks."""
