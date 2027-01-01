"""Review fixes: keyword queries, per-stage temperatures, URL grounding."""

from __future__ import annotations

from pathlib import Path

from research_loop.dossier import generate_dossier
from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.queries import extract_keyword_query
from research_loop.loop.schemas import TargetOutput
from research_loop.search.router import SearchRouter
from research_loop.search.types import SearchResult
from research_loop.state.store import StateStore
from tests.fakes import FakeLLM, FakeSearchAdapter

GROUNDED = "https://example.test/inhibition"
HALLUCINATED = "https://evil.test/not-in-search"


def _workspace(tmp_path: Path) -> StateStore:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nKeyword search.\n", encoding="utf-8")
    return store


def test_target_emits_keyword_queries_and_stages_use_them(tmp_path: Path) -> None:
    adapter = FakeSearchAdapter()
    llm = FakeLLM()
    store = _workspace(tmp_path)
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([adapter], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    assert adapter.queries[:2] == [
        "sparse coding lateral inhibition",
        "reconstruction error inhibition ablation",
    ]
    assert adapter.queries[2] == "inhibition ablation null reconstruction error"
    for query in adapter.queries:
        assert 3 <= len(query.split()) <= 8
        assert query != llm.default["target"]["statement"]
        assert "counterexample OR replication failure" not in query


def test_keyword_fallback_when_stage1_omits_queries(tmp_path: Path) -> None:
    adapter = FakeSearchAdapter()
    llm = FakeLLM(
        {
            "target": [
                {
                    "statement": "Sparse coding predicts that reconstruction error rises when lateral inhibition is removed.",
                    "falsifiable_prediction": "Ablating inhibition increases reconstruction error on held-out patches.",
                    "rationale": "Need a fallback.",
                    "target_kind": "hypothesis",
                }
            ]
        }
    )
    store = _workspace(tmp_path)
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([adapter], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    parsed = TargetOutput.from_dict(llm.default["target"] | {"search_queries": [], "falsification_query": ""})
    # The omitted-query target used in this cycle is the scripted payload, not the default.
    omitted = TargetOutput.from_dict(
        {
            "statement": "Sparse coding predicts that reconstruction error rises when lateral inhibition is removed.",
            "falsifiable_prediction": "Ablating inhibition increases reconstruction error on held-out patches.",
        }
    )
    assert omitted.search_queries
    assert omitted.falsification_query
    assert adapter.queries[0] == omitted.search_queries[0]
    assert omitted.falsification_query in adapter.queries
    assert extract_keyword_query(omitted.statement)
    assert parsed.search_queries  # default payload still parses


def test_per_stage_temperatures_are_passed_to_llm(tmp_path: Path) -> None:
    llm = FakeLLM(
        {
            "explore": [
                "not-json",
                {
                    "queries": ["sparse coding lateral inhibition"],
                    "prediction_errors": [],
                    "analogies": [
                        {
                            "source_domain": "a",
                            "target_domain": "b",
                            "mapping": "m",
                            "where_it_breaks": "breaks here",
                        }
                    ],
                    "candidate_beliefs": ["A grounded belief."],
                    "evidence": [],
                },
            ]
        }
    )
    store = _workspace(tmp_path)
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    by_stage = {}
    repair_temps = []
    for call in llm.calls:
        if call["repair"]:
            repair_temps.append(call["temperature"])
        else:
            by_stage.setdefault(call["stage"], []).append(call["temperature"])
    assert by_stage["target"] == [0.3]
    assert by_stage["explore"] == [0.7]
    assert by_stage["falsify"] == [0.1]
    assert by_stage["prior_art"] == [0.1]
    assert by_stage["compress"] == [0.1]
    assert repair_temps == [0.0]


def test_hallucinated_urls_are_stripped_from_living_state_and_dossier(tmp_path: Path) -> None:
    adapter = FakeSearchAdapter(
        [
            SearchResult(
                title="Inhibition ablation",
                url=GROUNDED,
                snippet="Observed evidence.",
                source="fake",
            )
        ]
    )
    llm = FakeLLM(
        {
            "explore": [
                {
                    "queries": ["sparse coding lateral inhibition"],
                    "prediction_errors": [
                        {
                            "claim": f"Conflict reported at {HALLUCINATED} and {GROUNDED}",
                            "contradiction": "Sources disagree.",
                            "sources": [GROUNDED, HALLUCINATED],
                        }
                    ],
                    "analogies": [
                        {
                            "source_domain": "immune repertoire",
                            "target_domain": "sparse coding",
                            "mapping": f"See {HALLUCINATED}",
                            "where_it_breaks": "Different memory substrate.",
                        }
                    ],
                    "candidate_beliefs": [
                        f"Inhibition matters according to {GROUNDED} and {HALLUCINATED}."
                    ],
                    "evidence": [
                        {"note": "grounded", "url": GROUNDED},
                        {"note": "invented", "url": HALLUCINATED},
                    ],
                }
            ],
            "falsify": [
                {
                    "verdict": "survives",
                    "reasoning": f"Supported by {GROUNDED}; ignore {HALLUCINATED}.",
                    "counterevidence": [],
                    "confounders": [],
                    "sources": [GROUNDED, HALLUCINATED],
                    "what_killed_it": None,
                }
            ],
        }
    )
    store = _workspace(tmp_path)
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([adapter], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()

    living_blobs = []
    for name in ("beliefs", "tensions", "analogies", "dead_ends", "discoveries"):
        for entry in store.read_entries(name):
            living_blobs.append(entry.content)
            living_blobs.append(str(entry.metadata))
    joined = "\n".join(living_blobs)
    assert GROUNDED in joined
    assert HALLUCINATED not in joined

    dossier = generate_dossier(store).read_text(encoding="utf-8")
    assert GROUNDED in dossier
    assert HALLUCINATED not in dossier
    checkpoint = store.load_checkpoint()
    assert GROUNDED in (checkpoint.metadata.get("grounded_urls") or [])
    assert HALLUCINATED in (checkpoint.metadata.get("dropped_urls") or [])
