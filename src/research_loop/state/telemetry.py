"""Per-project telemetry persisted atomically as telemetry.json."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from research_loop.config.secrets import redact_secrets
from research_loop.state.atomic import atomic_write_text

VALID_STATUSES = ("idle", "running", "paused", "stopped", "errored", "completed")
TELEMETRY_FILENAME = "telemetry.json"
_MAX_SEARCHES = 500
_MAX_BLOCKERS = 32
_TRANSIENT_BLOCKER_MARKERS = (
    "http 429",
    "http 503",
    "http 502",
    "http 504",
    "transient error",
    "cooldown",
    "retry in",
    "retrying or cooling down",
    "rate-limited",
    "rate limited",
    "quota refill",
    "waiting for key refill",
    "unavailable",
)


def _now_iso() -> str:
    return datetime.now(tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_usage(usage: dict[str, Any] | None) -> tuple[int, int]:
    """Return (prompt_tokens, completion_tokens) from Gemini or OpenAI usage payloads."""
    if not isinstance(usage, dict):
        return 0, 0
    prompt = (
        usage.get("prompt_tokens")
        or usage.get("promptTokenCount")
        or usage.get("input_tokens")
        or 0
    )
    completion = (
        usage.get("completion_tokens")
        or usage.get("candidatesTokenCount")
        or usage.get("output_tokens")
        or 0
    )
    try:
        return max(0, int(prompt)), max(0, int(completion))
    except (TypeError, ValueError):
        return 0, 0


@dataclass
class Telemetry:
    status: str = "idle"
    current_cycle: int = 0
    current_stage: str = "idle"
    elapsed_seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_requests: int = 0
    failed_requests: int = 0
    last_error: str | None = None
    blockers: list[str] = field(default_factory=list)
    searches: list[dict[str, Any]] = field(default_factory=list)
    started_at: str | None = None
    run_started_monotonic: float | None = None
    updated_at: str = field(default_factory=_now_iso)

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUSES:
            raise ValueError(f"status must be one of {VALID_STATUSES}, got {self.status!r}")
        self.current_cycle = max(0, int(self.current_cycle))
        self.elapsed_seconds = max(0.0, float(self.elapsed_seconds))
        self.prompt_tokens = max(0, int(self.prompt_tokens))
        self.completion_tokens = max(0, int(self.completion_tokens))
        self.total_requests = max(0, int(self.total_requests))
        self.failed_requests = max(0, int(self.failed_requests))
        self.blockers = [str(item) for item in self.blockers if str(item).strip()][:_MAX_BLOCKERS]
        self.searches = [dict(item) for item in self.searches if isinstance(item, dict)][-_MAX_SEARCHES:]

    @property
    def tokens_burned(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def error_rate(self) -> float:
        if self.total_requests <= 0:
            return 0.0
        return round(self.failed_requests / self.total_requests, 4)

    def live_elapsed_seconds(self) -> float:
        extra = 0.0
        if self.status == "running" and self.run_started_monotonic is not None:
            extra = max(0.0, time.monotonic() - self.run_started_monotonic)
        return round(self.elapsed_seconds + extra, 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "current_cycle": self.current_cycle,
            "current_stage": self.current_stage,
            "elapsed_seconds": self.live_elapsed_seconds(),
            "tokens_burned": self.tokens_burned,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_requests": self.total_requests,
            "failed_requests": self.failed_requests,
            "error_rate": self.error_rate,
            "last_error": self.last_error,
            "blockers": list(self.blockers),
            "searches": list(self.searches),
            "started_at": self.started_at,
            "updated_at": self.updated_at,
        }

    def persisted_dict(self) -> dict[str, Any]:
        payload = self.to_dict()
        payload["elapsed_seconds"] = round(self.elapsed_seconds, 3)
        payload["run_started_monotonic"] = self.run_started_monotonic
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Telemetry:
        raw = data if isinstance(data, dict) else {}
        status = str(raw.get("status") or "idle")
        if status not in VALID_STATUSES:
            status = "idle"
        searches = raw.get("searches") or []
        blockers = raw.get("blockers") or []
        return cls(
            status=status,
            current_cycle=int(raw.get("current_cycle") or 0),
            current_stage=str(raw.get("current_stage") or "idle"),
            elapsed_seconds=float(raw.get("elapsed_seconds") or 0.0),
            prompt_tokens=int(raw.get("prompt_tokens") or 0),
            completion_tokens=int(raw.get("completion_tokens") or 0),
            total_requests=int(raw.get("total_requests") or 0),
            failed_requests=int(raw.get("failed_requests") or 0),
            last_error=(str(raw["last_error"]) if raw.get("last_error") else None),
            blockers=[str(item) for item in blockers] if isinstance(blockers, list) else [],
            searches=[dict(item) for item in searches] if isinstance(searches, list) else [],
            started_at=(str(raw["started_at"]) if raw.get("started_at") else None),
            run_started_monotonic=(
                float(raw["run_started_monotonic"])
                if raw.get("run_started_monotonic") is not None
                else None
            ),
            updated_at=str(raw.get("updated_at") or _now_iso()),
        )


class TelemetryStore:
    """Crash-safe telemetry.json reader/writer for one workspace."""

    def __init__(self, workspace: str | Path, *, secrets: list[str] | None = None) -> None:
        self.workspace = Path(workspace)
        self.path = self.workspace / TELEMETRY_FILENAME
        self.secrets = list(secrets or [])
        self._lock = threading.Lock()
        self.workspace.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.save(Telemetry())

    def load(self) -> Telemetry:
        with self._lock:
            return self._load_unlocked()

    def save(self, telemetry: Telemetry) -> Telemetry:
        with self._lock:
            return self._save_unlocked(telemetry)

    def update(self, **fields: Any) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            for key, value in fields.items():
                if not hasattr(telemetry, key):
                    raise AttributeError(f"Unknown telemetry field: {key}")
                setattr(telemetry, key, value)
            telemetry.__post_init__()
            return self._save_unlocked(telemetry)

    def mark_running(self, *, cycle: int, stage: str) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            if telemetry.started_at is None:
                telemetry.started_at = _now_iso()
            if telemetry.status != "running" or telemetry.run_started_monotonic is None:
                telemetry.run_started_monotonic = time.monotonic()
            telemetry.status = "running"
            telemetry.current_cycle = max(0, int(cycle))
            telemetry.current_stage = stage
            return self._save_unlocked(telemetry)

    def mark_stage(self, *, cycle: int, stage: str) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            self._accumulate_elapsed(telemetry)
            telemetry.current_cycle = max(0, int(cycle))
            telemetry.current_stage = stage
            if telemetry.status != "running":
                telemetry.status = "running"
                telemetry.run_started_monotonic = time.monotonic()
            return self._save_unlocked(telemetry)

    def mark_stopped(self, *, paused: bool = False, blocker: str | None = None) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            self._accumulate_elapsed(telemetry)
            telemetry.status = "paused" if paused else "stopped"
            telemetry.run_started_monotonic = None
            if blocker:
                self._add_blocker(telemetry, blocker)
            return self._save_unlocked(telemetry)

    def mark_completed(self) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            self._accumulate_elapsed(telemetry)
            telemetry.status = "completed"
            telemetry.current_stage = "idle"
            telemetry.run_started_monotonic = None
            return self._save_unlocked(telemetry)

    def mark_idle(self) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            self._accumulate_elapsed(telemetry)
            if telemetry.status == "running":
                telemetry.status = "idle"
            telemetry.current_stage = "idle"
            telemetry.run_started_monotonic = None
            return self._save_unlocked(telemetry)

    def mark_error(self, error: str, *, blocker: str | None = None) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            self._accumulate_elapsed(telemetry)
            telemetry.status = "errored"
            telemetry.run_started_monotonic = None
            telemetry.last_error = redact_secrets(str(error), self.secrets)[:1000]
            self._add_blocker(telemetry, blocker or telemetry.last_error or "error")
            return self._save_unlocked(telemetry)

    def record_llm_success(self, usage: dict[str, Any] | None) -> Telemetry:
        prompt, completion = normalize_usage(usage)
        with self._lock:
            telemetry = self._load_unlocked()
            telemetry.total_requests += 1
            telemetry.prompt_tokens += prompt
            telemetry.completion_tokens += completion
            return self._save_unlocked(telemetry)

    def record_llm_failure(self, error: str) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            telemetry.total_requests += 1
            telemetry.failed_requests += 1
            telemetry.last_error = redact_secrets(str(error), self.secrets)[:1000]
            return self._save_unlocked(telemetry)

    def record_provider_attempt(
        self,
        *,
        error: str | None = None,
        failed: bool = False,
        blocker: str | None = None,
    ) -> Telemetry:
        """Record a router attempt, retry, cooldown, or provider error in real time."""
        with self._lock:
            telemetry = self._load_unlocked()
            telemetry.total_requests += 1
            if failed or error:
                telemetry.failed_requests += 1
            if error:
                telemetry.last_error = redact_secrets(str(error), self.secrets)[:1000]
            if blocker:
                self._add_blocker(telemetry, blocker)
            return self._save_unlocked(telemetry)

    def record_provider_cooldown(self, message: str) -> Telemetry:
        """Surface an active provider cooldown or refill wait as a blocker."""
        with self._lock:
            telemetry = self._load_unlocked()
            text = redact_secrets(str(message).strip(), self.secrets)
            if text:
                telemetry.last_error = text[:1000]
                self._add_blocker(telemetry, text)
            return self._save_unlocked(telemetry)

    def record_search_block(self, cycle: int, block: dict[str, Any]) -> Telemetry:
        query = str(block.get("query") or "").strip()
        timestamp = _now_iso()
        results = block.get("results") or []
        rows: list[dict[str, Any]] = []
        if isinstance(results, list) and results:
            for item in results:
                if not isinstance(item, dict):
                    continue
                rows.append(
                    {
                        "cycle": int(cycle),
                        "query": query,
                        "provider": str(item.get("source") or block.get("provider") or ""),
                        "url": str(item.get("url") or ""),
                        "title": str(item.get("title") or ""),
                        "timestamp": timestamp,
                    }
                )
        else:
            rows.append(
                {
                    "cycle": int(cycle),
                    "query": query,
                    "provider": str(block.get("provider") or ""),
                    "url": "",
                    "title": "",
                    "timestamp": timestamp,
                }
            )
        with self._lock:
            telemetry = self._load_unlocked()
            telemetry.searches.extend(rows)
            telemetry.searches = telemetry.searches[-_MAX_SEARCHES:]
            return self._save_unlocked(telemetry)

    def add_blocker(self, blocker: str) -> Telemetry:
        with self._lock:
            telemetry = self._load_unlocked()
            self._add_blocker(telemetry, blocker)
            return self._save_unlocked(telemetry)

    def clear_transient_blockers(self) -> Telemetry:
        """Drop recovered HTTP 429/503 blockers after a clean cycle.

        Lifetime ``failed_requests`` and ``error_rate`` stay intact so telemetry
        history remains accurate after the active blocker list is cleaned.
        """
        with self._lock:
            telemetry = self._load_unlocked()
            telemetry.blockers = [
                item for item in telemetry.blockers if not is_transient_blocker(item)
            ]
            if telemetry.last_error and is_transient_blocker(telemetry.last_error):
                telemetry.last_error = None
            return self._save_unlocked(telemetry)

    def _load_unlocked(self) -> Telemetry:
        if not self.path.exists():
            return Telemetry()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return Telemetry()
        if not isinstance(raw, dict):
            return Telemetry()
        return Telemetry.from_dict(raw)

    def _save_unlocked(self, telemetry: Telemetry) -> Telemetry:
        telemetry.updated_at = _now_iso()
        payload = json.dumps(telemetry.persisted_dict(), indent=2, sort_keys=True) + "\n"
        atomic_write_text(self.path, payload)
        return telemetry

    def _accumulate_elapsed(self, telemetry: Telemetry) -> None:
        if telemetry.run_started_monotonic is not None:
            telemetry.elapsed_seconds += max(0.0, time.monotonic() - telemetry.run_started_monotonic)
            telemetry.run_started_monotonic = (
                time.monotonic() if telemetry.status == "running" else None
            )

    def _add_blocker(self, telemetry: Telemetry, blocker: str) -> None:
        text = redact_secrets(str(blocker).strip(), self.secrets)
        if not text:
            return
        if text not in telemetry.blockers:
            telemetry.blockers.append(text)
        telemetry.blockers = telemetry.blockers[-_MAX_BLOCKERS:]


def is_transient_blocker(text: str) -> bool:
    """Return True when *text* describes a recoverable provider/search blip."""
    lowered = (text or "").strip().lower()
    if not lowered:
        return False
    return any(marker in lowered for marker in _TRANSIENT_BLOCKER_MARKERS)
