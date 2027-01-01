"""Parse Retry-After, rate-limit reset headers, and quota error bodies."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from zoneinfo import ZoneInfo

_DURATION_RE = re.compile(
    r"^(?:(?P<hours>\d+(?:\.\d+)?)h)?"
    r"(?:(?P<minutes>\d+(?:\.\d+)?)m)?"
    r"(?:(?P<seconds>\d+(?:\.\d+)?)s)?$",
    re.IGNORECASE,
)
_RETRY_DELAY_RE = re.compile(r"^(?P<seconds>\d+(?:\.\d+)?)s$", re.IGNORECASE)

_DAILY_HINTS = (
    "perday",
    "per_day",
    "requests per day",
    "request per day",
    "daily quota",
    "quota per day",
    "rpd",
    "generaterequestsperday",
)
_MINUTE_HINTS = (
    "perminute",
    "per_minute",
    "requests per minute",
    "request per minute",
    "rpm",
    "generaterequestsperminute",
)


def parse_retry_after(value: str | None, *, now: float) -> float | None:
    """Parse a Retry-After header as delta-seconds from *now*.

    Accepts integer/float seconds or an HTTP-date. Returns None if unparseable.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        seconds = float(text)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    delay = when.timestamp() - now
    return max(0.0, delay)


def parse_reset_header(value: str | None, *, now: float) -> float | None:
    """Parse x-ratelimit-reset-* values: duration (1s, 6m0s), unix ts, or HTTP-date."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    duration = _parse_duration(text)
    if duration is not None:
        return duration
    try:
        numeric = float(text)
    except ValueError:
        numeric = None
    if numeric is not None:
        # Millisecond unix timestamps first, then second-resolution unix timestamps.
        if numeric > 1_000_000_000_000:
            return max(0.0, (numeric / 1000.0) - now)
        if numeric > 1_000_000_000:
            return max(0.0, numeric - now)
        return max(0.0, numeric)
    return parse_retry_after(text, now=now)


def parse_retry_delay(value: str | None) -> float | None:
    """Parse Google RetryInfo.retryDelay values such as '34s' or '1.5s'."""
    if not value:
        return None
    match = _RETRY_DELAY_RE.match(value.strip())
    if not match:
        return _parse_duration(value.strip())
    return float(match.group("seconds"))


def classify_quota_kind(*parts: Any) -> str:
    """Return 'rpd', 'rpm', or 'unknown' from error text / quota identifiers."""
    blob = " ".join(_flatten(parts)).lower()
    if any(hint in blob for hint in _DAILY_HINTS):
        return "rpd"
    if any(hint in blob for hint in _MINUTE_HINTS):
        return "rpm"
    return "unknown"


def gemini_retry_after_and_quota(body: dict[str, Any] | None) -> tuple[float | None, str]:
    """Extract retry delay and quota kind from a Gemini error JSON body."""
    if not body:
        return None, "unknown"
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None, classify_quota_kind(body)
    details = error.get("details") or []
    retry_after: float | None = None
    quota_bits: list[Any] = [error.get("message"), error.get("status")]
    if isinstance(details, list):
        for detail in details:
            if not isinstance(detail, dict):
                continue
            dtype = str(detail.get("@type", ""))
            if "RetryInfo" in dtype:
                retry_after = parse_retry_delay(str(detail.get("retryDelay") or ""))
            if "QuotaFailure" in dtype:
                quota_bits.append(detail)
                for violation in detail.get("violations") or []:
                    quota_bits.append(violation)
    kind = classify_quota_kind(*quota_bits)
    return retry_after, kind


def openai_retry_after(
    headers: dict[str, str],
    *,
    now: float,
) -> float | None:
    """Prefer retry-after-ms, then Retry-After, then x-ratelimit-reset-* headers."""
    lowered = {k.lower(): v for k, v in headers.items()}
    ms = lowered.get("retry-after-ms")
    if ms:
        try:
            return max(0.0, float(ms) / 1000.0)
        except ValueError:
            pass
    retry = parse_retry_after(lowered.get("retry-after"), now=now)
    resets: list[float] = []
    for key, value in lowered.items():
        if key.startswith("x-ratelimit-reset"):
            parsed = parse_reset_header(value, now=now)
            if parsed is not None:
                resets.append(parsed)
    candidates = [c for c in [retry, *resets] if c is not None]
    if not candidates:
        return None
    # If Retry-After is present, honor it; otherwise use the longest reset window
    # so we do not retry before both request and token limits recover.
    if retry is not None:
        return retry
    return max(candidates)


def _parse_duration(text: str) -> float | None:
    if not text:
        return None
    # Bare integer handled by callers; duration must include a unit.
    if not re.search(r"[hmsHMS]", text):
        return None
    match = _DURATION_RE.match(text.replace(" ", ""))
    if not match or not any(match.group(g) for g in ("hours", "minutes", "seconds")):
        return None
    hours = float(match.group("hours") or 0)
    minutes = float(match.group("minutes") or 0)
    seconds = float(match.group("seconds") or 0)
    return hours * 3600 + minutes * 60 + seconds


def _flatten(parts: Any) -> list[str]:
    out: list[str] = []
    if parts is None:
        return out
    if isinstance(parts, (list, tuple)):
        for item in parts:
            out.extend(_flatten(item))
        return out
    if isinstance(parts, dict):
        for key, value in parts.items():
            out.append(str(key))
            out.extend(_flatten(value))
        return out
    out.append(str(parts))
    return out


PACIFIC_TZ = ZoneInfo("America/Los_Angeles")


def utc_midnight_after(now: float) -> float:
    """Unix timestamp of the next UTC midnight after the current UTC calendar day."""
    dt = datetime.fromtimestamp(now, tz=UTC)
    midnight = datetime(dt.year, dt.month, dt.day, tzinfo=UTC)
    return midnight.timestamp() + 86_400


def pacific_midnight_after(now: float) -> float:
    """Unix timestamp of the next America/Los_Angeles midnight after *now*.

    Uses the Pacific calendar date so DST transitions (23h / 25h days) stay correct.
    """
    dt = datetime.fromtimestamp(now, tz=PACIFIC_TZ)
    next_day = dt.date() + timedelta(days=1)
    midnight = datetime(next_day.year, next_day.month, next_day.day, tzinfo=PACIFIC_TZ)
    return midnight.timestamp()


def rpd_reset_after(now: float, mode: str) -> float:
    """Next daily-quota reset timestamp for a calendar-based RPD mode."""
    if mode == "pacific_midnight":
        return pacific_midnight_after(now)
    return utc_midnight_after(now)


def utc_date_key(now: float) -> str:
    return datetime.fromtimestamp(now, tz=UTC).strftime("%Y-%m-%d")


def pacific_date_key(now: float) -> str:
    return datetime.fromtimestamp(now, tz=PACIFIC_TZ).strftime("%Y-%m-%d")


def rpd_date_key(now: float, mode: str) -> str:
    if mode == "pacific_midnight":
        return pacific_date_key(now)
    return utc_date_key(now)
