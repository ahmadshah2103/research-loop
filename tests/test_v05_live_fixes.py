"""Regression tests for v0.5 live-run bugs: dossier, telemetry, budgets, state, API."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from research_loop.api.projects import ProjectCatalog
from research_loop.api.server import build_api_server
from research_loop.config.models import LoopConfig
from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.excerpt import excerpt_document
from research_loop.loop.prior_art import collect_same_cycle_evidence, generate_prior_art_queries
from research_loop.router.router import KeyPoolRouter
from research_loop.router.types import LLMRequest
from research_loop.search.fetch import FetchedPage
from research_loop.search.router import SearchRouter
from research_loop.search.types import SearchResult
from research_loop.state.snapshots import snapshot_dir
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore
from tests.conftest import FakeClock, gemini_quota_body, gemini_success, make_config, mock_client
from tests.fakes import FakeLLM, FakeSearchAdapter
from tests.test_api import ApiHarness

GEMINI_A = "gemini-key-aaaa1111"
GEMINI_B = "gemini-key-bbbb2222"


def _workspace(tmp_path: Path) -> StateStore:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nSparse coding inhibition.\n", encoding="utf-8")
    return store


def _loop(store: StateStore, llm: FakeLLM | None = None, **kwargs) -> CognitiveLoop:
    return CognitiveLoop(
        store,
        llm or FakeLLM(),
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
        **kwargs,
    )


def test_dossier_regenerates_at_end_of_cycle_before_snapshot(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    stale = store.workspace / "dossier.md"
    stale.write_text("# Research dossier\n\nCycle number: 0\n_(empty cycle-0 dossier)_\n", encoding="utf-8")
    loop = _loop(store)
    loop.run_cycles(2)
    text = stale.read_text(encoding="utf-8")
    assert "Cycle number: 2" in text
    assert "empty cycle-0 dossier" not in text
    snap = snapshot_dir(store.workspace, 2)
    snap_dossier = (snap / "dossier.md").read_text(encoding="utf-8")
    assert "Cycle number: 2" in snap_dossier
    assert "empty cycle-0 dossier" not in snap_dossier

    catalog = ProjectCatalog(tmp_path / "projects")
    created = catalog.create(name="Live dossier", topic="sparse coding", goal="refresh report")
    project_dir = catalog.project_dir(created["id"])
    (project_dir / "dossier.md").write_text("# stale cycle-0\n", encoding="utf-8")
    StateStore(project_dir)  # ensure living files exist
    detail = catalog.detail(created["id"])
    assert "stale cycle-0" not in detail["living"]["report"]
    assert "Research dossier" in detail["living"]["report"]


def test_router_retries_and_cooldowns_land_in_telemetry(tmp_path: Path, clock: FakeClock) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers.get("x-goog-api-key", "")
        calls.append(key)
        if key == GEMINI_A:
            return httpx.Response(429, json=gemini_quota_body(daily=False), headers={"Retry-After": "60"})
        return httpx.Response(200, json=gemini_success("from-b"))

    telemetry = TelemetryStore(tmp_path / "tel")
    config = make_config(gemini_keys=[GEMINI_A, GEMINI_B], gemini_rpm=None, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        telemetry=telemetry,
    )
    response = router.complete(LLMRequest(prompt="hi"))
    assert response.text == "from-b"
    saved = telemetry.load()
    assert saved.total_requests >= 1
    assert saved.failed_requests >= 1
    assert saved.error_rate > 0
    assert saved.last_error
    assert any("429" in item or "cooldown" in item.lower() for item in saved.blockers)


def test_fetched_pages_are_excerpted_and_token_budget_stops_cycle(tmp_path: Path) -> None:
    long_body = (
        "Abstract\nThis paper studies sparse coding.\n\n"
        "Introduction\n" + ("background sentence. " * 400) + "\n\n"
        "Results\n" + ("result row 12% gain. " * 400) + "\n\n"
        "Table 1 | metric | value |\n| recall | 0.91 |\n"
        + ("filler paragraph. " * 2000)
    )
    assert len(long_body) > 20_000
    excerpt = excerpt_document(long_body, max_chars=10_000)
    assert len(excerpt) <= 10_000
    assert "Abstract" in excerpt
    assert "Table 1" in excerpt or "recall" in excerpt

    class FetchAdapter(FakeSearchAdapter):
        def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
            return [
                SearchResult(
                    title="Long paper",
                    url="https://example.test/long-paper",
                    snippet="Removing lateral inhibition increased reconstruction error.",
                    source="fake",
                )
            ]

    class Fetcher:
        def fetch(self, url: str) -> FetchedPage:
            return FetchedPage(url=url, text=long_body, content_type="text/plain", status_code=200)

        def close(self) -> None:
            return None

    store = _workspace(tmp_path)
    llm = FakeLLM()
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FetchAdapter()], max_queries_per_cycle=3, fetcher=Fetcher()),  # type: ignore[arg-type]
        fetch_top_pages=1,
        loop_config=LoopConfig(max_fetched_page_chars=10_000, max_tokens_per_cycle=0),
    )
    loop.run_cycle()
    explore_prompts = [call["prompt"] for call in llm.calls if call["stage"] == "explore"]
    assert explore_prompts
    assert long_body not in explore_prompts[0]
    assert "filler paragraph." in explore_prompts[0]
    prompt_payload = json.loads(explore_prompts[0])
    page_text = prompt_payload["fetched_pages"][0]["text"]
    assert len(page_text) <= 10_000

    budget_store = _workspace(tmp_path / "budget")
    budget_llm = FakeLLM()
    budget_loop = CognitiveLoop(
        budget_store,
        budget_llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
        loop_config=LoopConfig(max_tokens_per_cycle=20, max_tokens_per_run=0),
        telemetry=TelemetryStore(budget_store.workspace),
    )
    results = budget_loop.run_cycles(1)
    assert results == []
    saved = TelemetryStore(budget_store.workspace).load()
    assert saved.status == "paused"
    assert any("token budget" in item for item in saved.blockers)


def test_all_analogies_and_falsified_hypotheses_are_persisted(tmp_path: Path) -> None:
    analogies = [
        {
            "source_domain": domain,
            "target_domain": "sparse coding",
            "mapping": f"{domain} shares a selection pressure with sparse codes.",
            "where_it_breaks": f"{domain} uses a different substrate.",
        }
        for domain in (
            "immune repertoire",
            "market auctions",
            "crystal lattice defects",
            "bird flocking",
            "judicial precedent",
            "compiler register allocation",
        )
    ]
    llm = FakeLLM(
        {
            "explore": [
                {
                    "queries": ["sparse coding inhibition reconstruction error"],
                    "prediction_errors": [],
                    "analogies": analogies,
                    "candidate_beliefs": [
                        "Lateral inhibition is necessary for sparse reconstruction under this protocol."
                    ],
                    "evidence": [{"note": "Ablation study", "url": "https://example.test/inhibition"}],
                }
            ],
            "compress": [
                {
                    "beliefs": [
                        {
                            "statement": "Lateral inhibition is necessary for sparse reconstruction under this protocol.",
                            "sources": ["https://example.test/inhibition"],
                            "action": "add",
                        }
                    ],
                    "tensions": [],
                    "analogies": [
                        {
                            "source_domain": "immune repertoire",
                            "target_domain": "sparse coding",
                            "mapping": "Both allocate scarce detectors to surprising inputs.",
                            "where_it_breaks": "Immune memory is clonal; sparse codes are distributed activations.",
                            "sources": ["https://example.test/inhibition"],
                        }
                    ],
                    "discoveries": [
                        {
                            "statement": "Surviving hypothesis: inhibition helps sparse reconstruction.",
                            "sources": ["https://example.test/inhibition"],
                        }
                    ],
                    "dead_ends": [],
                    "experiment_proposals": [],
                    "belief_shift": True,
                    "tension_resolved": False,
                }
            ],
        }
    )
    store = _workspace(tmp_path)
    _loop(store, llm).run_cycle()
    written = store.read_entries("analogies")
    domains = {str(entry.metadata.get("source_domain") or "") for entry in written}
    assert len(written) == 6
    assert domains == {item["source_domain"] for item in analogies}

    falsify_llm = FakeLLM(
        {
            "falsify": [
                {
                    "verdict": "falsified",
                    "reasoning": "A replication found no error increase.",
                    "counterevidence": ["Null ablation result"],
                    "confounders": ["learning rate"],
                    "sources": ["https://example.test/inhibition"],
                    "what_killed_it": "Independent ablation reported a null effect.",
                    "evidence_quote": "Removing lateral inhibition increased reconstruction error.",
                }
            ],
            "compress": [
                {
                    "beliefs": [],
                    "tensions": [],
                    "analogies": [],
                    "discoveries": [],
                    "dead_ends": [],
                    "experiment_proposals": [],
                    "belief_shift": False,
                    "tension_resolved": True,
                }
            ],
        }
    )
    falsify_store = _workspace(tmp_path / "falsify")
    _loop(falsify_store, falsify_llm).run_cycle()
    dead = falsify_store.read_entries("dead_ends")
    blob = " ".join(entry.content for entry in dead)
    assert "Falsified:" in blob
    assert "Sparse coding predicts that reconstruction error rises" in blob


def test_same_cycle_fetched_page_upgrades_search_snippet() -> None:
    url = "https://example.test/inhibition"
    evidence = collect_same_cycle_evidence(
        search_results=[
            {
                "query": "inhibition ablation",
                "results": [
                    {
                        "title": "Inhibition ablation",
                        "url": url,
                        "snippet": "Short search snippet.",
                        "source": "fake",
                    }
                ],
            }
        ],
        fetched_pages=[
            {
                "url": url,
                "text": "Full fetched page: Removing lateral inhibition increased reconstruction error by 18%.",
                "source": "fetched",
            }
        ],
    )
    assert len(evidence) == 1
    assert "Full fetched page" in evidence[0]["text"]
    assert "18%" in evidence[0]["text"]


def test_cycle_snapshot_keeps_stage_summaries_and_frontier_cycle_numbers(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    loop = _loop(store)
    loop.run_cycle()
    checkpoint = store.load_checkpoint()
    assert checkpoint.frontier_history
    assert checkpoint.frontier_history[0]["cycle"] == 1
    snap = snapshot_dir(store.workspace, 1)
    for stage in ("target", "explore", "falsify", "prior_art", "compress"):
        path = snap / "stages" / f"{stage}.json"
        assert path.is_file(), stage
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload


def test_project_summary_unifies_current_cycle(tmp_path: Path) -> None:
    catalog = ProjectCatalog(tmp_path / "projects")
    created = catalog.create(name="Cycle align", topic="sparse coding", goal="align cycle counters")
    workspace = catalog.project_dir(created["id"])
    store = StateStore(workspace)
    telemetry = TelemetryStore(workspace)
    telemetry.mark_running(cycle=1, stage="explore")
    store.update_checkpoint(cycle_number=0, current_stage="explore")
    summary = catalog.summary(created["id"])
    detail = catalog.detail(created["id"])
    assert summary["current_cycle"] == 1
    assert detail["current_cycle"] == detail["telemetry"]["current_cycle"] == 1


def test_prior_art_queries_do_not_mash_unrelated_synonym_phrases() -> None:
    queries = generate_prior_art_queries(
        "Combine Wald-SPRT with filtered HNSW for adaptive early termination",
        limit=2,
    )
    assert queries
    joined = " ".join(queries).lower()
    assert "sequential probability ratio test" in joined or "wald" in joined
    for query in queries:
        assert 3 <= len(query.split()) <= 8
        # A single query should not concatenate three long synonym expansions.
        assert query.lower().count("probability") <= 1


def test_mutating_api_rejects_rebinding_host_and_foreign_origin(tmp_path: Path) -> None:
    harness = ApiHarness(tmp_path)
    try:
        status, payload, _ = harness.request(
            "POST",
            "/api/v1/projects",
            {"name": "Safe", "topic": "sparse coding", "goal": "ok"},
            headers={"Origin": "http://localhost:1420"},
        )
        assert status == 201
        assert payload["id"]

        status, payload, _ = harness.request(
            "POST",
            "/api/v1/projects",
            {"name": "Csrf", "topic": "sparse coding", "goal": "nope"},
            headers={"Origin": "https://evil.example"},
        )
        assert status == 403
        assert "loopback" in payload["error"] or "Origin" in payload["error"]

        status, payload, _ = harness.request(
            "POST",
            "/api/v1/projects",
            {"name": "Rebind", "topic": "sparse coding", "goal": "nope"},
            headers={"Host": "evil.example"},
        )
        assert status == 403

        status, health, _ = harness.request(
            "GET",
            "/api/v1/health",
            headers={"Host": "evil.example"},
        )
        assert status == 200
        assert health["status"] == "ok"

        status, _, headers = harness.request(
            "POST",
            "/api/v1/projects",
            {"name": "Tauri", "topic": "sparse coding", "goal": "ok"},
            headers={"Origin": "tauri://localhost"},
        )
        assert status == 201
        assert headers.get("Access-Control-Allow-Origin") == "tauri://localhost"
    finally:
        harness.close()


def test_serve_startup_print_is_flushed() -> None:
    source = Path("src/research_loop/cli.py").read_text(encoding="utf-8")
    assert "Serving research-loop API" in source
    assert "flush=True" in source


def test_api_server_builder_still_loopback(tmp_path: Path) -> None:
    server = build_api_server(host="127.0.0.1", port=0, projects_dir=str(tmp_path / "projects"))
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()
