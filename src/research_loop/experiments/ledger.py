"""Immutable experiment ledger, Pareto frontier, and auto-falsifier."""

from __future__ import annotations

import csv
import io
import json
import threading
from pathlib import Path
from typing import Any

from research_loop.experiments.models import ExperimentRun, ExperimentSpec, MetricSpec
from research_loop.state.atomic import atomic_write_text
from research_loop.state.markdown import utc_now_iso
from research_loop.state.store import StateStore

LEDGER_JSON = "ledger.json"
LEDGER_CSV = "ledger.csv"
_LOCK = threading.Lock()

FRONTIER_ELIGIBLE = {"frontier", "passed"}
SKIP_FRONTIER = {"error", "timeout", "blocked_approval", "falsified"}


def experiments_dir(project_dir: str | Path) -> Path:
    return Path(project_dir) / "experiments"


def ledger_json_path(project_dir: str | Path) -> Path:
    return experiments_dir(project_dir) / LEDGER_JSON


def ledger_csv_path(project_dir: str | Path) -> Path:
    return experiments_dir(project_dir) / LEDGER_CSV


def runs_dir(project_dir: str | Path) -> Path:
    return experiments_dir(project_dir) / "runs"


class ExperimentLedger:
    """Append-only experiment history with a recomputed Pareto frontier."""

    def __init__(self, project_dir: str | Path) -> None:
        self.project_dir = Path(project_dir)
        self.root = experiments_dir(self.project_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        runs_dir(self.project_dir).mkdir(parents=True, exist_ok=True)

    def load_runs(self) -> list[ExperimentRun]:
        path = ledger_json_path(self.project_dir)
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        rows = raw.get("runs") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return []
        runs: list[ExperimentRun] = []
        for item in rows:
            if isinstance(item, dict) and item.get("run_id"):
                runs.append(ExperimentRun.from_dict(item))
        return runs

    def record(
        self,
        run: ExperimentRun,
        spec: ExperimentSpec,
        *,
        write_dead_end: bool = True,
    ) -> ExperimentRun:
        with _LOCK:
            runs = self.load_runs()
            if any(existing.run_id == run.run_id for existing in runs):
                raise ValueError(f"run {run.run_id!r} is already in the ledger")
            runs.append(run)
            self._recompute_frontier(runs, spec)
            recorded = next(item for item in runs if item.run_id == run.run_id)
            self._persist(runs)
        if write_dead_end and recorded.status == "falsified":
            append_dead_end(self.project_dir, recorded)
        return recorded

    def frontier(self, spec: ExperimentSpec | None = None) -> list[ExperimentRun]:
        runs = self.load_runs()
        metrics = spec.metrics if spec is not None else _metrics_from_runs(runs)
        if not metrics:
            return [run for run in runs if run.is_frontier]
        return pareto_frontier(runs, metrics)

    def summary(self) -> dict[str, Any]:
        runs = self.load_runs()
        counts = {
            "total": len(runs),
            "frontier": sum(1 for run in runs if run.status == "frontier" or run.is_frontier),
            "passed": sum(1 for run in runs if run.status == "passed"),
            "falsified": sum(1 for run in runs if run.status == "falsified"),
            "blocked": sum(1 for run in runs if run.status == "blocked_approval"),
            "error": sum(1 for run in runs if run.status == "error"),
            "timeout": sum(1 for run in runs if run.status == "timeout"),
        }
        return {
            "runs": [run.to_dict() for run in runs],
            "frontier": [run.to_dict() for run in runs if run.is_frontier],
            "summary": counts,
        }

    def _recompute_frontier(self, runs: list[ExperimentRun], spec: ExperimentSpec) -> None:
        winners = {run.run_id for run in pareto_frontier(runs, spec.metrics)}
        for run in runs:
            if run.status in {"error", "timeout", "blocked_approval", "falsified"}:
                run.is_frontier = False
                continue
            if run.run_id in winners:
                run.is_frontier = True
                run.status = "frontier"
            else:
                run.is_frontier = False
                if run.status == "frontier":
                    run.status = "passed"

    def _persist(self, runs: list[ExperimentRun]) -> None:
        payload = {
            "runs": [run.to_dict() for run in runs],
            "updated_at": utc_now_iso(),
        }
        atomic_write_text(
            ledger_json_path(self.project_dir),
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
        )
        atomic_write_text(ledger_csv_path(self.project_dir), _render_csv(runs))


def pareto_frontier(runs: list[ExperimentRun], metrics: list[MetricSpec]) -> list[ExperimentRun]:
    eligible = [
        run
        for run in runs
        if run.status not in SKIP_FRONTIER
        and run.candidate_metrics
        and _has_all_metrics(run.candidate_metrics, metrics)
        and passes_thresholds(run.candidate_metrics, metrics)
    ]
    winners: list[ExperimentRun] = []
    for candidate in eligible:
        dominated = False
        for other in eligible:
            if other.run_id == candidate.run_id:
                continue
            if strictly_dominates(other.candidate_metrics, candidate.candidate_metrics, metrics):
                dominated = True
                break
        if not dominated:
            winners.append(candidate)
    return winners


def passes_thresholds(values: dict[str, float], metrics: list[MetricSpec]) -> bool:
    for metric in metrics:
        if metric.threshold is None:
            continue
        if metric.name not in values:
            return False
        measured = float(values[metric.name])
        if metric.direction == "higher" and measured < metric.threshold:
            return False
        if metric.direction == "lower" and measured > metric.threshold:
            return False
    return True


def strictly_dominates(
    left: dict[str, float],
    right: dict[str, float],
    metrics: list[MetricSpec],
) -> bool:
    if not _has_all_metrics(left, metrics) or not _has_all_metrics(right, metrics):
        return False
    better_or_equal = True
    strictly_better = False
    for metric in metrics:
        lv = float(left[metric.name])
        rv = float(right[metric.name])
        if metric.direction == "higher":
            if lv < rv:
                better_or_equal = False
            elif lv > rv:
                strictly_better = True
        else:
            if lv > rv:
                better_or_equal = False
            elif lv < rv:
                strictly_better = True
    return better_or_equal and strictly_better


def failed_threshold_reason(values: dict[str, float], metrics: list[MetricSpec]) -> str | None:
    misses: list[str] = []
    for metric in metrics:
        if metric.name not in values:
            misses.append(f"{metric.name} missing")
            continue
        if metric.threshold is None:
            continue
        measured = float(values[metric.name])
        if metric.direction == "higher" and measured < metric.threshold:
            misses.append(
                f"{metric.name}={measured} below threshold {metric.threshold} (higher is better)"
            )
        elif metric.direction == "lower" and measured > metric.threshold:
            misses.append(
                f"{metric.name}={measured} above threshold {metric.threshold} (lower is better)"
            )
    if not misses:
        return None
    return "; ".join(misses)


def append_dead_end(project_dir: str | Path, run: ExperimentRun) -> None:
    workspace = Path(project_dir)
    measured = ", ".join(
        f"{name}={value}" for name, value in sorted(run.candidate_metrics.items())
    ) or "no candidate metrics"
    baseline = ", ".join(
        f"{name}={value}" for name, value in sorted(run.baseline_metrics.items())
    ) or "no baseline metrics"
    content = (
        f"Falsified experiment {run.run_id}: {run.hypothesis}\n"
        f"What killed it: {run.verdict_reason or 'candidate failed measured metrics'}\n"
        f"Candidate metrics: {measured}\n"
        f"Baseline metrics: {baseline}\n"
        f"Timestamp: {run.ended_at or utc_now_iso()}"
    )
    try:
        store = StateStore(workspace)
        store.add_entry(
            "dead_ends",
            content,
            metadata={
                "status": "resolved",
                "run_id": run.run_id,
                "what_killed_it": run.verdict_reason,
                "source": "experimenter",
            },
        )
    except Exception:
        path = workspace / "dead_ends.md"
        existing = path.read_text(encoding="utf-8") if path.exists() else "# Dead Ends\n"
        stamp = run.ended_at or utc_now_iso()
        block = f"\n## {stamp} {run.run_id}\n\n{content}\n"
        atomic_write_text(path, existing.rstrip() + "\n" + block)


def compact_ledger_summary(project_dir: str | Path, *, max_frontier: int = 8) -> dict[str, Any] | None:
    path = ledger_json_path(project_dir)
    if not path.is_file():
        return None
    ledger = ExperimentLedger(project_dir)
    runs = ledger.load_runs()
    if not runs:
        return None
    frontier = [run for run in runs if run.is_frontier][:max_frontier]
    falsified = [run for run in runs if run.status == "falsified"][-5:]
    return {
        "total_runs": len(runs),
        "frontier": [_compact_run(run) for run in frontier],
        "recent_falsified": [_compact_run(run) for run in falsified],
        "instruction": (
            "Treat measured experiment results as ground truth. Do not revive a "
            "hypothesis listed in recent_falsified unless new evidence changes the metrics."
        ),
    }


def _compact_run(run: ExperimentRun) -> dict[str, Any]:
    hypothesis = run.hypothesis.strip()
    if len(hypothesis) > 240:
        hypothesis = hypothesis[:237] + "..."
    return {
        "run_id": run.run_id,
        "status": run.status,
        "hypothesis": hypothesis,
        "candidate_metrics": dict(run.candidate_metrics),
        "baseline_metrics": dict(run.baseline_metrics),
        "verdict_reason": (run.verdict_reason or "")[:240],
        "ended_at": run.ended_at,
    }


def _has_all_metrics(values: dict[str, float], metrics: list[MetricSpec]) -> bool:
    return all(metric.name in values for metric in metrics)


def _metrics_from_runs(runs: list[ExperimentRun]) -> list[MetricSpec]:
    names: list[str] = []
    seen: set[str] = set()
    for run in runs:
        for name in list(run.candidate_metrics) + list(run.baseline_metrics):
            if name not in seen:
                seen.add(name)
                names.append(name)
    return [MetricSpec(name=name, direction="higher") for name in names]


def _render_csv(runs: list[ExperimentRun]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "run_id",
        "spec_id",
        "hypothesis",
        "status",
        "git_sha",
        "started_at",
        "ended_at",
        "wall_sec",
        "cpu_sec",
        "exit_code",
        "is_frontier",
        "verdict_reason",
        "baseline_metrics",
        "candidate_metrics",
        "artifact_dir",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for run in runs:
        writer.writerow(
            {
                "run_id": run.run_id,
                "spec_id": run.spec_id,
                "hypothesis": run.hypothesis,
                "status": run.status,
                "git_sha": run.git_sha,
                "started_at": run.started_at,
                "ended_at": run.ended_at,
                "wall_sec": run.wall_sec,
                "cpu_sec": run.cpu_sec,
                "exit_code": "" if run.exit_code is None else run.exit_code,
                "is_frontier": run.is_frontier,
                "verdict_reason": run.verdict_reason,
                "baseline_metrics": json.dumps(run.baseline_metrics, sort_keys=True),
                "candidate_metrics": json.dumps(run.candidate_metrics, sort_keys=True),
                "artifact_dir": run.artifact_dir,
            }
        )
    return buffer.getvalue()
