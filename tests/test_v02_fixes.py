"""v0.2 benchmark fixes: backoff, merged search, compressor, citation gate, dry cycles."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from research_loop.dossier import generate_dossier
from research_loop.loop.compress import compress_cycle
from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.prompts import FALSIFY_SYSTEM
from research_loop.loop.schemas import ExploreOutput, FalsifyOutput, TargetOutput
from research_loop.router import KeyPoolRouter, LLMRequest
from research_loop.search.errors import QueryBudgetExceeded, SearchRateLimitError
from research_loop.search.router import SearchRouter
from research_loop.search.types import SearchResult
from research_loop.state.store import StateStore
from tests.conftest import FakeClock, gemini_success, make_config, mock_client
from tests.fakes import FakeLLM, FakeSearchAdapter

GROUNDED = "https://example.test/inhibition"
GEMINI_A = "gemini-key-aaaa1111"
GEMINI_B = "gemini-key-bbbb2222"
OPENAI_A = "openai-key-cccc3333"


def _workspace(tmp_path: Path) -> StateStore:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nFiltered ANN selectivity.\n", encoding="utf-8")
    return store


def _loop(tmp_path: Path, llm: FakeLLM | None = None) -> tuple[CognitiveLoop, StateStore, FakeLLM]:
    store = _workspace(tmp_path)
    fake_llm = llm or FakeLLM()
    search = SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3)
    loop = CognitiveLoop(store, fake_llm, search, fetch_top_pages=0)
    return loop, store, fake_llm


def _gemini_handler(behaviors: dict[str, list]) -> tuple:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers.get("x-goog-api-key", "")
        calls.append(key)
        queue = behaviors[key]
        item = queue.pop(0)
        status, payload, headers = item
        return httpx.Response(status, json=payload, headers=headers or {})

    return handler, calls


class _StubAdapter:
    def __init__(self, name: str, results: list[SearchResult] | Exception) -> None:
        self.name = name
        self._results = results
        self.calls = 0

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        self.calls += 1
        if isinstance(self._results, Exception):
            raise self._results
        return list(self._results)[:limit]


def test_default_gemini_model_is_35_flash_lite() -> None:
    from research_loop.config.loader import load_config
    from research_loop.router.adapters.gemini import DEFAULT_MODEL, GeminiAdapter

    assert DEFAULT_MODEL == "gemini-3.5-flash-lite"
    adapter = GeminiAdapter()
    assert adapter.model == "gemini-3.5-flash-lite"
    config = load_config(environ={"GEMINI_API_KEYS": "g1-aaaa1111"})
    assert config.providers[0].model == "gemini-3.5-flash-lite"


def test_http_503_exponential_backoff_jitter_then_failover(clock: FakeClock) -> None:
    unavailable = (503, {"error": {"message": "unavailable"}}, None)
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [unavailable, unavailable, unavailable],
            GEMINI_B: [(200, gemini_success("from-b"), None)],
        }
    )
    config = make_config(gemini_keys=[GEMINI_A, GEMINI_B], gemini_rpm=None, gemini_rpd=None)
    jitter_calls: list[float] = []

    def jitter(delay: float) -> float:
        jitter_calls.append(delay)
        return delay + 0.25

    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        jitter_fn=jitter,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "from-b"
    assert calls == [GEMINI_A, GEMINI_A, GEMINI_A, GEMINI_B]
    assert jitter_calls[:2] == [5.0, 10.0]
    assert clock.sleeps[:2] == [5.25, 10.25]
    snap = {row["key_id"]: row for row in router.snapshot()}
    cooled = [row for row in snap.values() if row["cooldown_until"] > clock.time()]
    assert cooled
    assert any(row["consecutive_transient"] >= 3 for row in snap.values())


def test_successful_response_resets_consecutive_transient_failures(clock: FakeClock) -> None:
    unavailable = (503, {"error": {"message": "unavailable"}}, None)
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [
                unavailable,
                (200, gemini_success("recovered"), None),
                unavailable,
                (200, gemini_success("again"), None),
            ]
        }
    )
    config = make_config(gemini_keys=[GEMINI_A], gemini_rpm=None, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        jitter_fn=lambda delay: delay,
    )
    first = router.complete(LLMRequest(prompt="one"))
    assert first.text == "recovered"
    assert router._keys[0].consecutive_transient == 0
    second = router.complete(LLMRequest(prompt="two"))
    assert second.text == "again"
    assert calls == [GEMINI_A, GEMINI_A, GEMINI_A, GEMINI_A]
    assert clock.sleeps == [5.0, 5.0]


def test_merge_mode_queries_academic_and_web_adapters_and_interleaves() -> None:
    arxiv = _StubAdapter(
        "arxiv",
        [
            SearchResult(
                title="Paper A",
                url="https://arxiv.org/abs/1706.03762v1",
                snippet="academic",
                source="arxiv",
            ),
            SearchResult(
                title="Paper B",
                url="https://arxiv.org/abs/2403.04871",
                snippet="academic-2",
                source="arxiv",
            ),
        ],
    )
    web = _StubAdapter(
        "open_web",
        [
            SearchResult(
                title="Vendor doc",
                url="https://qdrant.tech/articles/filtered",
                snippet="web",
                source="open_web",
            ),
            SearchResult(
                title="Duplicate paper",
                url="http://arxiv.org/pdf/1706.03762.pdf",
                snippet="dup",
                source="open_web",
            ),
        ],
    )
    router = SearchRouter(
        [arxiv, web],
        max_queries_per_cycle=2,
        max_results_per_query=3,
        mode="merge",
    )
    router.begin_cycle()
    results = router.search("filtered ANN selectivity")
    assert arxiv.calls == 1
    assert web.calls == 1
    urls = [item.canonical_url for item in results]
    assert urls[0] == "https://arxiv.org/abs/1706.03762"
    assert "https://qdrant.tech/articles/filtered" in urls
    assert urls.count("https://arxiv.org/abs/1706.03762") == 1
    assert results[1].source == "open_web"
    assert router.queries_used == 1
    router.search("second query")
    with pytest.raises(QueryBudgetExceeded):
        router.search("third")
    assert router.remaining == 0


def test_merge_mode_survives_one_adapter_rate_limit() -> None:
    failing = _StubAdapter("context_dev", SearchRateLimitError("nope", retry_after=30))
    hit = SearchResult(
        title="Academic",
        url="https://arxiv.org/abs/2403.04871",
        snippet="ok",
        source="arxiv",
    )
    backup = _StubAdapter("arxiv", [hit])
    router = SearchRouter([failing, backup], max_queries_per_cycle=1, mode="merge")
    router.begin_cycle()
    results = router.search("ACORN filtered")
    assert results[0].source == "arxiv"
    assert failing.calls == 1
    assert backup.calls == 1
    assert router.history[0]["errors"]


def test_fallback_mode_stops_at_first_adapter_hit() -> None:
    first = _StubAdapter(
        "arxiv",
        [
            SearchResult(
                title="Only arxiv",
                url="https://arxiv.org/abs/1706.03762",
                snippet="a",
                source="arxiv",
            )
        ],
    )
    second = _StubAdapter(
        "open_web",
        [
            SearchResult(
                title="Web",
                url="https://example.test/web",
                snippet="b",
                source="open_web",
            )
        ],
    )
    router = SearchRouter([first, second], mode="fallback")
    router.begin_cycle()
    results = router.search("query")
    assert [item.source for item in results] == ["arxiv"]
    assert first.calls == 1
    assert second.calls == 0


def test_llm_compressor_merges_beliefs_dedupes_analogies_and_writes_proposals(
    tmp_path: Path,
) -> None:
    store = _workspace(tmp_path)
    store.add_entry(
        "analogies",
        "fluid dynamics → filtered ANN: flow through a pipe\nwhere_it_breaks: discrete graphs",
        entry_id="ana_fluid",
        metadata={
            "status": "active",
            "source_domain": "fluid dynamics",
            "where_it_breaks": "discrete graphs",
            "sources": [GROUNDED],
        },
    )
    llm = FakeLLM(
        {
            "compress": [
                {
                    "beliefs": [
                        {
                            "statement": "Sharpened: recall stays above 0.9 only when selectivity exceeds 5%.",
                            "sources": [GROUNDED],
                            "action": "sharpen",
                            "evidence_quote": "recall stays above 0.9 only when selectivity exceeds 5%",
                        }
                    ],
                    "tensions": [
                        {
                            "statement": "Selectivity cliffs remain unexplained.",
                            "sources": [GROUNDED],
                            "status": "open",
                            "contradicting_evidence": "Vendor docs claim iterative scan hides the cliff.",
                        }
                    ],
                    "analogies": [
                        {
                            "source_domain": "water flow",
                            "target_domain": "filtered ANN",
                            "mapping": "Near-duplicate fluid analogy",
                            "where_it_breaks": "no viscosity",
                            "sources": [GROUNDED],
                        },
                        {
                            "source_domain": "immune repertoire",
                            "target_domain": "sparse coding",
                            "mapping": "Scarce detectors",
                            "where_it_breaks": "clonal vs distributed",
                            "sources": [GROUNDED],
                        },
                    ],
                    "discoveries": [
                        {
                            "statement": "Surviving: hybrid filtering helps above 5% selectivity.",
                            "sources": [GROUNDED],
                            "evidence_quote": "hybrid filtering helps above 5% selectivity.",
                        }
                    ],
                    "dead_ends": [],
                    "experiment_proposals": [
                        {
                            "setup": "Sweep predicate selectivity from 0.1% to 20% on a 1M HNSW index.",
                            "metric": "Recall@10",
                            "threshold": "Recall@10 >= 0.90",
                            "falsification_condition": "Recall@10 drops below 0.80 at 1% selectivity",
                            "sources": [GROUNDED],
                        }
                    ],
                    "belief_shift": True,
                    "tension_resolved": False,
                }
            ]
        }
    )
    adapter = FakeSearchAdapter(
        [
            SearchResult(
                title="Filtered ANN recall",
                url=GROUNDED,
                snippet=(
                    "recall stays above 0.9 only when selectivity exceeds 5%. "
                    "hybrid filtering helps above 5% selectivity."
                ),
                source="fake",
            )
        ]
    )
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([adapter], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    beliefs = store.read_entries("beliefs")
    assert any("Sharpened: recall stays above 0.9" in entry.content for entry in beliefs)
    analogies = store.read_entries("analogies")
    domains = [str(entry.metadata.get("source_domain") or "") for entry in analogies]
    assert "water flow" not in domains
    assert "immune repertoire" in domains
    tensions = store.read_entries("tensions")
    assert any("Vendor docs claim iterative scan" in entry.content for entry in tensions)
    proposals = store.load_checkpoint().metadata.get("experiment_proposals") or []
    assert proposals
    assert proposals[0]["metric"] == "Recall@10"
    assert "0.80" in proposals[0]["falsification_condition"]
    compress_calls = [call for call in llm.calls if call["stage"] == "compress"]
    assert compress_calls
    assert compress_calls[0]["temperature"] == 0.1


def test_compressor_falls_back_when_llm_json_is_invalid(tmp_path: Path) -> None:
    llm = FakeLLM({"compress": ["not-json", "still-bad", "{"]})
    loop, store, _ = _loop(tmp_path, llm)
    result = loop.run_cycle()
    assert result.belief_shift is True
    assert store.read_entries("beliefs")
    assert store.read_entries("discoveries")


def test_dossier_renders_where_it_breaks_once_and_inline_citations(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    store.add_entry(
        "beliefs",
        "Inhibition reduces reconstruction error.",
        entry_id="bel_cite",
        metadata={"status": "active", "sources": [GROUNDED]},
    )
    store.add_entry(
        "discoveries",
        "Surviving hypothesis: inhibition helps overcomplete codes.",
        entry_id="dis_cite",
        metadata={"status": "active", "sources": [GROUNDED]},
    )
    store.add_entry(
        "analogies",
        "immune → sparse: scarce detectors\nwhere_it_breaks: clonal vs distributed",
        entry_id="ana_cite",
        metadata={
            "status": "active",
            "where_it_breaks": "clonal vs distributed",
            "sources": [GROUNDED],
        },
    )
    store.add_entry(
        "dead_ends",
        "Falsified: universal inhibition.\nWhat killed it: null ablation.",
        entry_id="ded_cite",
        metadata={
            "status": "resolved",
            "what_killed_it": "null ablation",
            "sources": [GROUNDED],
        },
    )
    text = generate_dossier(store).read_text(encoding="utf-8")
    analogy_section = text.split("## Surviving structural analogies", 1)[1].split("## ", 1)[0]
    assert analogy_section.count("where_it_breaks") == 1
    assert "where_it_breaks: clonal vs distributed" in analogy_section
    belief_section = text.split("### Living beliefs", 1)[1].split("### ", 1)[0]
    assert f"[{GROUNDED}]({GROUNDED})" in belief_section
    discovery_section = text.split("## Open tensions", 1)[0]
    assert f"[{GROUNDED}]({GROUNDED})" in text
    assert "Grounded primary citations" in text
    assert GROUNDED in text
    _ = discovery_section


def test_hard_citation_gate_blocks_zero_url_surviving_claims(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "explore": [
                {
                    "queries": ["sparse coding lateral inhibition"],
                    "prediction_errors": [],
                    "analogies": [],
                    "candidate_beliefs": ["A surviving claim with no grounded URL."],
                    "evidence": [],
                }
            ],
            "falsify": [
                {
                    "verdict": "survives",
                    "reasoning": "Qualitative restatement of the brief.",
                    "counterevidence": [],
                    "confounders": [],
                    "sources": [],
                    "what_killed_it": None,
                }
            ],
            "compress": [
                {
                    "beliefs": [
                        {
                            "statement": "A surviving claim with no grounded URL.",
                            "sources": [],
                            "action": "add",
                        }
                    ],
                    "tensions": [],
                    "analogies": [],
                    "discoveries": [
                        {
                            "statement": "Surviving hypothesis with no sources.",
                            "sources": [],
                        }
                    ],
                    "dead_ends": [],
                    "experiment_proposals": [
                        {
                            "setup": "Measure recall.",
                            "metric": "Recall@10",
                            "threshold": "0.9",
                            "falsification_condition": "Recall below 0.8",
                            "sources": [],
                        }
                    ],
                    "belief_shift": True,
                    "tension_resolved": False,
                }
            ],
        }
    )
    loop, store, _ = _loop(tmp_path, llm)
    result = loop.run_cycle()
    assert store.read_entries("beliefs") == []
    assert store.read_entries("discoveries") == []
    tensions = store.read_entries("tensions")
    assert tensions
    assert any(entry.metadata.get("status") == "unverified" for entry in tensions)
    assert any("lacked grounded citations" in entry.content.lower() or "unverified" in entry.content.lower() for entry in tensions)
    assert result.belief_shift is False


def test_null_tension_id_does_not_attach_to_first_open_tension(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    store.add_entry(
        "tensions",
        "Original open tension that must stay untouched.",
        entry_id="ten_keep",
        metadata={"status": "open"},
    )
    llm = FakeLLM(
        {
            "target": [
                {
                    "statement": "A new hypothesis unrelated to the open tension.",
                    "falsifiable_prediction": "Metric X changes by 12%.",
                    "rationale": "Independent target.",
                    "target_kind": "hypothesis",
                    "tension_id": None,
                    "search_queries": [
                        "sparse coding lateral inhibition",
                        "reconstruction error inhibition ablation",
                    ],
                    "falsification_query": "inhibition ablation null reconstruction error",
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
    kept = next(entry for entry in store.read_entries("tensions") if entry.id == "ten_keep")
    assert kept.content.strip() == "Original open tension that must stay untouched."
    assert kept.metadata.get("status") == "open"
    assert store.load_checkpoint().active_tension_id is None


def test_narrowed_without_belief_shift_does_not_reset_dry_cycles(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "explore": [
                {
                    "queries": ["q"],
                    "prediction_errors": [],
                    "analogies": [],
                    "candidate_beliefs": [],
                    "evidence": [],
                }
            ],
            "falsify": [
                {
                    "verdict": "narrowed",
                    "reasoning": "Qualitative restatement with no new grounded citation.",
                    "counterevidence": [],
                    "confounders": [],
                    "sources": [],
                    "narrowed_statement": "The brief still sounds plausible.",
                    "what_killed_it": None,
                }
            ],
            "compress": [
                {
                    "beliefs": [
                        {
                            "statement": "Narrowed belief: The brief still sounds plausible.",
                            "sources": [],
                            "action": "sharpen",
                        }
                    ],
                    "tensions": [],
                    "analogies": [],
                    "discoveries": [],
                    "dead_ends": [],
                    "experiment_proposals": [
                        {
                            "setup": "Repeat the qualitative claim.",
                            "metric": "n/a",
                            "threshold": "n/a",
                            "falsification_condition": "n/a",
                            "sources": [],
                        }
                    ],
                    "belief_shift": True,
                    "tension_resolved": False,
                }
            ],
        }
    )
    loop, store, _ = _loop(tmp_path, llm)
    result = loop.run_cycle()
    assert result.belief_shift is False
    assert store.load_checkpoint().dry_cycles == 1
    assert store.read_entries("beliefs") == []


def test_stage3_prompt_requires_quantitative_grounding_and_survives_url() -> None:
    lowered = FALSIFY_SYSTEM.lower()
    assert "specific numbers" in lowered or "quantitative" in lowered
    assert "survives" in lowered
    assert "grounded source" in lowered or "grounded" in lowered
    assert "qualitative" in lowered

    store_target = TargetOutput(
        statement="Hybrid filtering wins",
        falsifiable_prediction="Recall stays >= 0.9 at 1% selectivity",
        rationale="Need a number",
    )
    explore = ExploreOutput(candidate_beliefs=["Hybrid filtering wins at 1% selectivity."])
    falsify = FalsifyOutput(
        verdict="survives",
        reasoning="Looks fine.",
        sources=[],
    )
    # Direct compress path: 0 grounded URLs cannot promote a surviving belief.
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as raw:
        store = StateStore(Path(raw) / "ws")
        result = compress_cycle(
            store,
            target=store_target,
            explore=explore,
            falsify=falsify,
            dry_cycles=0,
            allowed_urls=set(),
        )
        assert store.read_entries("beliefs") == []
        assert store.read_entries("discoveries") == []
        assert any(entry.metadata.get("status") == "unverified" for entry in store.read_entries("tensions"))
        assert result.belief_shift is False
        assert result.dry_cycles == 1
