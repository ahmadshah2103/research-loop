"""Grounded search adapters, fetcher, dedupe, and query budget."""

from __future__ import annotations

import httpx
import pytest

from research_loop.search.arxiv import ArxivAdapter, build_arxiv_search_query, parse_arxiv_atom
from research_loop.search.context_dev import ContextDevAdapter
from research_loop.search.errors import InvalidSearchURL, QueryBudgetExceeded, SearchRateLimitError
from research_loop.search.fetch import UrlFetcher, html_to_text
from research_loop.search.open_web import (
    OpenWebAdapter,
    is_ddg_challenge,
    parse_ddg_html,
    parse_openalex,
    parse_wikipedia,
)
from research_loop.search.router import SearchRouter, dedupe_results
from research_loop.search.types import SearchResult
from research_loop.search.urls import canonicalize_url
from tests.conftest import FakeClock, mock_client

ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <title>Attention Is All You Need</title>
    <summary>We propose the Transformer, a model architecture eschewing recurrence.</summary>
    <published>2017-06-12T00:00:00Z</published>
    <author><name>Ashish Vaswani</name></author>
    <author><name>Noam Shazeer</name></author>
    <link href="http://arxiv.org/abs/1706.03762v7" rel="alternate" type="text/html"/>
    <link href="http://arxiv.org/pdf/1706.03762v7" rel="related" type="application/pdf" title="pdf"/>
    <arxiv:primary_category term="cs.CL"/>
  </entry>
</feed>
"""

DDG_HTML = """
<html><body>
  <a rel="nofollow" class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Fpaper">Example Paper</a>
  <a class="result__snippet">A grounded snippet about the paper.</a>
</body></html>
"""


def test_search_result_requires_http_url() -> None:
    with pytest.raises(InvalidSearchURL):
        SearchResult(title="x", url="ftp://example.test/x", snippet="nope", source="test")
    result = SearchResult(
        title="Paper",
        url="https://Example.test/Path/?utm_source=abc",
        snippet="hi",
        source="test",
    )
    assert result.url.startswith("https://")
    assert "utm_source" not in result.canonical_url


def test_canonicalize_arxiv_pdf_and_abs() -> None:
    assert canonicalize_url("http://arxiv.org/pdf/1706.03762v7.pdf") == "https://arxiv.org/abs/1706.03762"
    assert canonicalize_url("https://arxiv.org/abs/1706.03762v7") == "https://arxiv.org/abs/1706.03762"


def test_parse_arxiv_atom_extracts_title_abstract_authors_and_https_url() -> None:
    results = parse_arxiv_atom(ARXIV_ATOM, limit=5)
    assert len(results) == 1
    item = results[0]
    assert item.title == "Attention Is All You Need"
    assert "Transformer" in item.snippet
    assert item.url.startswith("https://arxiv.org/abs/")
    assert item.published_at == "2017-06-12T00:00:00Z"
    assert item.metadata["authors"] == ["Ashish Vaswani", "Noam Shazeer"]
    assert item.source == "arxiv"


def test_arxiv_adapter_paces_and_parses(clock: FakeClock) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        assert "export.arxiv.org/api/query" in str(request.url)
        return httpx.Response(200, text=ARXIV_ATOM, headers={"content-type": "application/atom+xml"})

    adapter = ArxivAdapter(
        client=mock_client(handler),
        min_interval_seconds=3.0,
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    first = adapter.search("transformer", limit=3)
    second = adapter.search("attention", limit=3)
    assert first[0].url.startswith("https://")
    assert second[0].source == "arxiv"
    assert calls["n"] == 2
    assert clock.sleeps == [3.0]


EMPTY_ARXIV_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"></feed>
"""

DDG_CHALLENGE_HTML = """
<html><body>
  <div class="anomaly-modal__title">Unfortunately, bots use DuckDuckGo too.</div>
  <form id="challenge-form" action="//duckduckgo.com/anomaly.js"></form>
</body></html>
"""

OPENALEX_FILTERED_ANN = {
    "results": [
        {
            "id": "https://openalex.org/W440123",
            "display_name": "ACORN: Performant and Predicate-Agnostic Search",
            "doi": "https://doi.org/10.48550/arXiv.2403.04871",
            "publication_date": "2024-03-07",
            "abstract_inverted_index": {"Predicate": [0], "agnostic": [1], "search": [2]},
        }
    ]
}


def test_arxiv_multiword_query_uses_and_not_or() -> None:
    query = build_arxiv_search_query("filtered ANN HNSW selectivity cliff")
    assert query == "all:filtered AND all:ANN AND all:HNSW AND all:selectivity"
    assert " OR " not in query


def test_arxiv_adapter_ands_tokens_and_relaxes_empty_feeds(clock: FakeClock) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        search_query = request.url.params.get("search_query") or ""
        seen.append(search_query)
        if search_query.count(" AND ") >= 2:
            return httpx.Response(200, text=EMPTY_ARXIV_FEED)
        return httpx.Response(200, text=ARXIV_ATOM, headers={"content-type": "application/atom+xml"})

    adapter = ArxivAdapter(
        client=mock_client(handler),
        min_interval_seconds=3.0,
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    results = adapter.search("filtered ANN HNSW selectivity cliff", limit=3)
    assert results[0].url.startswith("https://arxiv.org/abs/")
    assert seen[0] == "all:filtered AND all:ANN AND all:HNSW AND all:selectivity"
    assert seen[1] == "all:filtered AND all:ANN"
    assert clock.sleeps == [3.0]


def test_ddg_202_challenge_falls_through_to_openalex() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "duckduckgo.com" in url:
            return httpx.Response(202, text=DDG_CHALLENGE_HTML, headers={"content-type": "text/html"})
        if "api.openalex.org" in url:
            return httpx.Response(200, json=OPENALEX_FILTERED_ANN)
        return httpx.Response(503, text="nope")

    adapter = OpenWebAdapter(client=mock_client(handler), mailto="")
    results = adapter.search("ACORN filtered vector search", limit=3)
    assert results
    assert results[0].source == "openalex"
    assert "ACORN" in results[0].title
    assert is_ddg_challenge(DDG_CHALLENGE_HTML, 202)
    assert parse_ddg_html(DDG_CHALLENGE_HTML) == []


def test_ddg_403_falls_through_to_openalex() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "duckduckgo.com" in url:
            return httpx.Response(403, text="forbidden")
        if "api.openalex.org" in url:
            return httpx.Response(200, json=OPENALEX_FILTERED_ANN)
        return httpx.Response(503, text="nope")

    adapter = OpenWebAdapter(client=mock_client(handler), mailto="")
    results = adapter.search("Filtered-DiskANN predicate search", limit=3)
    assert results[0].source == "openalex"


def test_openalex_retries_short_429(clock: FakeClock) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "duckduckgo.com" in url:
            return httpx.Response(202, text=DDG_CHALLENGE_HTML)
        if "api.openalex.org" not in url:
            return httpx.Response(503, text="skip")
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "slow"}, headers={"Retry-After": "2"})
        return httpx.Response(200, json=OPENALEX_FILTERED_ANN)

    adapter = OpenWebAdapter(
        client=mock_client(handler),
        mailto="",
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        max_retry_wait_seconds=5.0,
    )
    results = adapter.search("filtered ANN HNSW selectivity cliff", limit=3)
    assert results[0].source == "openalex"
    assert clock.sleeps == [2.0]
    assert calls["n"] == 2


def test_openalex_retries_429_without_retry_after(clock: FakeClock) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "duckduckgo.com" in url:
            return httpx.Response(202, text=DDG_CHALLENGE_HTML)
        if "api.openalex.org" not in url:
            return httpx.Response(503, text="skip")
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "budget"})
        return httpx.Response(200, json=OPENALEX_FILTERED_ANN)

    adapter = OpenWebAdapter(
        client=mock_client(handler),
        mailto="",
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        max_retry_wait_seconds=5.0,
    )
    results = adapter.search("filtered ANN", limit=3)
    assert results[0].source == "openalex"
    assert clock.sleeps == [2.0]
    assert calls["n"] == 2


def test_search_router_survives_arxiv_failure_and_ddg_block() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "export.arxiv.org" in url:
            return httpx.Response(503, text="unavailable")
        if "duckduckgo.com" in url:
            return httpx.Response(202, text=DDG_CHALLENGE_HTML)
        if "api.openalex.org" in url:
            return httpx.Response(200, json=OPENALEX_FILTERED_ANN)
        return httpx.Response(404, text="missing")

    client = mock_client(handler)
    router = SearchRouter(
        [
            ArxivAdapter(client=client, min_interval_seconds=0.0),
            OpenWebAdapter(client=client, mailto=""),
        ],
        max_queries_per_cycle=2,
        max_results_per_query=5,
    )
    router.begin_cycle()
    results = router.search("ACORN filtered vector search")
    assert results
    assert results[0].source == "openalex"
    assert results[0].url.startswith("https://")
    assert router.history[0]["errors"]
    assert any("arxiv" in err for err in router.history[0]["errors"])


def test_context_dev_parses_results_and_retries_short_429(clock: FakeClock) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        assert request.headers.get("Authorization") == "Bearer ctxt_secret_key"
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "slow down"}, headers={"Retry-After": "2"})
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.test/grounded",
                        "title": "Grounded hit",
                        "description": "Evidence snippet",
                        "published_at": "2026-01-01T00:00:00Z",
                    },
                    {"url": "not-a-url", "title": "dropped", "description": "x"},
                ]
            },
        )

    adapter = ContextDevAdapter(
        "ctxt_secret_key",
        client=mock_client(handler),
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        max_retry_wait_seconds=5.0,
    )
    results = adapter.search("prediction error", limit=5)
    assert len(results) == 1
    assert results[0].url == "https://example.test/grounded"
    assert results[0].source == "context_dev"
    assert clock.sleeps == [2.0]
    assert "ctxt_secret_key" not in repr(results[0])


def test_context_dev_long_429_raises_for_fallback(clock: FakeClock) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "quota"}, headers={"Retry-After": "120"})

    adapter = ContextDevAdapter(
        "ctxt_secret_key",
        client=mock_client(handler),
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        max_retry_wait_seconds=5.0,
    )
    with pytest.raises(SearchRateLimitError) as exc:
        adapter.search("query")
    assert exc.value.retry_after == 120.0
    assert clock.sleeps == []


def test_open_web_falls_back_across_zero_key_sources() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "html.duckduckgo.com" in url:
            return httpx.Response(200, text=DDG_HTML, headers={"content-type": "text/html"})
        return httpx.Response(503, text="nope")

    adapter = OpenWebAdapter(client=mock_client(handler))
    results = adapter.search("surprise driven research", limit=3)
    assert results
    assert results[0].url == "https://example.test/paper"
    parsed = parse_ddg_html(DDG_HTML)
    assert parsed[0].url.startswith("https://")


def test_openalex_and_wikipedia_parsers() -> None:
    openalex = parse_openalex(
        {
            "results": [
                {
                    "id": "https://openalex.org/W123",
                    "display_name": "A work",
                    "doi": "https://doi.org/10.1000/xyz",
                    "publication_date": "2020-01-02",
                    "abstract_inverted_index": {"Hello": [0], "world": [1]},
                }
            ]
        }
    )
    assert openalex[0].url == "https://doi.org/10.1000/xyz"
    assert openalex[0].snippet == "Hello world"
    wiki = parse_wikipedia(
        {"query": {"search": [{"title": "Predictive coding", "snippet": "A <span>theory</span>"}]}}
    )
    assert wiki[0].url.startswith("https://en.wikipedia.org/wiki/")
    assert "theory" in wiki[0].snippet


def test_url_fetcher_extracts_html_and_skips_binary() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/bin"):
            return httpx.Response(
                200,
                content=b"\x00\x01\x02binary",
                headers={"content-type": "application/octet-stream"},
            )
        html = "<html><body><script>secret()</script><p>Visible claim.</p></body></html>"
        return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

    fetcher = UrlFetcher(client=mock_client(handler), max_bytes=10_000)
    page = fetcher.fetch("https://example.test/page")
    assert page is not None
    assert "Visible claim." in page.text
    assert "secret()" not in page.text
    assert fetcher.fetch("https://example.test/bin") is None
    assert "Hello" in html_to_text("<p>Hello</p>")


def test_url_fetcher_enforces_byte_cap() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="abcdefghij" * 50,
            headers={"content-type": "text/plain"},
        )

    fetcher = UrlFetcher(client=mock_client(handler), max_bytes=20)
    page = fetcher.fetch("https://example.test/plain")
    assert page is not None
    assert page.truncated is True
    assert len(page.text) <= 20


def test_dedupe_results_by_canonical_url() -> None:
    a = SearchResult(title="A", url="https://arxiv.org/abs/1706.03762v1", snippet="one", source="arxiv")
    b = SearchResult(title="B", url="http://arxiv.org/pdf/1706.03762.pdf", snippet="two", source="open_web")
    c = SearchResult(title="C", url="https://example.test/other", snippet="three", source="open_web")
    deduped = dedupe_results([a, b, c])
    assert [item.title for item in deduped] == ["A", "C"]


class _StubAdapter:
    def __init__(self, name: str, results: list[SearchResult] | Exception) -> None:
        self.name = name
        self._results = results
        self.calls = 0

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        self.calls += 1
        if isinstance(self._results, Exception):
            raise self._results
        return list(self._results)


def test_search_router_falls_back_and_enforces_query_budget() -> None:
    failing = _StubAdapter("context_dev", SearchRateLimitError("nope", retry_after=30))
    hit = SearchResult(
        title="Fallback",
        url="https://example.test/fallback",
        snippet="ok",
        source="arxiv",
    )
    backup = _StubAdapter("arxiv", [hit])
    router = SearchRouter([failing, backup], max_queries_per_cycle=2, max_results_per_query=5)
    router.begin_cycle()
    first = router.search("q1")
    second = router.search("q2")
    assert first[0].url == "https://example.test/fallback"
    assert second[0].source == "arxiv"
    assert failing.calls == 2
    assert backup.calls == 2
    with pytest.raises(QueryBudgetExceeded):
        router.search("q3")
    assert router.remaining == 0
