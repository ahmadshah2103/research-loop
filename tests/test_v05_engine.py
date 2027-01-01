"""v0.5 prior-art same-cycle evidence, two-phase cognition, and telemetry."""

from __future__ import annotations

from pathlib import Path

from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.prior_art import (
    PriorArtVerdict,
    apply_same_cycle_coverage,
    collect_same_cycle_evidence,
    covering_same_cycle_evidence,
)
from research_loop.loop.prompts import (
    COMPRESS_SYSTEM,
    EXPLORE_SYSTEM,
    FALSIFY_SYSTEM,
    PRIOR_ART_SYSTEM,
    TARGET_SYSTEM,
    cognitive_phase_for,
)
from research_loop.search.router import SearchRouter
from research_loop.search.types import SearchResult
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore
from tests.fakes import FakeLLM, FakeSearchAdapter

COVERING = "https://example.test/sprt-already"
UNRELATED = "https://example.test/unrelated-prior-art"
MECHANISM = "Wald SPRT sequential probability ratio test early termination nearest neighbor"


class QueryAwareAdapter:
    name = "query-aware"

    def __init__(self) -> None:
        self.queries: list[str] = []

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        self.queries.append(query)
        lowered = query.lower()
        if "prior" in lowered or "literature" in lowered or "sequential probability" in lowered:
            return [
                SearchResult(
                    title="Unrelated survey of vector databases",
                    url=UNRELATED,
                    snippet="A catalog of storage engines without sequential tests.",
                    source="query-aware",
                )
            ][:limit]
        return [
            SearchResult(
                title="Wald SPRT sequential probability ratio test for nearest neighbor search",
                url=COVERING,
                snippet=(
                    "Sequential probability ratio tests already implement early termination "
                    "for nearest neighbor search."
                ),
                source="query-aware",
            )
        ][:limit]


def _workspace(tmp_path: Path) -> StateStore:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nFiltered ANN early stopping.\n", encoding="utf-8")
    return store


def test_two_phase_prompts_keep_ideation_optimistic_and_later_stages_skeptical() -> None:
    assert cognitive_phase_for("target") == "optimistic"
    assert cognitive_phase_for("explore") == "optimistic"
    assert cognitive_phase_for("falsify") == "skeptical"
    assert cognitive_phase_for("prior_art") == "skeptical"
    assert cognitive_phase_for("compress") == "skeptical"
    assert "100% optimistic, divergent, and associative" in TARGET_SYSTEM
    assert "Do not prematurely narrow" in TARGET_SYSTEM
    assert "100% optimistic, divergent, and associative" in EXPLORE_SYSTEM
    assert "not a judge" in EXPLORE_SYSTEM
    assert "Do not falsify" in EXPLORE_SYSTEM
    assert "full skeptical rigor" in FALSIFY_SYSTEM
    assert "Phase B" in FALSIFY_SYSTEM
    assert "same_cycle_evidence" in PRIOR_ART_SYSTEM
    assert "skeptical" in COMPRESS_SYSTEM.lower()


def test_stage_payloads_mark_cognitive_phase(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    llm = FakeLLM()
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    by_stage = {call["stage"]: call for call in llm.calls}
    assert '"cognitive_phase": "optimistic"' in by_stage["target"]["prompt"]
    assert '"cognitive_phase": "optimistic"' in by_stage["explore"]["prompt"]
    assert '"cognitive_phase": "skeptical"' in by_stage["falsify"]["prompt"]
    assert '"cognitive_phase": "skeptical"' in by_stage["prior_art"]["prompt"]
    compress_prompt = by_stage["compress"]["prompt"]
    assert '"cognitive_phase":"skeptical"' in compress_prompt or '"cognitive_phase": "skeptical"' in compress_prompt
    explore_system = by_stage["explore"]["system"].lower()
    assert "optimistic" in explore_system
    assert "falsify" in explore_system  # instruction not to falsify during ideation


def test_prior_art_prompt_includes_same_cycle_evidence(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    llm = FakeLLM(
        {
            "target": [
                {
                    "statement": MECHANISM,
                    "falsifiable_prediction": "SPRT stops neighbor search earlier without recall loss.",
                    "rationale": "Explore sequential tests.",
                    "target_kind": "hypothesis",
                    "tension_id": None,
                    "is_pivot": False,
                    "pivot_reason": None,
                    "search_queries": [
                        "wald sprt nearest neighbor",
                        "early termination neighbor search",
                    ],
                    "falsification_query": "sprt early termination recall loss",
                    "frontier_tag": "sprt early stop",
                }
            ]
        }
    )
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([QueryAwareAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    prior_calls = [call for call in llm.calls if call["stage"] == "prior_art"]
    assert prior_calls
    prompt = prior_calls[0]["prompt"]
    assert "same_cycle_evidence" in prompt
    assert COVERING in prompt
    assert UNRELATED in prompt


def test_same_cycle_coverage_blocks_false_novelty(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    llm = FakeLLM(
        {
            "target": [
                {
                    "statement": MECHANISM,
                    "falsifiable_prediction": "SPRT stops neighbor search earlier without recall loss.",
                    "rationale": "Explore sequential tests.",
                    "target_kind": "hypothesis",
                    "tension_id": None,
                    "is_pivot": False,
                    "pivot_reason": None,
                    "search_queries": [
                        "wald sprt nearest neighbor",
                        "early termination neighbor search",
                    ],
                    "falsification_query": "sprt early termination recall loss",
                    "frontier_tag": "sprt early stop",
                }
            ],
            "prior_art": [
                {
                    "classification": "genuinely_open_gap",
                    "mechanism": MECHANISM,
                    "closest_prior_work": "",
                    "closest_prior_urls": [],
                    "delta": "",
                    "checked_queries": ["sequential probability ratio test literature"],
                    "rationale": "Dedicated literature queries missed the earlier hit.",
                }
            ],
        }
    )
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([QueryAwareAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    result = loop.run_cycle()
    verdict = store.load_checkpoint().metadata.get("last_prior_art") or {}
    assert verdict.get("classification") == "already_exists"
    assert COVERING in (verdict.get("closest_prior_urls") or [])
    assert result.experiment_proposals == []


def test_covering_helper_requires_substantial_token_overlap() -> None:
    evidence = collect_same_cycle_evidence(
        search_results=[
            {
                "query": "wald sprt",
                "results": [
                    {
                        "title": "Wald SPRT sequential probability ratio test nearest neighbor",
                        "url": COVERING,
                        "snippet": "early termination nearest neighbor",
                        "source": "fake",
                    }
                ],
            }
        ]
    )
    covering = covering_same_cycle_evidence(MECHANISM, evidence)
    assert covering
    verdict = PriorArtVerdict(
        classification="genuinely_open_gap",
        mechanism=MECHANISM,
        rationale="missed",
    )
    updated = apply_same_cycle_coverage(
        verdict, mechanism=MECHANISM, same_cycle_evidence=evidence
    )
    assert updated.classification == "already_exists"


def test_telemetry_persists_tokens_searches_and_survives_reload(tmp_path: Path) -> None:
    store = _workspace(tmp_path)
    llm = FakeLLM()
    telemetry = TelemetryStore(store.workspace)
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
        telemetry=telemetry,
    )
    loop.run_cycles(1)
    saved = TelemetryStore(store.workspace).load()
    assert saved.status == "completed"
    assert saved.current_cycle == 1
    assert saved.prompt_tokens >= 11
    assert saved.completion_tokens >= 7
    assert saved.tokens_burned == saved.prompt_tokens + saved.completion_tokens
    assert saved.total_requests >= 5
    assert saved.searches
    row = saved.searches[0]
    assert {"cycle", "query", "provider", "url", "title", "timestamp"} <= set(row)
    reloaded = TelemetryStore(store.workspace).load()
    assert reloaded.searches == saved.searches
    assert reloaded.prompt_tokens == saved.prompt_tokens
