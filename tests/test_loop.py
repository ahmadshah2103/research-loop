"""Four-stage cognitive loop, schema enforcement, dry-vein pivot, crash resume."""

from __future__ import annotations

from pathlib import Path

import pytest

from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.jsonutil import extract_json_object, strip_code_fences
from research_loop.loop.schemas import AnalogySchemaError, parse_analogies
from research_loop.search.router import SearchRouter
from research_loop.state.store import StateStore
from tests.fakes import FakeLLM, FakeSearchAdapter


def _loop(tmp_path: Path, llm: FakeLLM | None = None) -> tuple[CognitiveLoop, StateStore, FakeLLM]:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text(
        "# Brief\n\nInvestigate sparse coding and prediction error.\n",
        encoding="utf-8",
    )
    fake_llm = llm or FakeLLM()
    search = SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3)
    loop = CognitiveLoop(store, fake_llm, search, fetch_top_pages=0)
    return loop, store, fake_llm


def test_json_parser_strips_markdown_fences() -> None:
    raw = """```json
{"statement": "x", "falsifiable_prediction": "y"}
```"""
    assert "```" not in strip_code_fences(raw)
    data = extract_json_object(raw)
    assert data["statement"] == "x"


def test_where_it_breaks_is_mandatory() -> None:
    with pytest.raises(AnalogySchemaError, match="where_it_breaks"):
        parse_analogies(
            [
                {
                    "source_domain": "a",
                    "target_domain": "b",
                    "mapping": "m",
                    "where_it_breaks": "",
                }
            ]
        )
    parsed = parse_analogies(
        [
            {
                "source_domain": "a",
                "target_domain": "b",
                "mapping": "m",
                "where_it_breaks": "fails under feedback",
            }
        ]
    )
    assert parsed[0].where_it_breaks == "fails under feedback"


def test_explore_reprompts_when_where_it_breaks_missing(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "explore": [
                {
                    "queries": ["q"],
                    "prediction_errors": [],
                    "analogies": [
                        {
                            "source_domain": "a",
                            "target_domain": "b",
                            "mapping": "m",
                        }
                    ],
                    "candidate_beliefs": ["belief"],
                    "evidence": [],
                },
                {
                    "queries": ["q"],
                    "prediction_errors": [],
                    "analogies": [
                        {
                            "source_domain": "a",
                            "target_domain": "b",
                            "mapping": "m",
                            "where_it_breaks": "breaks at scale",
                        }
                    ],
                    "candidate_beliefs": ["belief"],
                    "evidence": [],
                },
            ]
        }
    )
    loop, store, fake = _loop(tmp_path, llm)
    loop.run_cycle()
    explore_calls = [c for c in fake.calls if c["stage"] in {"explore", "repair"}]
    assert len(explore_calls) >= 2
    analogies = store.read_entries("analogies")
    assert analogies
    assert "breaks at scale" in analogies[0].content
    assert analogies[0].metadata["where_it_breaks"] == "breaks at scale"


def test_full_multi_cycle_run(tmp_path: Path) -> None:
    loop, store, llm = _loop(tmp_path)
    results = loop.run_cycles(2)
    checkpoint = store.load_checkpoint()
    assert checkpoint.cycle_number == 2
    assert checkpoint.current_stage == "idle"
    assert checkpoint.metadata.get("scratch") == {}
    assert results[0].belief_shift is True
    assert store.read_entries("beliefs")
    assert store.read_entries("analogies")
    stages = [call["stage"] for call in llm.calls]
    assert stages.count("target") == 2
    assert stages.count("explore") == 2
    assert stages.count("falsify") == 2
    assert stages.count("prior_art") == 2
    assert stages.count("compress") == 2


def test_falsified_verdict_writes_what_killed_it(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "falsify": [
                {
                    "verdict": "falsified",
                    "reasoning": "A replication found no error increase.",
                    "counterevidence": ["Null ablation result"],
                    "confounders": ["learning rate"],
                    "sources": ["https://example.test/inhibition"],
                    "what_killed_it": "Independent ablation reported a null effect.",
                }
            ]
        }
    )
    loop, store, _ = _loop(tmp_path, llm)
    result = loop.run_cycle()
    dead = store.read_entries("dead_ends")
    assert dead
    assert "What killed it:" in dead[0].content
    assert "Independent ablation reported a null effect." in dead[0].content
    assert "https://example.test/inhibition" in dead[0].content
    assert dead[0].metadata["what_killed_it"] == "Independent ablation reported a null effect."
    assert result.tension_resolved is True
    assert store.load_checkpoint().dry_cycles == 0


def test_narrowed_and_survives_handling(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "falsify": [
                {
                    "verdict": "narrowed",
                    "reasoning": "Only true for overcomplete dictionaries.",
                    "counterevidence": [],
                    "confounders": [],
                    "sources": ["https://example.test/inhibition"],
                    "narrowed_statement": "Inhibition is necessary only for overcomplete sparse codes.",
                    "what_killed_it": None,
                },
                {
                    "verdict": "survives",
                    "reasoning": "Still standing.",
                    "counterevidence": [],
                    "confounders": [],
                    "sources": ["https://example.test/inhibition"],
                    "narrowed_statement": None,
                    "what_killed_it": None,
                },
            ]
        }
    )
    loop, store, _ = _loop(tmp_path, llm)
    first = loop.run_cycle()
    assert first.belief_shift is True
    beliefs = store.read_entries("beliefs")
    assert any("Narrowed belief" in entry.content for entry in beliefs)
    second = loop.run_cycle()
    assert second.belief_shift is True
    assert store.load_checkpoint().cycle_number == 2


def test_dry_vein_increments_and_forces_pivot_at_threshold(tmp_path: Path) -> None:
    dry_explore = {
        "queries": ["q"],
        "prediction_errors": [],
        "analogies": [],
        "candidate_beliefs": [],
        "evidence": [],
    }
    dry_falsify = {
        "verdict": "survives",
        "reasoning": "No new belief and no tension resolved.",
        "counterevidence": ["lingering doubt"],
        "confounders": [],
        "sources": ["https://example.test/inhibition"],
        "narrowed_statement": None,
        "what_killed_it": None,
    }
    llm = FakeLLM(
        {
            "explore": [dry_explore, dry_explore, dry_explore, dry_explore],
            "falsify": [dry_falsify, dry_falsify, dry_falsify, dry_falsify],
        }
    )
    loop, store, fake = _loop(tmp_path, llm)
    for expected in (1, 2, 3):
        result = loop.run_cycle()
        assert result.belief_shift is False
        assert result.tension_resolved is False
        assert store.load_checkpoint().dry_cycles == expected
    loop.run_cycle()
    target_calls = [call for call in fake.calls if call["stage"] == "target"]
    assert '"force_pivot": true' in target_calls[-1]["prompt"]
    checkpoint = store.load_checkpoint()
    assert checkpoint.metadata.get("last_pivot") is True

    # A genuine belief shift resets dry_cycles.
    llm.scripts["explore"] = [
        {
            "queries": ["q"],
            "prediction_errors": [],
            "analogies": [],
            "candidate_beliefs": ["A shifted belief after the pivot."],
            "evidence": [],
        }
    ]
    llm.scripts["falsify"] = [
        {
            "verdict": "survives",
            "reasoning": "Belief updated.",
            "counterevidence": [],
            "confounders": [],
            "sources": ["https://example.test/inhibition"],
            "what_killed_it": None,
        }
    ]
    shifted = loop.run_cycle()
    assert shifted.belief_shift is True
    assert store.load_checkpoint().dry_cycles == 0


def test_crash_after_explore_resumes_at_falsify(tmp_path: Path) -> None:
    llm = FakeLLM()
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nCrash resume.\n", encoding="utf-8")
    search = SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3)

    def crash_after_explore(stage: str, _checkpoint) -> None:
        if stage == "falsify":
            raise RuntimeError("simulated crash after explore")

    loop = CognitiveLoop(
        store,
        llm,
        search,
        fetch_top_pages=0,
        after_stage=crash_after_explore,
    )
    with pytest.raises(RuntimeError, match="simulated crash"):
        loop.run_cycle()

    crashed = StateStore(workspace).load_checkpoint()
    assert crashed.current_stage == "falsify"
    assert crashed.cycle_number == 0
    assert "target" in crashed.metadata["scratch"]
    assert "explore" in crashed.metadata["scratch"]
    stages_before = [call["stage"] for call in llm.calls]
    assert stages_before == ["target", "explore"]

    resumed_llm = FakeLLM()
    resumed = CognitiveLoop(
        StateStore(workspace),
        resumed_llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    resumed.run_cycle()
    resumed_stages = [call["stage"] for call in resumed_llm.calls]
    assert resumed_stages == ["falsify", "prior_art", "compress"]
    done = StateStore(workspace).load_checkpoint()
    assert done.current_stage == "idle"
    assert done.cycle_number == 1
    assert done.metadata.get("scratch") == {}
