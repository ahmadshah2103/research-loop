"""Retry-After and rate-limit header parsing."""

from __future__ import annotations

from research_loop.router.headers import (
    classify_quota_kind,
    gemini_retry_after_and_quota,
    openai_retry_after,
    parse_reset_header,
    parse_retry_after,
    utc_midnight_after,
)
from tests.conftest import FakeClock, gemini_quota_body


def test_parse_retry_after_delta_seconds() -> None:
    assert parse_retry_after("56", now=100.0) == 56.0
    assert parse_retry_after("1.5", now=100.0) == 1.5


def test_parse_retry_after_http_date() -> None:
    clock = FakeClock(start=1_700_000_000.0)
    header = clock.http_date(offset=42)
    delay = parse_retry_after(header, now=clock.time())
    assert delay is not None
    assert abs(delay - 42) < 1.0


def test_parse_reset_duration_and_unix_timestamp() -> None:
    now = 1_700_000_000.0
    assert parse_reset_header("1s", now=now) == 1.0
    assert parse_reset_header("6m0s", now=now) == 360.0
    assert parse_reset_header("2m59.56s", now=now) == 179.56
    delay = parse_reset_header(str(now + 25), now=now)
    assert delay == 25.0


def test_openai_retry_after_prefers_retry_after_then_reset_headers() -> None:
    now = 1_700_000_000.0
    headers = {
        "Retry-After": "9",
        "x-ratelimit-reset-requests": "1s",
        "x-ratelimit-reset-tokens": "6m0s",
    }
    assert openai_retry_after(headers, now=now) == 9.0
    headers_no_retry = {
        "x-ratelimit-reset-requests": "1s",
        "x-ratelimit-reset-tokens": "6m0s",
    }
    assert openai_retry_after(headers_no_retry, now=now) == 360.0
    assert openai_retry_after({"retry-after-ms": "1500"}, now=now) == 1.5


def test_gemini_quota_classification_daily_vs_minute() -> None:
    retry, kind = gemini_retry_after_and_quota(gemini_quota_body(daily=False))
    assert kind == "rpm"
    assert retry == 12.0
    retry, kind = gemini_retry_after_and_quota(gemini_quota_body(daily=True, retry_delay=None))
    assert kind == "rpd"
    assert retry is None
    assert classify_quota_kind("You exceeded your daily quota") == "rpd"


def test_utc_midnight_after_is_next_day() -> None:
    # 2023-11-14 22:13:20 UTC
    now = 1_700_000_000.0
    nxt = utc_midnight_after(now)
    assert nxt > now
    assert nxt - now < 86_400
