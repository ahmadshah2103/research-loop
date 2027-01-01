"""Frontier-thread tracking models persisted in state.json."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FrontierThread:
    """One cycle's targeted sub-question / tension cluster."""

    key: str
    label: str
    cycle: int = 0
    tension_id: str | None = None
    frontier_tag: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "cycle": self.cycle,
            "tension_id": self.tension_id,
            "frontier_tag": self.frontier_tag,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | str) -> FrontierThread:
        if isinstance(data, str):
            text = data.strip()
            return cls(key=text or "theme:unknown", label=text or "unknown")
        if not isinstance(data, dict):
            return cls(key="theme:unknown", label="unknown")
        key = str(data.get("key") or data.get("label") or "theme:unknown").strip()
        label = str(data.get("label") or key).strip() or key
        tension_id = data.get("tension_id")
        frontier_tag = data.get("frontier_tag")
        return cls(
            key=key or "theme:unknown",
            label=label,
            cycle=int(data.get("cycle") or 0),
            tension_id=str(tension_id).strip() if tension_id else None,
            frontier_tag=str(frontier_tag).strip() if frontier_tag else None,
        )


@dataclass
class FrontierHistory:
    """Recent frontier threads plus the consecutive count on the current thread."""

    threads: list[FrontierThread] = field(default_factory=list)
    consecutive_same_frontier: int = 0
    current_key: str | None = None

    def to_list(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.threads]

    @classmethod
    def from_raw(
        cls,
        raw: object,
        *,
        consecutive_same_frontier: int = 0,
        current_key: str | None = None,
    ) -> FrontierHistory:
        threads: list[FrontierThread] = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, (dict, str)):
                    threads.append(FrontierThread.from_dict(item))
        consecutive = max(0, int(consecutive_same_frontier or 0))
        key = current_key or (threads[-1].key if threads else None)
        if consecutive == 0 and threads:
            consecutive = _trailing_run(threads)
        return cls(
            threads=threads[-12:],
            consecutive_same_frontier=consecutive,
            current_key=key,
        )

    def record(self, thread: FrontierThread, *, keep: int = 12) -> None:
        if self.current_key and thread.key == self.current_key:
            self.consecutive_same_frontier += 1
        else:
            self.consecutive_same_frontier = 1
        self.current_key = thread.key
        self.threads.append(thread)
        if len(self.threads) > keep:
            self.threads = self.threads[-keep:]

    def recent_labels(self, *, limit: int = 6) -> list[str]:
        labels: list[str] = []
        seen: set[str] = set()
        for item in reversed(self.threads):
            text = item.label.strip() or item.key
            if text in seen:
                continue
            seen.add(text)
            labels.append(text)
            if len(labels) >= limit:
                break
        return list(reversed(labels))

    def should_rotate(self, max_consecutive: int) -> bool:
        threshold = max(1, int(max_consecutive))
        return self.consecutive_same_frontier >= threshold


def _trailing_run(threads: list[FrontierThread]) -> int:
    if not threads:
        return 0
    key = threads[-1].key
    count = 0
    for item in reversed(threads):
        if item.key != key:
            break
        count += 1
    return count
