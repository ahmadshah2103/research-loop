"""Experiment spec and immutable run records."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

MetricDirection = Literal["higher", "lower"]
ExperimentStatus = Literal[
    "frontier",
    "passed",
    "falsified",
    "error",
    "timeout",
    "blocked_approval",
]

VALID_DIRECTIONS = {"higher", "lower"}
VALID_STATUSES = {
    "frontier",
    "passed",
    "falsified",
    "error",
    "timeout",
    "blocked_approval",
}


def _as_float(value: Any, *, field_name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a number") from exc
    if number != number:  # NaN
        raise ValueError(f"{field_name} must be a finite number")
    return number


@dataclass
class MetricSpec:
    name: str
    direction: MetricDirection
    threshold: float | None = None

    def __post_init__(self) -> None:
        self.name = str(self.name or "").strip()
        if not self.name:
            raise ValueError("metric name is required")
        direction = str(self.direction or "").strip().lower()
        if direction not in VALID_DIRECTIONS:
            raise ValueError('metric direction must be "higher" or "lower"')
        self.direction = direction  # type: ignore[assignment]
        if self.threshold is not None:
            self.threshold = _as_float(self.threshold, field_name=f"{self.name}.threshold")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": self.name, "direction": self.direction}
        if self.threshold is not None:
            payload["threshold"] = self.threshold
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any] | MetricSpec) -> MetricSpec:
        if isinstance(data, MetricSpec):
            return data
        if not isinstance(data, dict):
            raise ValueError("metric spec must be an object")
        threshold = data.get("threshold")
        return cls(
            name=str(data.get("name") or ""),
            direction=str(data.get("direction") or ""),  # type: ignore[arg-type]
            threshold=None if threshold is None or threshold == "" else float(threshold),
        )


@dataclass
class ExperimentSpec:
    id: str
    hypothesis: str
    target_dir: str
    baseline_cmd: str
    candidate_cmd: str
    metrics: list[MetricSpec]
    timeout_sec: int = 120
    max_memory_mb: int = 2048
    seed: int = 42

    def __post_init__(self) -> None:
        self.id = str(self.id or "").strip()
        if not self.id:
            raise ValueError("experiment spec id is required")
        self.hypothesis = str(self.hypothesis or "").strip()
        if not self.hypothesis:
            raise ValueError("hypothesis is required")
        self.target_dir = str(self.target_dir or "").strip()
        if not self.target_dir:
            raise ValueError("target_dir is required")
        self.baseline_cmd = str(self.baseline_cmd or "").strip()
        self.candidate_cmd = str(self.candidate_cmd or "").strip()
        if not self.baseline_cmd or not self.candidate_cmd:
            raise ValueError("baseline_cmd and candidate_cmd are required")
        self.metrics = [MetricSpec.from_dict(item) for item in self.metrics]
        if not self.metrics:
            raise ValueError("at least one metric is required")
        names = [item.name for item in self.metrics]
        if len(set(names)) != len(names):
            raise ValueError("metric names must be unique")
        self.timeout_sec = int(self.timeout_sec)
        if self.timeout_sec < 1:
            raise ValueError("timeout_sec must be >= 1")
        self.max_memory_mb = int(self.max_memory_mb)
        if self.max_memory_mb < 16:
            raise ValueError("max_memory_mb must be >= 16")
        self.seed = int(self.seed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "hypothesis": self.hypothesis,
            "target_dir": self.target_dir,
            "baseline_cmd": self.baseline_cmd,
            "candidate_cmd": self.candidate_cmd,
            "metrics": [item.to_dict() for item in self.metrics],
            "timeout_sec": self.timeout_sec,
            "max_memory_mb": self.max_memory_mb,
            "seed": self.seed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | ExperimentSpec) -> ExperimentSpec:
        if isinstance(data, ExperimentSpec):
            return data
        if not isinstance(data, dict):
            raise ValueError("experiment spec must be an object")
        raw_metrics = data.get("metrics") or []
        if not isinstance(raw_metrics, list):
            raise ValueError("metrics must be a list")
        return cls(
            id=str(data.get("id") or ""),
            hypothesis=str(data.get("hypothesis") or ""),
            target_dir=str(data.get("target_dir") or ""),
            baseline_cmd=str(data.get("baseline_cmd") or ""),
            candidate_cmd=str(data.get("candidate_cmd") or ""),
            metrics=[MetricSpec.from_dict(item) for item in raw_metrics],
            timeout_sec=int(data.get("timeout_sec") or 120),
            max_memory_mb=int(data.get("max_memory_mb") or 2048),
            seed=int(data.get("seed") if data.get("seed") is not None else 42),
        )


@dataclass
class ExperimentRun:
    run_id: str
    spec_id: str
    hypothesis: str
    status: ExperimentStatus
    git_sha: str
    started_at: str
    ended_at: str
    wall_sec: float
    cpu_sec: float
    exit_code: int | None
    baseline_metrics: dict[str, float] = field(default_factory=dict)
    candidate_metrics: dict[str, float] = field(default_factory=dict)
    is_frontier: bool = False
    verdict_reason: str = ""
    hardware_meta: dict[str, Any] = field(default_factory=dict)
    artifact_dir: str = ""

    def __post_init__(self) -> None:
        status = str(self.status or "").strip()
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid experiment status {status!r}")
        self.status = status  # type: ignore[assignment]
        self.baseline_metrics = {
            str(key): float(value) for key, value in dict(self.baseline_metrics or {}).items()
        }
        self.candidate_metrics = {
            str(key): float(value) for key, value in dict(self.candidate_metrics or {}).items()
        }
        self.hardware_meta = dict(self.hardware_meta or {})
        self.is_frontier = bool(self.is_frontier)
        self.wall_sec = float(self.wall_sec or 0.0)
        self.cpu_sec = float(self.cpu_sec or 0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "spec_id": self.spec_id,
            "hypothesis": self.hypothesis,
            "status": self.status,
            "git_sha": self.git_sha,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "wall_sec": self.wall_sec,
            "cpu_sec": self.cpu_sec,
            "exit_code": self.exit_code,
            "baseline_metrics": dict(self.baseline_metrics),
            "candidate_metrics": dict(self.candidate_metrics),
            "is_frontier": self.is_frontier,
            "verdict_reason": self.verdict_reason,
            "hardware_meta": dict(self.hardware_meta),
            "artifact_dir": self.artifact_dir,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | ExperimentRun) -> ExperimentRun:
        if isinstance(data, ExperimentRun):
            return data
        if not isinstance(data, dict):
            raise ValueError("experiment run must be an object")
        exit_code = data.get("exit_code")
        return cls(
            run_id=str(data.get("run_id") or ""),
            spec_id=str(data.get("spec_id") or ""),
            hypothesis=str(data.get("hypothesis") or ""),
            status=str(data.get("status") or "error"),  # type: ignore[arg-type]
            git_sha=str(data.get("git_sha") or ""),
            started_at=str(data.get("started_at") or ""),
            ended_at=str(data.get("ended_at") or ""),
            wall_sec=float(data.get("wall_sec") or 0.0),
            cpu_sec=float(data.get("cpu_sec") or 0.0),
            exit_code=None if exit_code is None or exit_code == "" else int(exit_code),
            baseline_metrics=dict(data.get("baseline_metrics") or {}),
            candidate_metrics=dict(data.get("candidate_metrics") or {}),
            is_frontier=bool(data.get("is_frontier")),
            verdict_reason=str(data.get("verdict_reason") or ""),
            hardware_meta=dict(data.get("hardware_meta") or {}),
            artifact_dir=str(data.get("artifact_dir") or ""),
        )


def load_spec_file(path: str | Path) -> ExperimentSpec:
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"experiment spec {target} not found")
    text = target.read_text(encoding="utf-8")
    suffix = target.suffix.lower()
    if suffix in {".yaml", ".yml"}:
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("experiment spec file must contain an object")
    return ExperimentSpec.from_dict(data)
