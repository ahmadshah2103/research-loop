"""Multi-domain generality: algorithms, biotech/science, and product strategy."""

from __future__ import annotations

from pathlib import Path

from research_loop.cli import STARTER_CONFIG
from research_loop.config import load_config
from research_loop.loop.engine import CognitiveLoop
from research_loop.loop.prior_art import generate_prior_art_queries
from research_loop.search.router import SearchRouter
from research_loop.search.types import SearchResult
from research_loop.state.store import StateStore
from tests.fakes import FakeLLM, FakeSearchAdapter

ROOT = Path(__file__).resolve().parents[1]
DOMAINS = (
    ("algorithms", "examples/algorithms/brief.md", "examples/algorithms/config.example.yaml"),
    ("biotech", "examples/biotech/brief.md", "examples/biotech/config.example.yaml"),
    (
        "product-strategy",
        "examples/product-strategy/brief.md",
        "examples/product-strategy/config.example.yaml",
    ),
)


def test_domain_configs_load_without_filtered_ann_assumptions(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEYS", "test-gemini-key-aaaa")
    for _name, _brief, config_rel in DOMAINS:
        config = load_config(ROOT / config_rel, environ={"GEMINI_API_KEYS": "test-gemini-key-aaaa"})
        assert config.providers
        assert config.loop.prior_art_enabled is True
        assert "HNSW" not in (ROOT / config_rel).read_text(encoding="utf-8")


def test_prior_art_queries_work_across_domains() -> None:
    mechanisms = [
        "Cache-oblivious Hilbert layout reduces BFS cache misses on power-law graphs",
        "Chromatin-aware features predict Cas9 off-target cleavage in primary cells",
        "Seat floor plus usage overage improves net revenue retention for small teams",
    ]
    for mechanism in mechanisms:
        queries = generate_prior_art_queries(mechanism, limit=2)
        assert 1 <= len(queries) <= 2
        for query in queries:
            assert 3 <= len(query.split()) <= 8


def test_cognitive_loop_runs_on_each_domain_brief(tmp_path: Path) -> None:
    for name, brief_rel, _config_rel in DOMAINS:
        workspace = tmp_path / name
        store = StateStore(workspace)
        brief = (ROOT / brief_rel).read_text(encoding="utf-8")
        (workspace / "brief.md").write_text(brief, encoding="utf-8")
        adapter = FakeSearchAdapter(
            [
                SearchResult(
                    title=f"{name} source",
                    url=f"https://example.test/{name}",
                    snippet=f"Grounded evidence for the {name} brief.",
                    source="fake",
                )
            ]
        )
        llm = FakeLLM(
            {
                "explore": [
                    {
                        "queries": [f"{name} grounded search"],
                        "prediction_errors": [
                            {
                                "claim": f"{name} claim",
                                "contradiction": "mixed evidence",
                                "sources": [f"https://example.test/{name}"],
                            }
                        ],
                        "analogies": [
                            {
                                "source_domain": "control systems",
                                "target_domain": name,
                                "mapping": "Feedback under scarce measurements.",
                                "where_it_breaks": "Research briefs are not closed-loop plants.",
                            }
                        ],
                        "candidate_beliefs": [f"{name} belief from grounded evidence."],
                        "evidence": [{"note": "hit", "url": f"https://example.test/{name}"}],
                    }
                ],
                "falsify": [
                    {
                        "verdict": "survives",
                        "reasoning": "Grounded source supports a narrow reading.",
                        "counterevidence": [],
                        "confounders": [],
                        "sources": [f"https://example.test/{name}"],
                        "narrowed_statement": None,
                        "what_killed_it": None,
                        "quantitative_check": "Reported effect exceeded 10% in the cited source.",
                        "evidence_quote": f"Grounded evidence for the {name} brief.",
                        "repaired_mechanism": None,
                    }
                ],
            }
        )
        loop = CognitiveLoop(
            store,
            llm,
            SearchRouter([adapter], max_queries_per_cycle=3),
            fetch_top_pages=0,
        )
        result = loop.run_cycle()
        assert result is not None
        stages = [call["stage"] for call in llm.calls]
        assert stages[:2] == ["target", "explore"]
        assert "falsify" in stages
        target_prompt = next(call["prompt"] for call in llm.calls if call["stage"] == "target")
        assert "Research brief" in target_prompt
        assert brief.split("Topic:", 1)[1].splitlines()[0].strip() in target_prompt
        checkpoint = store.load_checkpoint()
        assert checkpoint.cycle_number == 1
        assert checkpoint.current_stage == "idle"


def test_starter_config_is_domain_agnostic() -> None:
    assert "HNSW" not in STARTER_CONFIG
    assert "Filtered ANN" not in STARTER_CONFIG
    assert "prior_art_enabled: true" in STARTER_CONFIG
