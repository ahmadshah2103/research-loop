"""Per-key quota tracking: RPM sliding window, RPD, cooldown, disable."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from research_loop.config.models import RpdReset
from research_loop.config.secrets import mask_secret
from research_loop.router.headers import rpd_date_key, rpd_reset_after

RPM_WINDOW_SECONDS = 60.0
DAY_SECONDS = 86_400.0


@dataclass
class KeyState:
    provider_name: str
    key_index: int
    secret: str
    rpm: int | None = None
    rpd: int | None = None
    rpd_reset: RpdReset = "utc_midnight"
    disabled: bool = False
    cooldown_until: float = 0.0
    rpm_timestamps: deque[float] = field(default_factory=deque)
    rpd_timestamps: deque[float] = field(default_factory=deque)
    daily_count: int = 0
    daily_date: str | None = None
    consecutive_transient: int = 0

    @property
    def key_id(self) -> str:
        return f"{self.provider_name}:{self.key_index}:{mask_secret(self.secret)}"

    def __repr__(self) -> str:
        return (
            f"KeyState(provider={self.provider_name!r}, index={self.key_index}, "
            f"key={mask_secret(self.secret)!r}, disabled={self.disabled}, "
            f"cooldown_until={self.cooldown_until})"
        )

    def prune(self, now: float) -> None:
        cutoff = now - RPM_WINDOW_SECONDS
        while self.rpm_timestamps and self.rpm_timestamps[0] <= cutoff:
            self.rpm_timestamps.popleft()
        if self.rpd_reset == "rolling_24h":
            day_cutoff = now - DAY_SECONDS
            while self.rpd_timestamps and self.rpd_timestamps[0] <= day_cutoff:
                self.rpd_timestamps.popleft()
            self.daily_count = len(self.rpd_timestamps)
        else:
            today = rpd_date_key(now, self.rpd_reset)
            if self.daily_date != today:
                self.daily_date = today
                self.daily_count = 0

    def record_attempt(self, now: float) -> None:
        self.prune(now)
        self.rpm_timestamps.append(now)
        if self.rpd_reset == "rolling_24h":
            self.rpd_timestamps.append(now)
            self.daily_count = len(self.rpd_timestamps)
        else:
            self.daily_date = rpd_date_key(now, self.rpd_reset)
            self.daily_count += 1

    def rpm_count(self, now: float) -> int:
        self.prune(now)
        return len(self.rpm_timestamps)

    def rpd_count(self, now: float) -> int:
        self.prune(now)
        return self.daily_count

    def is_eligible(self, now: float) -> bool:
        if self.disabled:
            return False
        if self.cooldown_until > now:
            return False
        self.prune(now)
        if self.rpm is not None and len(self.rpm_timestamps) >= self.rpm:
            return False
        if self.rpd is not None and self.daily_count >= self.rpd:
            return False
        return True

    def next_eligible_at(self, now: float) -> float | None:
        """Earliest time this key can be used, or None if permanently disabled."""
        if self.disabled:
            return None
        self.prune(now)
        eligible = now
        if self.cooldown_until > eligible:
            eligible = self.cooldown_until
        if self.rpm is not None and len(self.rpm_timestamps) >= self.rpm:
            rpm_ready = self.rpm_timestamps[0] + RPM_WINDOW_SECONDS
            if rpm_ready > eligible:
                eligible = rpm_ready
        if self.rpd is not None and self.daily_count >= self.rpd:
            if self.rpd_reset == "rolling_24h":
                rpd_ready = (
                    self.rpd_timestamps[0] + DAY_SECONDS if self.rpd_timestamps else now
                )
            else:
                rpd_ready = rpd_reset_after(now, self.rpd_reset)
            # If cooldown already extends past reset, keep the later time.
            if rpd_ready > eligible:
                eligible = rpd_ready
        return eligible

    def mark_cooldown(self, until: float) -> None:
        if until > self.cooldown_until:
            self.cooldown_until = until

    def disable(self) -> None:
        self.disabled = True

    def export_quota_state(self) -> dict[str, object]:
        """Serialize cooldown / RPD / disabled flags. Never includes the raw secret."""
        return {
            "disabled": self.disabled,
            "cooldown_until": self.cooldown_until,
            "daily_count": self.daily_count,
            "daily_date": self.daily_date,
            "rpd_timestamps": list(self.rpd_timestamps),
        }

    def import_quota_state(self, data: dict[str, object]) -> None:
        self.disabled = bool(data.get("disabled", False))
        self.cooldown_until = float(data.get("cooldown_until") or 0.0)
        self.daily_count = int(data.get("daily_count") or 0)
        daily_date = data.get("daily_date")
        self.daily_date = str(daily_date) if daily_date else None
        raw_stamps = data.get("rpd_timestamps") or []
        stamps: list[float] = []
        if isinstance(raw_stamps, list):
            stamps = [float(ts) for ts in raw_stamps]
        self.rpd_timestamps = deque(stamps)
