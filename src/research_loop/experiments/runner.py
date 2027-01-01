"""Sandboxed experiment runner with safety gates and secret-stripped env."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from research_loop.escalations import EscalationQueue
from research_loop.experiments.ledger import (
    ExperimentLedger,
    failed_threshold_reason,
    passes_thresholds,
    runs_dir,
    strictly_dominates,
)
from research_loop.experiments.models import ExperimentRun, ExperimentSpec
from research_loop.state.atomic import atomic_write_text

BLOCKED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pip install", re.compile(r"\bpip(?:3)?\s+install\b", re.IGNORECASE)),
    ("npm install", re.compile(r"\bnpm\s+install\b", re.IGNORECASE)),
    ("apt", re.compile(r"\bapt(?:-get)?\b", re.IGNORECASE)),
    ("brew", re.compile(r"\bbrew\b", re.IGNORECASE)),
    ("curl", re.compile(r"\bcurl\b", re.IGNORECASE)),
    ("wget", re.compile(r"\bwget\b", re.IGNORECASE)),
    ("rm -rf", re.compile(r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|-rf|-fr)\b")),
    ("git push", re.compile(r"\bgit\s+push\b", re.IGNORECASE)),
    ("sudo", re.compile(r"\bsudo\b", re.IGNORECASE)),
)

ENV_ALLOWLIST = ("PATH", "HOME", "TMPDIR")

_RLIMIT_HELPER = r"""
import os
import resource
import sys

timeout = int(sys.argv[1])
memory = int(sys.argv[2])
command = sys.argv[3]
try:
    resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout + 1))
except (ValueError, OSError, AttributeError):
    pass
try:
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
except (ValueError, OSError, AttributeError):
    pass
os.execvp("/bin/sh", ["/bin/sh", "-c", command])
"""


def _now_iso() -> str:
    return datetime.now(tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def inspect_command(command: str) -> str | None:
    text = str(command or "")
    for label, pattern in BLOCKED_PATTERNS:
        if pattern.search(text):
            return label
    return None


def blocked_reason(spec: ExperimentSpec) -> str | None:
    for field_name, command in (
        ("baseline_cmd", spec.baseline_cmd),
        ("candidate_cmd", spec.candidate_cmd),
    ):
        hit = inspect_command(command)
        if hit:
            return f"{field_name} contains blocked pattern {hit!r}"
    return None


def stripped_environ(
    *,
    results_path: Path,
    seed: int,
    source: dict[str, str] | None = None,
) -> dict[str, str]:
    host = source if source is not None else dict(os.environ)
    env: dict[str, str] = {}
    for key in ENV_ALLOWLIST:
        value = host.get(key)
        if value:
            env[key] = value
    env.setdefault("PATH", os.defpath)
    env.setdefault("HOME", str(Path.home()))
    env.setdefault("TMPDIR", tempfile.gettempdir())
    env["PYTHONUTF8"] = "1"
    env["RESEARCH_LOOP_RESULTS_PATH"] = str(results_path)
    env["RESEARCH_LOOP_SEED"] = str(seed)
    return env


def hardware_meta(*, git_sha: str, seed: int, wall_sec: float, cpu_sec: float) -> dict[str, Any]:
    return {
        "os": platform.platform(),
        "cpu_count": os.cpu_count() or 0,
        "python_version": sys.version.split()[0],
        "git_sha": git_sha,
        "seed": seed,
        "wall_sec": wall_sec,
        "cpu_sec": cpu_sec,
    }


def resolve_escalation_queue(
    project_dir: Path,
    escalations: EscalationQueue | None = None,
) -> EscalationQueue:
    if escalations is not None:
        return escalations
    parent = project_dir.parent
    if parent.name == "projects":
        return EscalationQueue(projects_dir=parent)
    local = project_dir / "escalations.json"
    sibling = parent / "escalations.json"
    if sibling.exists() and not local.exists():
        return EscalationQueue(path=sibling)
    return EscalationQueue(path=local)


def run_experiment(
    project_dir: str | Path,
    spec: ExperimentSpec | dict[str, Any],
    *,
    escalations: EscalationQueue | None = None,
    caller: str = "cli",
    project_id: str | None = None,
) -> ExperimentRun:
    workspace = Path(project_dir)
    workspace.mkdir(parents=True, exist_ok=True)
    parsed = spec if isinstance(spec, ExperimentSpec) else ExperimentSpec.from_dict(spec)
    ledger = ExperimentLedger(workspace)
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    artifact_dir = runs_dir(workspace) / run_id
    artifact_dir.mkdir(parents=True, exist_ok=True)
    started_at = _now_iso()
    git_sha = _git_sha(Path(parsed.target_dir))
    atomic_write_text(
        artifact_dir / "spec.json",
        json.dumps(parsed.to_dict(), indent=2, sort_keys=True) + "\n",
    )

    blocked = blocked_reason(parsed)
    if blocked:
        queue = resolve_escalation_queue(workspace, escalations)
        queued = queue.refuse_and_queue(
            action="run_experiment",
            reason=blocked,
            caller=caller,
            project_id=project_id,
            payload={"spec": parsed.to_dict(), "run_id": run_id},
        )
        ended_at = _now_iso()
        run = ExperimentRun(
            run_id=run_id,
            spec_id=parsed.id,
            hypothesis=parsed.hypothesis,
            status="blocked_approval",
            git_sha=git_sha,
            started_at=started_at,
            ended_at=ended_at,
            wall_sec=0.0,
            cpu_sec=0.0,
            exit_code=None,
            verdict_reason=blocked,
            hardware_meta=hardware_meta(git_sha=git_sha, seed=parsed.seed, wall_sec=0.0, cpu_sec=0.0),
            artifact_dir=str(artifact_dir),
        )
        _write_run_artifacts(
            artifact_dir,
            run,
            results={"blocked": True, "escalation": queued.get("escalation")},
            stdout="",
            stderr=blocked,
        )
        return ledger.record(run, parsed, write_dead_end=False)

    sandbox: Path | None = None
    worktree_repo: Path | None = None
    wall_start = time.monotonic()
    cpu_start = _cpu_seconds()
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    baseline_metrics: dict[str, float] = {}
    candidate_metrics: dict[str, float] = {}
    exit_code: int | None = None
    status = "error"
    verdict = ""
    try:
        target = Path(parsed.target_dir).expanduser().resolve()
        if not target.is_dir():
            raise FileNotFoundError(f"target_dir {target} does not exist")
        sandbox, worktree_repo, cwd = _prepare_sandbox(target)
        baseline_results = artifact_dir / "baseline_results.json"
        candidate_results = artifact_dir / "results.json"
        baseline_exec = _run_command(
            parsed.baseline_cmd,
            cwd=cwd,
            timeout_sec=parsed.timeout_sec,
            max_memory_mb=parsed.max_memory_mb,
            seed=parsed.seed,
            results_path=baseline_results,
        )
        stdout_chunks.append("=== baseline stdout ===\n" + baseline_exec.stdout)
        stderr_chunks.append("=== baseline stderr ===\n" + baseline_exec.stderr)
        if baseline_exec.timed_out:
            status = "timeout"
            verdict = f"baseline_cmd exceeded timeout_sec={parsed.timeout_sec}"
            exit_code = baseline_exec.exit_code
        elif baseline_exec.exit_code != 0:
            status = "error"
            verdict = f"baseline_cmd exited {baseline_exec.exit_code}"
            exit_code = baseline_exec.exit_code
        else:
            baseline_metrics = _read_metrics(baseline_results, parsed)
            candidate_exec = _run_command(
                parsed.candidate_cmd,
                cwd=cwd,
                timeout_sec=parsed.timeout_sec,
                max_memory_mb=parsed.max_memory_mb,
                seed=parsed.seed,
                results_path=candidate_results,
            )
            stdout_chunks.append("=== candidate stdout ===\n" + candidate_exec.stdout)
            stderr_chunks.append("=== candidate stderr ===\n" + candidate_exec.stderr)
            exit_code = candidate_exec.exit_code
            if candidate_exec.timed_out:
                status = "timeout"
                verdict = f"candidate_cmd exceeded timeout_sec={parsed.timeout_sec}"
            elif candidate_exec.exit_code != 0:
                status = "error"
                verdict = f"candidate_cmd exited {candidate_exec.exit_code}"
            else:
                candidate_metrics = _read_metrics(candidate_results, parsed)
                status, verdict = _judge(
                    parsed,
                    baseline_metrics,
                    candidate_metrics,
                    ledger,
                )
    except Exception as exc:  # noqa: BLE001
        status = "error"
        verdict = str(exc)
        stderr_chunks.append(str(exc))
    finally:
        _cleanup_sandbox(sandbox, worktree_repo)

    wall_sec = max(0.0, time.monotonic() - wall_start)
    cpu_sec = max(0.0, _cpu_seconds() - cpu_start)
    ended_at = _now_iso()
    run = ExperimentRun(
        run_id=run_id,
        spec_id=parsed.id,
        hypothesis=parsed.hypothesis,
        status=status,  # type: ignore[arg-type]
        git_sha=git_sha,
        started_at=started_at,
        ended_at=ended_at,
        wall_sec=round(wall_sec, 4),
        cpu_sec=round(cpu_sec, 4),
        exit_code=exit_code,
        baseline_metrics=baseline_metrics,
        candidate_metrics=candidate_metrics,
        is_frontier=False,
        verdict_reason=verdict,
        hardware_meta=hardware_meta(
            git_sha=git_sha, seed=parsed.seed, wall_sec=round(wall_sec, 4), cpu_sec=round(cpu_sec, 4)
        ),
        artifact_dir=str(artifact_dir),
    )
    combined_results = {
        "baseline": baseline_metrics,
        "candidate": candidate_metrics,
    }
    recorded = ledger.record(run, parsed)
    _write_run_artifacts(
        artifact_dir,
        recorded,
        results=combined_results,
        stdout="\n".join(stdout_chunks),
        stderr="\n".join(stderr_chunks),
    )
    return recorded


class _ExecResult:
    def __init__(
        self,
        *,
        exit_code: int | None,
        stdout: str,
        stderr: str,
        timed_out: bool,
    ) -> None:
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.timed_out = timed_out


def _run_command(
    command: str,
    *,
    cwd: Path,
    timeout_sec: int,
    max_memory_mb: int,
    seed: int,
    results_path: Path,
) -> _ExecResult:
    if results_path.exists():
        results_path.unlink()
    env = stripped_environ(results_path=results_path, seed=seed)
    memory_bytes = int(max_memory_mb) * 1024 * 1024
    argv = [
        sys.executable,
        "-c",
        _RLIMIT_HELPER,
        str(int(timeout_sec)),
        str(memory_bytes),
        command,
    ]
    proc = subprocess.Popen(  # noqa: S603
        argv,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        text=True,
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_group(proc)
        stdout, stderr = proc.communicate(timeout=5)
    return _ExecResult(
        exit_code=proc.returncode,
        stdout=stdout or "",
        stderr=stderr or "",
        timed_out=timed_out,
    )


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    if proc.pid is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        proc.terminate()
    try:
        proc.wait(timeout=2)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        proc.kill()


def _read_metrics(path: Path, spec: ExperimentSpec) -> dict[str, float]:
    if not path.is_file():
        raise FileNotFoundError(
            f"metrics file missing at RESEARCH_LOOP_RESULTS_PATH ({path.name})"
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("results.json must be a JSON object of {metric_name: float}") from exc
    if not isinstance(raw, dict):
        raise ValueError("results.json must be a JSON object of {metric_name: float}")
    metrics: dict[str, float] = {}
    for metric in spec.metrics:
        if metric.name not in raw:
            raise ValueError(f"results.json missing metric {metric.name!r}")
        value = raw[metric.name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"metric {metric.name!r} must be a float")
        number = float(value)
        if number != number:
            raise ValueError(f"metric {metric.name!r} must be a finite float")
        metrics[metric.name] = number
    return metrics


def _judge(
    spec: ExperimentSpec,
    baseline: dict[str, float],
    candidate: dict[str, float],
    ledger: ExperimentLedger,
) -> tuple[str, str]:
    threshold_reason = failed_threshold_reason(candidate, spec.metrics)
    if threshold_reason:
        return "falsified", f"candidate failed metric threshold: {threshold_reason}"
    if strictly_dominates(baseline, candidate, spec.metrics):
        return "falsified", "candidate is strictly dominated by baseline metrics"
    frontier = ledger.frontier(spec)
    for winner in frontier:
        if strictly_dominates(winner.candidate_metrics, candidate, spec.metrics):
            return (
                "falsified",
                f"candidate is strictly dominated by frontier run {winner.run_id}",
            )
    if not passes_thresholds(candidate, spec.metrics):
        return "falsified", "candidate failed metric thresholds"
    return "passed", "candidate passed thresholds and is not dominated"


def _prepare_sandbox(target: Path) -> tuple[Path, Path | None, Path]:
    git_root = _git_toplevel(target)
    tmp = Path(tempfile.mkdtemp(prefix="research-loop-exp-"))
    if git_root is not None:
        worktree = tmp / "worktree"
        subprocess.run(  # noqa: S603
            ["git", "-C", str(git_root), "worktree", "add", "--detach", str(worktree), "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
        relative = target.relative_to(git_root)
        cwd = worktree / relative
        return tmp, git_root, cwd
    sandbox = tmp / "sandbox"
    shutil.copytree(target, sandbox, dirs_exist_ok=False)
    return tmp, None, sandbox


def _cleanup_sandbox(sandbox: Path | None, worktree_repo: Path | None) -> None:
    if sandbox is None:
        return
    worktree = sandbox / "worktree"
    if worktree_repo is not None and worktree.exists():
        subprocess.run(  # noqa: S603
            ["git", "-C", str(worktree_repo), "worktree", "remove", "--force", str(worktree)],
            check=False,
            capture_output=True,
            text=True,
        )
        subprocess.run(  # noqa: S603
            ["git", "-C", str(worktree_repo), "worktree", "prune"],
            check=False,
            capture_output=True,
            text=True,
        )
    shutil.rmtree(sandbox, ignore_errors=True)


def _git_toplevel(path: Path) -> Path | None:
    try:
        result = subprocess.run(  # noqa: S603
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    root = Path(result.stdout.strip())
    return root if root.is_dir() else None


def _git_sha(path: Path) -> str:
    try:
        result = subprocess.run(  # noqa: S603
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def _cpu_seconds() -> float:
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        return float(usage.ru_utime + usage.ru_stime)
    except Exception:
        return 0.0


def _write_run_artifacts(
    artifact_dir: Path,
    run: ExperimentRun,
    *,
    results: dict[str, Any],
    stdout: str,
    stderr: str,
) -> None:
    atomic_write_text(artifact_dir / "results.json", json.dumps(results, indent=2, sort_keys=True) + "\n")
    atomic_write_text(artifact_dir / "stdout.log", stdout)
    atomic_write_text(artifact_dir / "stderr.log", stderr)
    metadata = {
        **run.hardware_meta,
        "run_id": run.run_id,
        "status": run.status,
        "exit_code": run.exit_code,
        "wall_sec": run.wall_sec,
        "cpu_sec": run.cpu_sec,
        "git_sha": run.git_sha,
    }
    atomic_write_text(
        artifact_dir / "metadata.json",
        json.dumps(metadata, indent=2, sort_keys=True) + "\n",
    )
