"""v0.3 live-run fixes: supersede, quote grounding, search, compress, critic."""

from __future__ import annotations

from pathlib import Path

import httpx

from research_loop.config.models import SearchConfig
from research_loop.dossier import generate_dossier
from research_loop.loop.compress import compress_cycle, living_snapshot
from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.grounding import (
    collect_source_texts,
    contains_quantitative_claim,
    quote_in_cited_sources,
)
from research_loop.loop.prompts import EXPLORE_SYSTEM, FALSIFY_SYSTEM
from research_loop.loop.schemas import (
    CompressBelief,
    CompressDiscovery,
    CompressOutput,
    ExploreOutput,
    FalsifyOutput,
    TargetOutput,
)
from research_loop.search.fetch import UrlFetcher, arxiv_html_url
from research_loop.search.open_web import OpenWebAdapter
from research_loop.search.router import SearchRouter, reserve_engineering_slots
from research_loop.search.types import SearchResult
from research_loop.state.store import StateStore
from tests.conftest import mock_client
from tests.fakes import FakeLLM, FakeSearchAdapter

KURO = "https://arxiv.org/abs/2611.32908"
XIMALAYA = "https://arxiv.org/abs/2605.01260"
WEB_DOC = "https://qdrant.tech/articles/filtered"
GITHUB = "https://github.com/qdrant/qdrant"
GROUNDED = "https://example.test/inhibition"


def _workspace(tmp_path: Path) -> StateStore:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nFiltered ANN selectivity.\n", encoding="utf-8")
    return store


def _target(statement: str = "Hybrid filtered ANN stays under 5 ms p99.") -> TargetOutput:
    return TargetOutput(
        statement=statement,
        falsifiable_prediction="p99 latency stays under 5 ms at 1% selectivity",
        rationale="Need a grounded number.",
    )


class _StubAdapter:
    def __init__(self, name: str, results: list[SearchResult]) -> None:
        self.name = name
        self._results = results
        self.calls = 0

    def search(self, query: str, *, limit: int = 8) -> list[SearchResult]:
        self.calls += 1
        return list(self._results)[:limit]


class _RecordingFetcher:
    def __init__(self) -> None:
        self.fetched: list[str] = []

    def fetch(self, url: str):
        self.fetched.append(url)
        from research_loop.search.fetch import FetchedPage

        return FetchedPage(url=url, text=f"Fetched body for {url}", content_type="text/plain", status_code=200)

    def close(self) -> None:
        return None


def test_narrowed_belief_does_not_supersede_itself(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    store.add_entry(
        "beliefs",
        "Hybrid filtered ANN stays under 5 ms p99. This older claim is too broad.",
        entry_id="bel_old",
        metadata={"status": "active", "sources": [KURO]},
    )
    target = _target("Hybrid filtered ANN stays under 5 ms p99.")
    explore = ExploreOutput(candidate_beliefs=["Hybrid filtered ANN is selective."])
    falsify = FalsifyOutput(
        verdict="narrowed",
        reasoning="Only true above 5% selectivity.",
        sources=[KURO],
        narrowed_statement="Hybrid filtered ANN stays under 5 ms p99. Only above 5% selectivity.",
        evidence_quote="under 5 ms p99",
        repaired_mechanism="Route low-selectivity queries to a pre-filter scan.",
    )
    plan = CompressOutput(
        beliefs=[
            CompressBelief(
                statement=(
                    "Narrowed belief: Hybrid filtered ANN stays under 5 ms p99. "
                    "Only above 5% selectivity."
                ),
                sources=[KURO],
                action="sharpen",
                evidence_quote="under 5 ms p99",
            )
        ]
    )
    compress_cycle(
        store,
        target=target,
        explore=explore,
        falsify=falsify,
        dry_cycles=0,
        allowed_urls={KURO},
        compressed=plan,
        source_texts={KURO: "KuroANN reports under 5 ms p99 on the filtered workload."},
    )
    beliefs = {entry.id: entry for entry in store.read_entries("beliefs")}
    assert beliefs["bel_old"].metadata.get("status") == "superseded"
    fresh = [entry for entry in store.read_entries("beliefs") if entry.id != "bel_old"]
    assert fresh
    assert all(entry.metadata.get("status") == "active" for entry in fresh)
    assert any("Only above 5% selectivity" in entry.content for entry in fresh)


def test_verbatim_quote_grounding_blocks_misattributed_numeric_claims(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    quote = "under 5 ms"
    source_texts = collect_source_texts(
        search_results=[
            {
                "query": "ximalaya latency",
                "results": [
                    {
                        "url": XIMALAYA,
                        "title": "Ximalaya ANN",
                        "snippet": "Ximalaya reports under 5 ms average latency.",
                    }
                ],
            },
            {
                "query": "kuroann latency",
                "results": [
                    {
                        "url": KURO,
                        "title": "KuroANN",
                        "snippet": "KuroANN reports 12 ms p99 on the same hardware.",
                    }
                ],
            },
        ]
    )
    assert contains_quantitative_claim("KuroANN stays under 5 ms p99")
    assert quote_in_cited_sources(quote, [XIMALAYA], source_texts)
    assert not quote_in_cited_sources(quote, [KURO], source_texts)

    target = _target("KuroANN stays under 5 ms p99.")
    explore = ExploreOutput()
    falsify = FalsifyOutput(
        verdict="survives",
        reasoning="Numeric claim copied across papers.",
        sources=[KURO],
        evidence_quote=quote,
    )
    matching = CompressOutput(
        beliefs=[
            CompressBelief(
                statement="Ximalaya stays under 5 ms average latency.",
                sources=[XIMALAYA],
                evidence_quote="under 5 ms average latency",
            )
        ],
        discoveries=[
            CompressDiscovery(
                statement="Ximalaya serving latency is under 5 ms.",
                sources=[XIMALAYA],
                evidence_quote="under 5 ms average latency",
            )
        ],
    )
    compress_cycle(
        store,
        target=target,
        explore=explore,
        falsify=falsify,
        dry_cycles=0,
        allowed_urls={KURO, XIMALAYA},
        compressed=matching,
        source_texts=source_texts,
    )
    assert any("Ximalaya stays under 5 ms" in entry.content for entry in store.read_entries("beliefs"))
    assert store.read_entries("discoveries")

    store_bad = _workspace(tmp_path / "bad")
    mismatched = CompressOutput(
        beliefs=[
            CompressBelief(
                statement="KuroANN stays under 5 ms p99.",
                sources=[KURO],
                evidence_quote="under 5 ms",
            )
        ],
        discoveries=[
            CompressDiscovery(
                statement="KuroANN p99 is under 5 ms.",
                sources=[KURO],
                evidence_quote="under 5 ms",
            )
        ],
    )
    compress_cycle(
        store_bad,
        target=target,
        explore=explore,
        falsify=falsify,
        dry_cycles=0,
        allowed_urls={KURO, XIMALAYA},
        compressed=mismatched,
        source_texts=source_texts,
    )
    assert store_bad.read_entries("beliefs") == []
    assert store_bad.read_entries("discoveries") == []
    tensions = store_bad.read_entries("tensions")
    assert tensions
    assert all(entry.metadata.get("status") == "unverified" for entry in tensions)
    assert any("evidence_quote" in entry.content for entry in tensions)


def test_uncited_claims_do_not_inherit_falsify_sources(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    target = _target("A qualitative surviving claim.")
    explore = ExploreOutput(candidate_beliefs=["A qualitative surviving claim."])
    falsify = FalsifyOutput(
        verdict="survives",
        reasoning="Falsify cited a URL the belief itself never named.",
        sources=[GROUNDED],
    )
    plan = CompressOutput(
        beliefs=[CompressBelief(statement="A qualitative surviving claim.", sources=[])],
        discoveries=[CompressDiscovery(statement="Uncited discovery.", sources=[])],
    )
    compress_cycle(
        store,
        target=target,
        explore=explore,
        falsify=falsify,
        dry_cycles=0,
        allowed_urls={GROUNDED},
        compressed=plan,
        source_texts={GROUNDED: "Ablation notes."},
    )
    assert store.read_entries("beliefs") == []
    assert store.read_entries("discoveries") == []
    tensions = store.read_entries("tensions")
    assert any(entry.metadata.get("status") == "unverified" for entry in tensions)
    assert all(GROUNDED not in (entry.metadata.get("sources") or []) for entry in tensions)


def test_merged_search_defaults_to_eight_and_reserves_engineering_slots() -> None:
    assert SearchConfig().max_results_per_query == 8
    academic = [
        SearchResult(
            title=f"Paper {index}",
            url=f"https://arxiv.org/abs/2403.0487{index}",
            snippet="academic",
            source="arxiv",
        )
        for index in range(8)
    ]
    web = [
        SearchResult(title="Qdrant docs", url=WEB_DOC, snippet="engineering", source="context_dev"),
        SearchResult(title="Qdrant repo", url=GITHUB, snippet="code", source="context_dev"),
        SearchResult(
            title="Vendor blog",
            url="https://www.pinecone.io/learn/filtered",
            snippet="blog",
            source="open_web",
        ),
    ]
    router = SearchRouter(
        [_StubAdapter("arxiv", academic), _StubAdapter("context_dev", web)],
        max_queries_per_cycle=1,
        mode="merge",
    )
    assert router.max_results_per_query == 8
    router.begin_cycle()
    results = router.search("filtered ANN selectivity")
    assert len(results) == 8
    non_academic = [
        item
        for item in results
        if "arxiv.org" not in item.url and "doi.org" not in item.url and "openalex.org" not in item.url
    ]
    assert len(non_academic) >= 2
    reserved = reserve_engineering_slots(academic[:8], [academic, web], 8)
    reserved_web = [item for item in reserved if item.url in {WEB_DOC, GITHUB, web[2].url}]
    assert len(reserved_web) >= 2


def test_cross_cycle_fetch_skips_already_fetched_urls(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    first = "https://example.test/paper-a"
    second = "https://example.test/paper-b"
    third = "https://example.test/paper-c"
    adapter = FakeSearchAdapter(
        [
            SearchResult(title="A", url=first, snippet="alpha", source="fake"),
            SearchResult(title="B", url=second, snippet="beta", source="fake"),
            SearchResult(title="C", url=third, snippet="gamma", source="fake"),
        ]
    )
    fetcher = _RecordingFetcher()
    search = SearchRouter([adapter], max_queries_per_cycle=3, fetcher=fetcher)  # type: ignore[arg-type]
    loop = CognitiveLoop(store, FakeLLM(), search, fetch_top_pages=2)
    loop.run_cycle()
    assert fetcher.fetched[:2] == [first, second]
    recorded = store.load_checkpoint().metadata.get("fetched_urls") or []
    assert first in recorded and second in recorded
    fetcher.fetched.clear()
    loop.run_cycle()
    assert first not in fetcher.fetched
    assert second not in fetcher.fetched
    assert third in fetcher.fetched


def test_arxiv_fetch_prefers_html_then_falls_back_to_abs() -> None:
    assert arxiv_html_url("https://arxiv.org/abs/2605.01260") == "https://arxiv.org/html/2605.01260"
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "/html/" in str(request.url):
            return httpx.Response(404, text="missing")
        html = "<html><body><p>Abstract fallback text.</p></body></html>"
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    fetcher = UrlFetcher(client=mock_client(handler))
    page = fetcher.fetch("https://arxiv.org/abs/2605.01260")
    assert page is not None
    assert "Abstract fallback text." in page.text
    assert any("/html/2605.01260" in url for url in calls)
    assert any("/abs/2605.01260" in url for url in calls)

    calls.clear()

    def html_ok(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        html = "<html><body><p>Full HTML paper text.</p></body></html>"
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    fetcher_ok = UrlFetcher(client=mock_client(html_ok))
    page_ok = fetcher_ok.fetch("https://arxiv.org/abs/2611.32908v1")
    assert page_ok is not None
    assert "Full HTML paper text." in page_ok.text
    assert calls == ["https://arxiv.org/html/2611.32908"]


DDG_CHALLENGE_HTML = """
<html><body>
  <div class="anomaly-modal__title">Unfortunately, bots use DuckDuckGo too.</div>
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


def test_ddg_cooldown_after_repeated_http_202() -> None:
    ddg_calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "duckduckgo.com" in url:
            ddg_calls["n"] += 1
            return httpx.Response(202, text=DDG_CHALLENGE_HTML, headers={"content-type": "text/html"})
        if "api.openalex.org" in url:
            return httpx.Response(200, json=OPENALEX_FILTERED_ANN)
        return httpx.Response(503, text="nope")

    adapter = OpenWebAdapter(client=mock_client(handler), mailto="")
    first = adapter.search("ACORN filtered vector search", limit=3)
    assert first[0].source == "openalex"
    after_first = ddg_calls["n"]
    assert after_first >= 2
    second = adapter.search("Filtered-DiskANN predicate search", limit=3)
    assert second[0].source == "openalex"
    assert ddg_calls["n"] == after_first


def test_compressor_receives_full_living_state_not_1200_char_clip(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    marker = "UNIQUE_BELIEF_MARKER_V03"
    store.add_entry(
        "beliefs",
        f"{marker} Active filtered-ANN belief retained for compression.",
        entry_id="bel_long",
        metadata={"status": "active", "sources": [GROUNDED]},
    )
    store.add_entry(
        "analogies",
        "immune repertoire → sparse coding: scarce detectors\nwhere_it_breaks: clonal vs distributed",
        entry_id="ana_keep",
        metadata={"status": "active", "sources": [GROUNDED], "where_it_breaks": "clonal vs distributed"},
    )
    store.add_entry(
        "tensions",
        "Selectivity cliffs remain unexplained.",
        entry_id="ten_keep",
        metadata={"status": "open", "sources": [GROUNDED]},
    )
    store.add_entry(
        "dead_ends",
        "Falsified: universal post-filter.\nWhat killed it: recall collapse.",
        entry_id="ded_keep",
        metadata={"status": "resolved", "sources": [GROUNDED]},
    )
    snapshot = living_snapshot(store)
    assert marker in snapshot["beliefs"]
    llm = FakeLLM()
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    compress_calls = [call for call in llm.calls if call["stage"] == "compress"]
    assert compress_calls
    prompt = compress_calls[0]["prompt"]
    assert marker in prompt
    assert "bel_long" in prompt
    assert "ana_keep" in prompt
    assert "ten_keep" in prompt
    assert "ded_keep" in prompt
    assert "living_state" in prompt


def test_tensions_update_in_place_instead_of_duplicating(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    store.add_entry(
        "tensions",
        "Selectivity cliffs remain unexplained for hybrid filtered ANN.",
        entry_id="ten_keep",
        metadata={"status": "open", "sources": [GROUNDED]},
    )
    target = _target("Selectivity cliffs remain unexplained.")
    explore = ExploreOutput()
    falsify = FalsifyOutput(verdict="survives", reasoning="Still open.", sources=[GROUNDED])
    from research_loop.loop.schemas import CompressTension

    plan = CompressOutput(
        tensions=[
            CompressTension(
                statement="Selectivity cliffs remain unexplained for hybrid filtered ANN after new vendor notes.",
                sources=[GROUNDED],
                status="open",
                contradicting_evidence="Vendor docs claim iterative scan hides the cliff.",
                tension_id="ten_keep",
            )
        ]
    )
    compress_cycle(
        store,
        target=target,
        explore=explore,
        falsify=falsify,
        dry_cycles=0,
        allowed_urls={GROUNDED},
        compressed=plan,
    )
    tensions = store.read_entries("tensions")
    assert len(tensions) == 1
    assert tensions[0].id == "ten_keep"
    assert "Vendor docs claim iterative scan" in tensions[0].content
    assert store.read_archive("tensions") == []


def test_dossier_avoids_repeated_dead_end_text_and_raw_lists(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    store.add_entry(
        "dead_ends",
        "Falsified: universal inhibition.\nWhat killed it: null ablation.\nSources: https://example.test/null",
        entry_id="ded_dup",
        metadata={
            "status": "resolved",
            "what_killed_it": "null ablation",
            "sources": ["https://example.test/null"],
        },
    )
    store.add_entry(
        "beliefs",
        "Sources listed as ['https://example.test/inhibition'] should render cleanly.",
        entry_id="bel_list",
        metadata={"status": "active", "sources": ["https://example.test/inhibition"]},
    )
    checkpoint = store.load_checkpoint()
    checkpoint.metadata["experiment_proposals"] = [
        {
            "setup": "Sweep selectivity on a 1M HNSW index.",
            "metric": "Recall@10",
            "threshold": "Recall@10 >= 0.90",
            "falsification_condition": "Recall drops below 0.80",
            "sources": [GROUNDED],
        },
        {
            "setup": "Measure p99 latency under ACL filters.",
            "metric": "p99 latency",
            "threshold": "under 5 ms",
            "falsification_condition": "p99 exceeds 8 ms",
            "sources": [KURO],
        },
    ]
    store.save_checkpoint(checkpoint)
    text = generate_dossier(store).read_text(encoding="utf-8")
    dead_section = text.split("## Falsified dead ends", 1)[1].split("## ", 1)[0]
    assert dead_section.count("what killed it: null ablation") == 1
    assert "What killed it: null ablation" not in dead_section
    assert dead_section.count("- sources:") == 1
    assert "['https://example.test/inhibition']" not in text
    assert "Sweep selectivity on a 1M HNSW index." in text
    assert "Measure p99 latency under ACL filters." in text


def test_experiment_proposals_accumulate_across_cycles(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    first = {
        "setup": "Sweep predicate selectivity from 0.1% to 20%.",
        "metric": "Recall@10",
        "threshold": "Recall@10 >= 0.90",
        "falsification_condition": "Recall@10 drops below 0.80 at 1% selectivity",
        "sources": [GROUNDED],
    }
    second = {
        "setup": "Hold recall fixed and measure filtered p99 latency.",
        "metric": "p99 latency",
        "threshold": "under 5 ms",
        "falsification_condition": "p99 exceeds 8 ms",
        "sources": [GROUNDED],
    }
    llm = FakeLLM(
        {
            "compress": [
                {
                    "beliefs": [
                        {
                            "statement": "Lateral inhibition is necessary for sparse reconstruction under this protocol.",
                            "sources": [GROUNDED],
                            "action": "add",
                        }
                    ],
                    "tensions": [],
                    "analogies": [],
                    "discoveries": [],
                    "dead_ends": [],
                    "experiment_proposals": [first],
                    "belief_shift": True,
                    "tension_resolved": False,
                },
                {
                    "beliefs": [
                        {
                            "statement": "A later qualitative belief about sparse reconstruction.",
                            "sources": [GROUNDED],
                            "action": "add",
                        }
                    ],
                    "tensions": [],
                    "analogies": [],
                    "discoveries": [],
                    "dead_ends": [],
                    "experiment_proposals": [second],
                    "belief_shift": True,
                    "tension_resolved": False,
                },
            ]
        }
    )
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    loop.run_cycle()
    stored = store.load_checkpoint().metadata.get("experiment_proposals") or []
    setups = [item.get("setup") for item in stored]
    assert first["setup"] in setups
    assert second["setup"] in setups
    dossier = generate_dossier(store).read_text(encoding="utf-8")
    assert first["setup"] in dossier
    assert second["setup"] in dossier


def test_repaired_mechanism_is_parsed_and_surfaced(tmp_path: Path) -> None:
    parsed = FalsifyOutput.from_dict(
        {
            "verdict": "falsified",
            "reasoning": "p99 exceeded the claimed budget.",
            "what_killed_it": "Measured p99 was 12 ms, not 5 ms.",
            "sources": [KURO],
            "repaired_mechanism": "Add a selectivity-aware pre-filter before graph search.",
            "evidence_quote": "12 ms p99",
        }
    )
    assert parsed.repaired_mechanism == "Add a selectivity-aware pre-filter before graph search."
    assert "repaired_mechanism" in FALSIFY_SYSTEM
    assert "cross-domain structural mechanisms" in EXPLORE_SYSTEM
    assert "Wald-SPRT" in EXPLORE_SYSTEM

    store = _workspace(tmp_path)
    llm = FakeLLM(
        {
            "falsify": [
                {
                    "verdict": "falsified",
                    "reasoning": "Independent ablation reported a null effect.",
                    "counterevidence": ["Null ablation result"],
                    "confounders": [],
                    "sources": [GROUNDED],
                    "what_killed_it": "Independent ablation reported a null effect.",
                    "repaired_mechanism": "Gate inhibition by reconstruction residual instead of a global switch.",
                }
            ]
        }
    )
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    tensions = store.read_entries("tensions")
    assert any(
        "Gate inhibition by reconstruction residual" in entry.content
        or entry.metadata.get("repaired_mechanism")
        == "Gate inhibition by reconstruction residual instead of a global switch."
        for entry in tensions
    )
    dossier = generate_dossier(store).read_text(encoding="utf-8")
    assert "Gate inhibition by reconstruction residual" in dossier
    dead = store.read_entries("dead_ends")
    assert dead
    assert dead[0].metadata.get("repaired_mechanism") == (
        "Gate inhibition by reconstruction residual instead of a global switch."
    )
