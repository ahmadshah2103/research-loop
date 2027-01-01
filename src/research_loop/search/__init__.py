"""Pluggable grounded search adapters and composite router."""

from research_loop.search.arxiv import ArxivAdapter, parse_arxiv_atom
from research_loop.search.context_dev import ContextDevAdapter, parse_context_dev_results
from research_loop.search.errors import (
    InvalidSearchURL,
    QueryBudgetExceeded,
    SearchAuthError,
    SearchError,
    SearchRateLimitError,
)
from research_loop.search.fetch import FetchedPage, UrlFetcher, html_to_text
from research_loop.search.open_web import OpenWebAdapter
from research_loop.search.router import SearchRouter, build_search_router, dedupe_results
from research_loop.search.types import SearchAdapter, SearchResult
from research_loop.search.urls import canonicalize_url, extract_http_urls, is_http_url

__all__ = [
    "ArxivAdapter",
    "ContextDevAdapter",
    "FetchedPage",
    "InvalidSearchURL",
    "OpenWebAdapter",
    "QueryBudgetExceeded",
    "SearchAdapter",
    "SearchAuthError",
    "SearchError",
    "SearchRateLimitError",
    "SearchResult",
    "SearchRouter",
    "UrlFetcher",
    "build_search_router",
    "canonicalize_url",
    "dedupe_results",
    "extract_http_urls",
    "html_to_text",
    "is_http_url",
    "parse_arxiv_atom",
    "parse_context_dev_results",
]
