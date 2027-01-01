"""CLI init/run/status/digest and dossier output."""

from __future__ import annotations

from pathlib import Path

from research_loop.cli import main
from research_loop.loop.engine import CognitiveLoop
from research_loop.search.router import SearchRouter
from research_loop.state.store import StateStore
from tests.fakes import FakeLLM, FakeSearchAdapter


def test_init_status_and_digest(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "lab"
    monkeypatch.chdir(tmp_path)
    assert main(["init", str(workspace), "--topic", "sparse coding"]) == 0
    assert (workspace / "brief.md").is_file()
    assert "sparse coding" in (workspace / "brief.md").read_text(encoding="utf-8")
    assert (workspace / "config.yaml").is_file()
    assert (workspace / "state.json").is_file()
    for name in ("beliefs", "tensions", "analogies", "dead_ends", "discoveries"):
        assert (workspace / f"{name}.md").is_file()

    store = StateStore(workspace)
    store.add_entry(
        "beliefs",
        "Inhibition reduces reconstruction error.",
        entry_id="bel_cli",
        metadata={"status": "active", "sources": ["https://example.test/inhibition"]},
    )
    store.add_entry(
        "analogies",
        "immune → sparse: scarce detectors\nwhere_it_breaks: clonal vs distributed",
        entry_id="ana_cli",
        metadata={
            "status": "active",
            "where_it_breaks": "clonal vs distributed",
            "sources": ["https://example.test/analogy"],
        },
    )
    store.add_entry(
        "dead_ends",
        "Falsified: universal inhibition.\nWhat killed it: null ablation.\nSources: https://example.test/null",
        entry_id="ded_cli",
        metadata={
            "status": "resolved",
            "what_killed_it": "null ablation",
            "sources": ["https://example.test/null"],
        },
    )
    store.add_entry(
        "tensions",
        "Does inhibition help undercomplete codes?",
        entry_id="ten_cli",
        metadata={"status": "open"},
    )
    store.add_entry(
        "discoveries",
        "Surviving hypothesis: inhibition helps overcomplete codes.",
        entry_id="dis_cli",
        metadata={"status": "active", "sources": ["https://example.test/survive"]},
    )

    assert main(["status", str(workspace)]) == 0
    dossier = workspace / "dossier.md"
    assert main(["digest", str(workspace)]) == 0
    text = dossier.read_text(encoding="utf-8")
    assert "Research brief" in text
    assert "sparse coding" in text
    assert "where_it_breaks: clonal vs distributed" in text
    assert "what killed it: null ablation" in text
    assert "Does inhibition help undercomplete codes?" in text
    assert "https://example.test/inhibition" in text
    assert "https://example.test/null" in text
    assert "Concrete experiment proposals" in text


def test_run_cycles_with_injected_loop(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "lab"
    monkeypatch.chdir(tmp_path)
    assert main(["init", str(workspace), "--topic", "prediction error"]) == 0
    # Avoid YAML env interpolation during the CLI run path.
    (workspace / "config.yaml").write_text(
        """
providers: []
search:
  adapters: [arxiv, open_web]
  max_queries_per_cycle: 3
loop:
  dry_cycle_threshold: 3
  persist_router_state: false
state:
  workspace_dir: unused
""",
        encoding="utf-8",
    )

    def factory(*, store, config, stop_event):
        return CognitiveLoop(
            store,
            FakeLLM(),
            SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
            loop_config=config.loop,
            fetch_top_pages=0,
            stop_event=stop_event,
        )

    monkeypatch.setattr("research_loop.cli.LOOP_FACTORY", factory)
    assert main(["run", str(workspace), "--cycles", "2"]) == 0
    checkpoint = StateStore(workspace).load_checkpoint()
    assert checkpoint.cycle_number == 2
    assert checkpoint.current_stage == "idle"
    assert main(["status", str(workspace)]) == 0
    assert main(["digest", str(workspace), "--output", str(tmp_path / "out.md")]) == 0
    dossier = (tmp_path / "out.md").read_text(encoding="utf-8")
    assert "Cycle number: 2" in dossier
    assert "Surviving structural analogies" in dossier
