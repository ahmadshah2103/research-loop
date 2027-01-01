"""v0.4 prior-art gate, frontier rotation, and mid-cycle resume."""

from __future__ import annotations

from pathlib import Path

from research_loop.config.models import LoopConfig
from research_loop.dossier import generate_dossier
from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.prior_art import generate_prior_art_queries
from research_loop.search.router import SearchRouter
from research_loop.search.types import SearchResult
from research_loop.state.store import StateStore
from tests.fakes import FakeLLM, FakeSearchAdapter

GROUNDED = "https://example.test/inhibition"
PRIOR_ART = "https://example.test/wald-sprt-ann"
HALLUCINATED = "https://evil.test/invented-prior-art"


def _workspace(tmp_path: Path, brief: str = "# Brief\n\nSparse coding and filtered ANN.\n") -> StateStore:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text(brief, encoding="utf-8")
    return store


def _adapter() -> FakeSearchAdapter:
    return FakeSearchAdapter(
        [
            SearchResult(
                title="Inhibition ablation",
                url=GROUNDED,
                snippet="Removing lateral inhibition increased reconstruction error.",
                source="fake",
            ),
            SearchResult(
                title="Wald SPRT for approximate nearest neighbor search",
                url=PRIOR_ART,
                snippet="Sequential probability ratio tests already gate filtered HNSW.",
                source="fake",
            ),
        ]
    )


def _loop(
    store: StateStore,
    llm: FakeLLM,
    *,
    adapter: FakeSearchAdapter | None = None,
    loop_config: LoopConfig | None = None,
    after_stage=None,
) -> CognitiveLoop:
    search = SearchRouter([adapter or _adapter()], max_queries_per_cycle=3)
    return CognitiveLoop(
        store,
        llm,
        search,
        loop_config=loop_config,
        fetch_top_pages=0,
        after_stage=after_stage,
    )


def test_prior_art_queries_are_synonym_rich_and_short() -> None:
    queries = generate_prior_art_queries(
        "Combine Wald-SPRT with filtered HNSW for adaptive early termination",
        limit=2,
    )
    assert 1 <= len(queries) <= 2
    joined = " ".join(queries).lower()
    assert "sequential probability ratio test" in joined or "wald" in joined
    assert "hnsw" in joined or "nearest neighbor" in joined
    for query in queries:
        assert 3 <= len(query.split()) <= 8


def test_already_exists_blocks_novelty_and_experiment_proposals(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "prior_art": [
                {
                    "classification": "already_exists",
                    "mechanism": "Wald-SPRT early termination on filtered HNSW",
                    "closest_prior_work": "Wald SPRT for approximate nearest neighbor search",
                    "closest_prior_urls": [PRIOR_ART],
                    "delta": "",
                    "checked_queries": [
                        "sequential probability ratio test nearest neighbor",
                        "adaptive early termination filtered HNSW",
                    ],
                    "rationale": "The retrieved paper already combines SPRT with filtered ANN.",
                }
            ]
        }
    )
    store = _workspace(tmp_path)
    loop = _loop(store, llm)
    result = loop.run_cycle()
    assert result.experiment_proposals == []
    stored = store.load_checkpoint().metadata.get("experiment_proposals") or []
    assert stored == []
    discoveries = store.read_entries("discoveries")
    assert discoveries == []
    dead = store.read_entries("dead_ends")
    beliefs = store.read_entries("beliefs")
    recorded = " ".join(entry.content for entry in dead + beliefs)
    assert "already exists" in recorded.lower() or "known prior art" in recorded.lower()
    assert PRIOR_ART in recorded or any(
        PRIOR_ART in (entry.metadata.get("sources") or []) for entry in dead + beliefs
    )
    dossier = generate_dossier(store).read_text(encoding="utf-8")
    assert "## Prior-Art Audit" in dossier
    assert "already_exists" in dossier
    assert "Wald SPRT for approximate nearest neighbor search" in dossier
    prior_calls = [call for call in llm.calls if call["stage"] == "prior_art"]
    assert prior_calls
    assert prior_calls[0]["temperature"] == 0.1


def test_incremental_and_open_gap_allow_proposals_and_surface_in_dossier(
    tmp_path: Path,
) -> None:
    llm = FakeLLM(
        {
            "prior_art": [
                {
                    "classification": "incremental_variant",
                    "mechanism": "Selectivity-aware Wald-SPRT on filtered HNSW",
                    "closest_prior_work": "Wald SPRT for approximate nearest neighbor search",
                    "closest_prior_urls": [PRIOR_ART],
                    "delta": "Adds a selectivity-conditioned stopping threshold absent from the prior SPRT gate.",
                    "checked_queries": [
                        "sequential probability ratio test nearest neighbor",
                        "adaptive early termination filtered HNSW",
                    ],
                    "rationale": "Closest work uses SPRT but not a selectivity-conditioned threshold.",
                },
                {
                    "classification": "genuinely_open_gap",
                    "mechanism": "Permission-lattice SPRT over hierarchical ACL grants",
                    "closest_prior_work": "",
                    "closest_prior_urls": [],
                    "delta": "",
                    "checked_queries": [
                        "permission lattice nearest neighbor",
                        "hierarchical ACL filtered search",
                    ],
                    "rationale": (
                        "Checked permission lattice nearest neighbor and hierarchical ACL "
                        "filtered search; no retrieved work solves this exact gap."
                    ),
                },
            ]
        }
    )
    store = _workspace(tmp_path)
    loop = _loop(store, llm)
    first = loop.run_cycle()
    assert first.experiment_proposals
    assert first.experiment_proposals[0].get("prior_art_classification") == "incremental_variant"
    discoveries = store.read_entries("discoveries")
    assert discoveries
    assert any("incremental_variant" in entry.content for entry in discoveries)
    assert any("selectivity-conditioned stopping threshold" in entry.content for entry in discoveries)
    second = loop.run_cycle()
    assert second.experiment_proposals
    assert second.experiment_proposals[0].get("prior_art_classification") == "genuinely_open_gap"
    dossier = generate_dossier(store).read_text(encoding="utf-8")
    assert "## Prior-Art Audit" in dossier
    assert "incremental_variant" in dossier
    assert "genuinely_open_gap" in dossier
    assert "Wald SPRT for approximate nearest neighbor search" in dossier
    assert "permission lattice nearest neighbor" in dossier
    proposals = store.load_checkpoint().metadata.get("experiment_proposals") or []
    assert proposals


def test_prior_art_url_grounding_strips_hallucinated_citations(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "prior_art": [
                {
                    "classification": "already_exists",
                    "mechanism": "Wald-SPRT early termination on filtered HNSW",
                    "closest_prior_work": (
                        f"Invented system described at {HALLUCINATED} and {PRIOR_ART}"
                    ),
                    "closest_prior_urls": [HALLUCINATED, PRIOR_ART],
                    "delta": "",
                    "checked_queries": ["sequential probability ratio test nearest neighbor"],
                    "rationale": f"See {HALLUCINATED} for the original system.",
                }
            ]
        }
    )
    store = _workspace(tmp_path)
    loop = _loop(store, llm)
    loop.run_cycle()
    checkpoint = store.load_checkpoint()
    verdict = checkpoint.metadata.get("last_prior_art") or {}
    urls = verdict.get("closest_prior_urls") or []
    assert HALLUCINATED not in urls
    assert PRIOR_ART in urls or any(PRIOR_ART in str(item) for item in urls)
    dropped = checkpoint.metadata.get("dropped_urls") or []
    assert HALLUCINATED in dropped
    dossier = generate_dossier(store).read_text(encoding="utf-8")
    assert HALLUCINATED not in dossier
    living = " ".join(
        entry.content
        for name in ("beliefs", "dead_ends", "discoveries", "tensions")
        for entry in store.read_entries(name)
    )
    assert HALLUCINATED not in living


def test_crash_after_falsify_resumes_at_prior_art(tmp_path: Path) -> None:
    llm = FakeLLM()
    store = _workspace(tmp_path)

    def crash_after_falsify(stage: str, _checkpoint) -> None:
        if stage == "prior_art":
            raise RuntimeError("simulated crash after falsify")

    loop = _loop(store, llm, after_stage=crash_after_falsify)
    try:
        loop.run_cycle()
        raise AssertionError("expected simulated crash")
    except RuntimeError as exc:
        assert "simulated crash after falsify" in str(exc)

    crashed = StateStore(store.workspace).load_checkpoint()
    assert crashed.current_stage == "prior_art"
    assert crashed.cycle_number == 0
    assert "target" in crashed.metadata["scratch"]
    assert "explore" in crashed.metadata["scratch"]
    assert "falsify" in crashed.metadata["scratch"]
    stages_before = [call["stage"] for call in llm.calls]
    assert stages_before == ["target", "explore", "falsify"]

    resumed_llm = FakeLLM()
    resumed = _loop(StateStore(store.workspace), resumed_llm)
    resumed.run_cycle()
    resumed_stages = [call["stage"] for call in resumed_llm.calls]
    assert resumed_stages == ["prior_art", "compress"]
    done = StateStore(store.workspace).load_checkpoint()
    assert done.current_stage == "idle"
    assert done.cycle_number == 1
    assert done.metadata.get("scratch") == {}
    assert done.metadata.get("last_prior_art")


def test_crash_after_prior_art_resumes_at_compress(tmp_path: Path) -> None:
    llm = FakeLLM()
    store = _workspace(tmp_path)

    def crash_after_prior_art(stage: str, _checkpoint) -> None:
        if stage == "compress":
            raise RuntimeError("simulated crash after prior_art")

    loop = _loop(store, llm, after_stage=crash_after_prior_art)
    try:
        loop.run_cycle()
        raise AssertionError("expected simulated crash")
    except RuntimeError as exc:
        assert "simulated crash after prior_art" in str(exc)

    crashed = StateStore(store.workspace).load_checkpoint()
    assert crashed.current_stage == "compress"
    assert "prior_art" in crashed.metadata["scratch"]
    stages_before = [call["stage"] for call in llm.calls]
    assert stages_before == ["target", "explore", "falsify", "prior_art"]

    resumed_llm = FakeLLM()
    resumed = _loop(StateStore(store.workspace), resumed_llm)
    resumed.run_cycle()
    assert [call["stage"] for call in resumed_llm.calls] == ["compress"]
    done = StateStore(store.workspace).load_checkpoint()
    assert done.current_stage == "idle"
    assert done.cycle_number == 1


def test_frontier_rotation_triggers_after_two_cycles_on_same_thread(tmp_path: Path) -> None:
    llm = FakeLLM()
    store = _workspace(
        tmp_path,
        brief=(
            "# Brief\n\n"
            "Sub-question A: sparse coding inhibition.\n"
            "Sub-question B: reconstruction under occlusion.\n"
        ),
    )
    loop = _loop(store, llm)
    loop.run_cycle()
    first = store.load_checkpoint()
    assert first.consecutive_same_frontier == 1
    assert first.dry_cycles == 0
    loop.run_cycle()
    second = store.load_checkpoint()
    assert second.consecutive_same_frontier == 2
    assert second.dry_cycles == 0
    assert len(second.frontier_history) == 2
    loop.run_cycle()
    target_calls = [call for call in llm.calls if call["stage"] == "target"]
    assert len(target_calls) == 3
    third_prompt = target_calls[-1]["prompt"]
    assert '"force_frontier_rotation": true' in third_prompt
    assert '"force_pivot": false' in third_prompt
    assert "recent_frontier_threads" in third_prompt
    assert "Frontier rotation" in third_prompt
    assert "under-explored" in third_prompt or "different sub-question" in third_prompt


def test_prior_art_can_be_disabled(tmp_path: Path) -> None:
    llm = FakeLLM()
    store = _workspace(tmp_path)
    loop = _loop(store, llm, loop_config=LoopConfig(prior_art_enabled=False))
    result = loop.run_cycle()
    stages = [call["stage"] for call in llm.calls]
    assert "prior_art" not in stages
    assert stages == ["target", "explore", "falsify", "compress"]
    assert result.experiment_proposals
    assert store.load_checkpoint().current_stage == "idle"


def test_loop_config_defaults_enable_prior_art_and_frontier_rotation() -> None:
    config = LoopConfig()
    assert config.prior_art_enabled is True
    assert config.prior_art_queries == 2
    assert config.max_consecutive_same_frontier == 2
    assert config.temperature_for("prior_art") == 0.1
