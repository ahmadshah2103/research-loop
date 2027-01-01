"""Checkpoint schema for state.json."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from research_loop.state.models import FrontierHistory

VALID_STAGES = ("idle", "target", "explore", "falsify", "prior_art", "compress")


def _now_iso() -> str:
    return datetime.now(tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class Checkpoint:
    cycle_number: int = 0
    current_stage: str = "idle"
    dry_cycles: int = 0
    daily_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    active_tension_id: str | None = None
    last_updated: str = field(default_factory=_now_iso)
    metadata: dict[str, Any] = field(default_factory=dict)
    frontier_history: list[dict[str, Any]] = field(default_factory=list)
    consecutive_same_frontier: int = 0

    def __post_init__(self) -> None:
        if self.current_stage not in VALID_STAGES:
            raise ValueError(
                f"current_stage must be one of {VALID_STAGES}, got {self.current_stage!r}"
            )
        if self.cycle_number < 0:
            raise ValueError("cycle_number must be >= 0")
        if self.dry_cycles < 0:
            raise ValueError("dry_cycles must be >= 0")
        if self.consecutive_same_frontier < 0:
            raise ValueError("consecutive_same_frontier must be >= 0")
        history = FrontierHistory.from_raw(
            self.frontier_history,
            consecutive_same_frontier=self.consecutive_same_frontier,
        )
        self.frontier_history = history.to_list()
        if self.consecutive_same_frontier == 0 and history.consecutive_same_frontier:
            self.consecutive_same_frontier = history.consecutive_same_frontier

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle_number": self.cycle_number,
            "current_stage": self.current_stage,
            "dry_cycles": self.dry_cycles,
            "daily_counts": self.daily_counts,
            "active_tension_id": self.active_tension_id,
            "last_updated": self.last_updated,
            "metadata": self.metadata,
            "frontier_history": list(self.frontier_history),
            "consecutive_same_frontier": self.consecutive_same_frontier,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Checkpoint:
        daily = data.get("daily_counts") or {}
        normalized: dict[str, dict[str, int]] = {}
        for day, counts in daily.items():
            if isinstance(counts, dict):
                normalized[str(day)] = {
                    "calls": int(counts.get("calls", 0)),
                    "cycles": int(counts.get("cycles", 0)),
                }
        return cls(
            cycle_number=int(data.get("cycle_number", 0)),
            current_stage=str(data.get("current_stage") or "idle"),
            dry_cycles=int(data.get("dry_cycles", 0)),
            daily_counts=normalized,
            active_tension_id=data.get("active_tension_id"),
            last_updated=str(data.get("last_updated") or _now_iso()),
            metadata=dict(data.get("metadata") or {}),
            frontier_history=list(data.get("frontier_history") or []),
            consecutive_same_frontier=int(data.get("consecutive_same_frontier") or 0),
        )

    def touch(self) -> None:
        self.last_updated = _now_iso()

    def bump_daily(self, *, calls: int = 0, cycles: int = 0, day: str | None = None) -> None:
        key = day or datetime.now(tz=UTC).strftime("%Y-%m-%d")
        bucket = self.daily_counts.setdefault(key, {"calls": 0, "cycles": 0})
        bucket["calls"] = int(bucket.get("calls", 0)) + calls
        bucket["cycles"] = int(bucket.get("cycles", 0)) + cycles
