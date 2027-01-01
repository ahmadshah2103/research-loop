"""v0.8 experimenter: sandbox, ledger, API, MCP, and Stage 1 injection."""

from __future__ import annotations

import json
import stat
import textwrap
from pathlib import Path

from research_loop.cli import main
from research_loop.escalations import EscalationQueue
from research_loop.experiments.ledger import ExperimentLedger, pareto_frontier
from research_loop.experiments.models import ExperimentRun, ExperimentSpec, MetricSpec
from research_loop.experiments.runner import inspect_command, run_experiment, stripped_environ
from research_loop.loop.engine import CognitiveLoop
from research_loop.mcp.server import SAFE_TOOLS, McpServer
from research_loop.search.router import SearchRouter
from research_loop.state.store import StateStore
from tests.fakes import FakeLLM, FakeSearchAdapter
from tests.test_api import ApiHarness


def _write_script(path: Path, body: str) -> None:
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _metric_script(metric: str, value: float, *, extra: str = "") -> str:
    return f"""
        import json, os
        {extra}
        path = os.environ["RESEARCH_LOOP_RESULTS_PATH"]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({{{metric!r}: {value}}}, handle)
    """


def _lab(tmp_path: Path) -> tuple[Path, Path]:
    workspace = tmp_path / "ws"
    target = tmp_path / "target"
    workspace.mkdir()
    target.mkdir()
    StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nMeasure recall.\n", encoding="utf-8")
    return workspace, target


def _spec(target: Path, **overrides: object) -> ExperimentSpec:
    payload = {
        "id": "exp-recall",
        "hypothesis": "Candidate raises recall above the baseline.",
        "target_dir": str(target),
        "baseline_cmd": "python3 baseline.py",
        "candidate_cmd": "python3 candidate.py",
        "metrics": [{"name": "recall", "direction": "higher", "threshold": 0.7}],
        "timeout_sec": 20,
        "max_memory_mb": 2048,
        "seed": 42,
    }
    payload.update(overrides)
    return ExperimentSpec.from_dict(payload)


def test_winning_and_falsified_subprocess_runs(tmp_path: Path) -> None:
    workspace, target = _lab(tmp_path)
    _write_script(target / "baseline.py", _metric_script("recall", 0.72))
    _write_script(target / "candidate.py", _metric_script("recall", 0.91))
    win = run_experiment(workspace, _spec(target))
    assert win.status == "frontier"
    assert win.is_frontier is True
    assert win.candidate_metrics["recall"] == 0.91
    artifact = Path(win.artifact_dir)
    for name in ("spec.json", "results.json", "stdout.log", "stderr.log", "metadata.json"):
        assert (artifact / name).is_file(), name
    assert (workspace / "experiments" / "ledger.json").is_file()
    assert (workspace / "experiments" / "ledger.csv").is_file()

    _write_script(target / "candidate.py", _metric_script("recall", 0.4))
    lost = run_experiment(
        workspace,
        _spec(target, id="exp-fail", hypothesis="Weaker candidate still wins."),
    )
    assert lost.status == "falsified"
    dead = (workspace / "dead_ends.md").read_text(encoding="utf-8")
    assert lost.run_id in dead
    assert "0.4" in dead
    assert "Weaker candidate still wins." in dead


def test_secret_env_is_stripped_from_experiment_subprocess(tmp_path: Path, monkeypatch) -> None:
    workspace, target = _lab(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-key")
    monkeypatch.setenv("OPENAI_API_KEY", "super-secret-openai-key")
    probe = """
        import json, os
        leaked = os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
        print("LEAK=" + leaked)
        path = os.environ["RESEARCH_LOOP_RESULTS_PATH"]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"recall": 0.8 if not leaked else 0.1}, handle)
    """
    _write_script(target / "baseline.py", probe)
    _write_script(target / "candidate.py", probe)
    run = run_experiment(workspace, _spec(target, metrics=[{"name": "recall", "direction": "higher"}]))
    stdout = (Path(run.artifact_dir) / "stdout.log").read_text(encoding="utf-8")
    assert "super-secret-gemini-key" not in stdout
    assert "super-secret-openai-key" not in stdout
    assert "LEAK=" in stdout
    assert run.candidate_metrics["recall"] == 0.8
    env = stripped_environ(results_path=tmp_path / "results.json", seed=7)
    assert "GEMINI_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env
    assert env["RESEARCH_LOOP_SEED"] == "7"
    assert set(env) <= {
        "PATH",
        "HOME",
        "TMPDIR",
        "PYTHONUTF8",
        "RESEARCH_LOOP_RESULTS_PATH",
        "RESEARCH_LOOP_SEED",
    }


def test_timeout_kills_long_running_command(tmp_path: Path) -> None:
    workspace, target = _lab(tmp_path)
    _write_script(target / "baseline.py", _metric_script("recall", 0.8))
    _write_script(
        target / "candidate.py",
        """
        import time
        time.sleep(30)
        """,
    )
    run = run_experiment(workspace, _spec(target, timeout_sec=1))
    assert run.status == "timeout"
    assert run.wall_sec < 15


def test_blocked_patterns_queue_escalation(tmp_path: Path) -> None:
    workspace, target = _lab(tmp_path)
    queue = EscalationQueue(path=workspace / "escalations.json")
    blocked_pip = run_experiment(
        workspace,
        _spec(target, baseline_cmd="pip install numpy", candidate_cmd="python3 candidate.py"),
        escalations=queue,
    )
    assert blocked_pip.status == "blocked_approval"
    blocked_curl = run_experiment(
        workspace,
        _spec(target, candidate_cmd="curl https://example.test/payload"),
        escalations=queue,
    )
    assert blocked_curl.status == "blocked_approval"
    pending = queue.list(status="pending")
    assert len(pending) >= 2
    assert inspect_command("python3 train.py") is None
    assert inspect_command("sudo rm -rf /") is not None


def test_pareto_frontier_respects_metric_directions() -> None:
    metrics = [
        MetricSpec(name="recall", direction="higher"),
        MetricSpec(name="latency_ms", direction="lower"),
    ]
    runs = [
        ExperimentRun(
            run_id="a",
            spec_id="s",
            hypothesis="high recall",
            status="passed",
            git_sha="",
            started_at="",
            ended_at="",
            wall_sec=1,
            cpu_sec=1,
            exit_code=0,
            candidate_metrics={"recall": 0.95, "latency_ms": 40},
        ),
        ExperimentRun(
            run_id="b",
            spec_id="s",
            hypothesis="low latency",
            status="passed",
            git_sha="",
            started_at="",
            ended_at="",
            wall_sec=1,
            cpu_sec=1,
            exit_code=0,
            candidate_metrics={"recall": 0.80, "latency_ms": 10},
        ),
        ExperimentRun(
            run_id="c",
            spec_id="s",
            hypothesis="dominated",
            status="passed",
            git_sha="",
            started_at="",
            ended_at="",
            wall_sec=1,
            cpu_sec=1,
            exit_code=0,
            candidate_metrics={"recall": 0.70, "latency_ms": 50},
        ),
        ExperimentRun(
            run_id="d",
            spec_id="s",
            hypothesis="error",
            status="error",
            git_sha="",
            started_at="",
            ended_at="",
            wall_sec=1,
            cpu_sec=1,
            exit_code=1,
            candidate_metrics={"recall": 0.99, "latency_ms": 1},
        ),
    ]
    winners = {run.run_id for run in pareto_frontier(runs, metrics)}
    assert winners == {"a", "b"}


def test_stage1_explore_injects_ledger_summary(tmp_path: Path) -> None:
    workspace, target = _lab(tmp_path)
    _write_script(target / "baseline.py", _metric_script("recall", 0.72))
    _write_script(target / "candidate.py", _metric_script("recall", 0.91))
    run_experiment(workspace, _spec(target))
    _write_script(target / "candidate.py", _metric_script("recall", 0.2))
    run_experiment(workspace, _spec(target, hypothesis="A dominated idea."))
    llm = FakeLLM()
    loop = CognitiveLoop(
        StateStore(workspace),
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    explore_calls = [call for call in llm.calls if call["stage"] == "explore"]
    assert explore_calls
    prompt = explore_calls[0]["prompt"]
    assert "experiment_ledger" in prompt
    assert "frontier" in prompt
    assert "recent_falsified" in prompt


def test_cli_experiment_run_list_frontier(tmp_path: Path, capsys) -> None:
    workspace, target = _lab(tmp_path)
    _write_script(target / "baseline.py", _metric_script("recall", 0.72))
    _write_script(target / "candidate.py", _metric_script("recall", 0.91))
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_spec(target).to_dict()), encoding="utf-8")
    assert main(["experiment", "run", str(workspace), "--spec", str(spec_path)]) == 0
    listed = capsys.readouterr().out
    assert "frontier" in listed
    assert main(["experiment", "list", str(workspace)]) == 0
    assert "run_" in capsys.readouterr().out
    assert main(["experiment", "frontier", str(workspace)]) == 0
    assert "frontier" in capsys.readouterr().out


def test_http_experiment_endpoints_and_csrf(tmp_path: Path) -> None:
    harness = ApiHarness(tmp_path)
    try:
        status, created, _ = harness.request(
            "POST",
            "/api/v1/projects",
            {"name": "Lab", "topic": "recall", "goal": "measure"},
        )
        assert status == 201
        project_id = created["id"]
        workspace = harness.projects / project_id
        target = tmp_path / "target"
        target.mkdir()
        _write_script(target / "baseline.py", _metric_script("recall", 0.72))
        _write_script(target / "candidate.py", _metric_script("recall", 0.91))
        spec = _spec(target).to_dict()

        status, _, _ = harness.request(
            "POST",
            f"/api/v1/projects/{project_id}/experiments/run",
            spec,
            headers={"Host": "evil.example"},
        )
        assert status == 403

        status, payload, _ = harness.request(
            "POST",
            f"/api/v1/projects/{project_id}/experiments/run",
            spec,
        )
        assert status == 200
        assert payload["run"]["status"] == "frontier"
        status, listed, _ = harness.request("GET", f"/api/v1/projects/{project_id}/experiments")
        assert status == 200
        assert listed["summary"]["total"] == 1
        assert listed["frontier"]
        status, legacy, _ = harness.request("GET", f"/api/projects/{project_id}/experiments")
        assert status == 200
        assert legacy["summary"]["frontier"] == 1
        assert (workspace / "experiments" / "ledger.json").is_file()
    finally:
        harness.close()


def test_mcp_experiment_read_tools(tmp_path: Path) -> None:
    server = McpServer(projects_dir=str(tmp_path / "projects"), prefer_daemon=False)
    created = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "create_project",
                "arguments": {"name": "MCP lab", "topic": "recall", "goal": "measure"},
            },
        }
    )
    assert created is not None
    project_id = created["result"]["structuredContent"]["id"]
    workspace = tmp_path / "projects" / project_id
    target = tmp_path / "target"
    target.mkdir()
    _write_script(target / "baseline.py", _metric_script("recall", 0.72))
    _write_script(target / "candidate.py", _metric_script("recall", 0.91))
    run_experiment(workspace, _spec(target), project_id=project_id)
    names = {tool["name"] for tool in SAFE_TOOLS}
    assert "list_experiments" in names
    assert "get_experiment_frontier" in names
    assert "run_experiment" not in names
    listed = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "list_experiments", "arguments": {"project_id": project_id}},
        }
    )
    assert listed is not None
    payload = listed["result"]["structuredContent"]
    assert payload["summary"]["total"] == 1
    frontier = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "get_experiment_frontier", "arguments": {"project_id": project_id}},
        }
    )
    assert frontier is not None
    assert frontier["result"]["structuredContent"]["frontier"]


def test_git_worktree_does_not_mutate_working_tree(tmp_path: Path) -> None:
    workspace, target = _lab(tmp_path)
    _write_script(target / "baseline.py", _metric_script("recall", 0.72))
    _write_script(target / "candidate.py", _metric_script("recall", 0.91))
    (target / "marker.txt").write_text("original\n", encoding="utf-8")
    _write_script(
        target / "candidate.py",
        _metric_script("recall", 0.91, extra='open("marker.txt","w",encoding="utf-8").write("mutated\\n")'),
    )
    import subprocess

    subprocess.run(["git", "init"], cwd=target, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "lab@example.test"], cwd=target, check=True)
    subprocess.run(["git", "config", "user.name", "Lab"], cwd=target, check=True)
    subprocess.run(["git", "add", "."], cwd=target, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=target, check=True, capture_output=True)
    run = run_experiment(workspace, _spec(target))
    assert run.status == "frontier"
    assert (target / "marker.txt").read_text(encoding="utf-8") == "original\n"
    assert run.git_sha
    leftover = list(Path(target).glob("research-loop-exp-*"))
    assert leftover == []
    ledger = ExperimentLedger(workspace)
    assert ledger.summary()["summary"]["frontier"] == 1
