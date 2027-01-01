"""Live zero-key search smoke runner used by the opt-in test and CLI script."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from research_loop.search.arxiv import ArxivAdapter
from research_loop.search.fetch import UrlFetcher
from research_loop.search.open_web import OpenWebAdapter, parse_openalex
from research_loop.search.router import SearchRouter, dedupe_results
from research_loop.search.types import SearchResult
from research_loop.search.urls import is_http_url

SMOKE_QUERIES = (
    "filtered ANN HNSW selectivity cliff",
    "ACORN filtered vector search",
    "Filtered-DiskANN predicate search",
)

_RELEVANCE_TERMS = (
    "ann",
    "hnsw",
    "vector",
    "filter",
    "filtered",
    "selectivity",
    "acorn",
    "diskann",
    "predicate",
    "nearest",
    "neighbor",
    "neighbour",
    "embedding",
    "hybrid",
)


@dataclass
class AdapterSmokeResult:
    name: str
    query: str
    ok: bool
    count: int
    error: str = ""
    titles: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


@dataclass
class LiveSearchSmokeReport:
    queries: list[str]
    adapter_results: list[AdapterSmokeResult] = field(default_factory=list)
    router_results: list[SearchResult] = field(default_factory=list)
    fetch_url: str = ""
    fetch_preview: str = ""
    fetch_ok: bool = False
    crashes: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def arxiv_hits(self) -> int:
        return sum(item.count for item in self.adapter_results if item.name == "arxiv" and item.ok)

    @property
    def openalex_hits(self) -> int:
        return sum(item.count for item in self.adapter_results if item.name == "openalex" and item.ok)

    @property
    def duckduckgo_hits(self) -> int:
        return sum(
            item.count for item in self.adapter_results if item.name == "duckduckgo" and item.ok
        )

    @property
    def router_hits(self) -> int:
        return len(self.router_results)

    @property
    def ok(self) -> bool:
        if self.crashes:
            return False
        if self.arxiv_hits <= 0 or self.openalex_hits <= 0 or self.router_hits <= 0:
            return False
        if not self.fetch_ok:
            return False
        return all(is_http_url(item.url) for item in self.router_results)

    def render(self) -> str:
        lines = ["Live search smoke report", f"queries: {self.queries}"]
        for item in self.adapter_results:
            status = "ok" if item.ok else "fail"
            lines.append(
                f"- {item.name} [{status}] query={item.query!r} count={item.count}"
                + (f" error={item.error}" if item.error else "")
            )
            for title, url in zip(item.titles[:3], item.urls[:3], strict=True):
                lines.append(f"    {title} | {url}")
        lines.append(f"duckduckgo_hits: {self.duckduckgo_hits}")
        lines.append(f"arxiv_hits: {self.arxiv_hits}")
        lines.append(f"openalex_hits: {self.openalex_hits}")
        lines.append(f"router_hits: {self.router_hits}")
        for item in self.router_results[:8]:
            lines.append(f"    [{item.source}] {item.title} | {item.url}")
        lines.append(f"fetch_ok: {self.fetch_ok} url={self.fetch_url}")
        if self.fetch_preview:
            lines.append(f"fetch_preview: {self.fetch_preview[:240]}")
        lines.append(f"crashes: {self.crashes}")
        for note in self.notes:
            lines.append(f"note: {note}")
        lines.append(f"ok: {self.ok}")
        return "\n".join(lines)


def run_live_search_smoke(
    *,
    queries: tuple[str, ...] | list[str] = SMOKE_QUERIES,
    limit: int = 5,
    fetch: bool = True,
) -> LiveSearchSmokeReport:
    """Hit live arXiv, OpenAlex, and DuckDuckGo with Filtered ANN keyword queries."""
    report = LiveSearchSmokeReport(queries=list(queries))
    arxiv = ArxivAdapter(min_interval_seconds=3.0, timeout_seconds=25.0)
    open_web = OpenWebAdapter(timeout_seconds=25.0)
    fetcher = UrlFetcher(timeout_seconds=25.0)
    router = SearchRouter(
        [arxiv, open_web],
        max_queries_per_cycle=max(3, len(queries)),
        max_results_per_query=limit,
        fetcher=fetcher,
    )
    try:
        router.begin_cycle()
        collected: list[SearchResult] = []
        for query in queries:
            report.adapter_results.append(_run_arxiv(arxiv, query, limit=limit, report=report))
            report.adapter_results.append(_run_openalex(open_web, query, limit=limit, report=report))
            report.adapter_results.append(
                _run_duckduckgo(open_web, query, limit=limit, report=report)
            )
            try:
                batch = router.search(query, limit=limit)
            except Exception as exc:  # noqa: BLE001 — smoke runner must record crashes
                report.crashes += 1
                report.notes.append(f"SearchRouter crashed on {query!r}: {exc}")
                batch = []
            collected.extend(batch)
        report.router_results = dedupe_results(collected)
        if fetch:
            target = _fetch_target(report)
            if target:
                report.fetch_url = target
                try:
                    page = fetcher.fetch(target)
                except Exception as exc:  # noqa: BLE001
                    report.crashes += 1
                    report.notes.append(f"Fetcher crashed on {target}: {exc}")
                    page = None
                if page is not None and page.text.strip():
                    report.fetch_ok = True
                    report.fetch_preview = page.text[:400]
                else:
                    report.notes.append(f"Fetch returned no text for {target}")
            else:
                report.notes.append("No fetch target URL was available")
        _note_relevance(report)
        if report.duckduckgo_hits == 0:
            report.notes.append(
                "DuckDuckGo returned no parseable hits (HTTP 202/403 challenges are treated as a miss)."
            )
    finally:
        router.close()
    return report


def _run_arxiv(
    adapter: ArxivAdapter, query: str, *, limit: int, report: LiveSearchSmokeReport
) -> AdapterSmokeResult:
    try:
        results = adapter.search(query, limit=limit)
    except Exception as exc:  # noqa: BLE001
        report.crashes += 1
        return AdapterSmokeResult(
            name="arxiv", query=query, ok=False, count=0, error=f"{type(exc).__name__}: {exc}"
        )
    return _adapter_result("arxiv", query, results)


def _run_openalex(
    adapter: OpenWebAdapter, query: str, *, limit: int, report: LiveSearchSmokeReport
) -> AdapterSmokeResult:
    try:
        results = adapter._openalex(query, limit=limit)
    except Exception as exc:  # noqa: BLE001
        report.crashes += 1
        return AdapterSmokeResult(
            name="openalex", query=query, ok=False, count=0, error=f"{type(exc).__name__}: {exc}"
        )
    item = _adapter_result("openalex", query, results)
    if not item.ok:
        item.error = "no OpenAlex rows (empty payload or HTTP 429 / shared-budget miss)"
    return item


def _run_duckduckgo(
    adapter: OpenWebAdapter, query: str, *, limit: int, report: LiveSearchSmokeReport
) -> AdapterSmokeResult:
    try:
        html_hits = adapter._duckduckgo_html(query, limit=limit)
        lite_hits = [] if html_hits else adapter._duckduckgo_lite(query, limit=limit)
        results = html_hits or lite_hits
    except Exception as exc:  # noqa: BLE001
        report.crashes += 1
        return AdapterSmokeResult(
            name="duckduckgo",
            query=query,
            ok=False,
            count=0,
            error=f"{type(exc).__name__}: {exc}",
        )
    # Empty DDG is allowed; a crash is not.
    item = _adapter_result("duckduckgo", query, results)
    item.ok = True
    return item


def _adapter_result(name: str, query: str, results: list[SearchResult]) -> AdapterSmokeResult:
    clean = [item for item in results if is_http_url(item.url)]
    return AdapterSmokeResult(
        name=name,
        query=query,
        ok=bool(clean),
        count=len(clean),
        titles=[item.title for item in clean],
        urls=[item.url for item in clean],
        sources=[item.source for item in clean],
    )


def _fetch_target(report: LiveSearchSmokeReport) -> str:
    for item in report.router_results:
        if "arxiv.org/abs/" in item.url:
            return item.url
    for item in report.adapter_results:
        for url in item.urls:
            if "arxiv.org/abs/" in url:
                return url
    if report.router_results:
        return report.router_results[0].url
    return ""


def _note_relevance(report: LiveSearchSmokeReport) -> None:
    blobs = [item.title + " " + item.snippet for item in report.router_results]
    if not blobs:
        report.notes.append("No router results to score for relevance")
        return
    relevant = 0
    for blob in blobs:
        lowered = blob.lower()
        if any(term in lowered for term in _RELEVANCE_TERMS):
            relevant += 1
    report.notes.append(f"relevant_router_results: {relevant}/{len(blobs)}")
    if relevant == 0:
        report.notes.append("Router results did not look relevant to Filtered ANN")


def openalex_payload_preview(body: Any) -> list[SearchResult]:
    """Test helper: parse an OpenAlex payload without a network call."""
    return parse_openalex(body, limit=5)
