"""Typed search results and the SearchAdapter protocol."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from research_loop.search.urls import canonicalize_url, require_http_url


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    published_at: str | None = None
    source: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.url = require_http_url(self.url)
        self.title = (self.title or "").strip() or self.url
        self.snippet = (self.snippet or "").strip()
        self.source = (self.source or "").strip()
        if self.metadata is None:
            self.metadata = {}
        self.metadata.setdefault("canonical_url", canonicalize_url(self.url))

    @property
    def canonical_url(self) -> str:
        return str(self.metadata.get("canonical_url") or canonicalize_url(self.url))

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "published_at": self.published_at,
            "source": self.source,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SearchResult:
        return cls(
            title=str(data.get("title") or ""),
            url=str(data.get("url") or ""),
            snippet=str(data.get("snippet") or ""),
            published_at=(str(data["published_at"]) if data.get("published_at") else None),
            source=str(data.get("source") or ""),
            metadata=dict(data.get("metadata") or {}),
        )


class SearchAdapter(Protocol):
    name: str

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        """Return grounded results for *query*. Every result carries an http(s) URL."""
        ...
