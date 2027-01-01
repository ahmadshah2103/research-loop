"""Key-pool rotation, failover, refill sleep, and auth isolation."""

from __future__ import annotations

import threading

import httpx
import pytest

from research_loop.router import (
    AllKeysDisabledError,
    KeyPoolRouter,
    LLMRequest,
    NoKeysConfiguredError,
    RouterStoppedError,
    WaitTimeoutError,
)
from research_loop.router.headers import pacific_midnight_after, utc_midnight_after
from tests.conftest import (
    FakeClock,
    gemini_quota_body,
    gemini_success,
    make_config,
    mock_client,
    openai_success,
)

GEMINI_A = "gemini-key-aaaa1111"
GEMINI_B = "gemini-key-bbbb2222"
OPENAI_A = "openai-key-cccc3333"
OPENAI_B = "openai-key-dddd4444"


def _gemini_handler(behaviors: dict[str, list]) -> tuple:
    """behaviors maps api key -> list of response factories or dicts."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers.get("x-goog-api-key", "")
        calls.append(key)
        queue = behaviors[key]
        item = queue.pop(0)
        if callable(item):
            return item(request)
        status, payload, headers = item
        return httpx.Response(status, json=payload, headers=headers or {})

    return handler, calls


def _openai_handler(behaviors: dict[str, list]) -> tuple:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        key = auth.removeprefix("Bearer ").strip()
        calls.append(key)
        queue = behaviors[key]
        item = queue.pop(0)
        status, payload, headers = item
        return httpx.Response(status, json=payload, headers=headers or {})

    return handler, calls


def test_no_keys_configured_raises() -> None:
    router = KeyPoolRouter(make_config(gemini_keys=[], openai_keys=[]))
    with pytest.raises(NoKeysConfiguredError):
        router.complete(LLMRequest(prompt="hi"))


def test_rotates_keys_within_provider_on_429(clock: FakeClock) -> None:
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [(429, gemini_quota_body(daily=False), {"Retry-After": "20"})],
            GEMINI_B: [(200, gemini_success("from-b"), None)],
        }
    )
    config = make_config(gemini_keys=[GEMINI_A, GEMINI_B], gemini_rpm=None, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "from-b"
    assert calls == [GEMINI_A, GEMINI_B]
    assert clock.sleeps == []
    assert GEMINI_A not in response.key_id


def test_failover_from_gemini_to_openai_compatible(clock: FakeClock) -> None:
    g_handler, g_calls = _gemini_handler(
        {
            GEMINI_A: [(429, gemini_quota_body(daily=False), {"Retry-After": "15"})],
            GEMINI_B: [(429, gemini_quota_body(daily=False), {"Retry-After": "15"})],
        }
    )
    o_handler, o_calls = _openai_handler(
        {OPENAI_A: [(200, openai_success("fallback"), None)]}
    )
    config = make_config(
        gemini_keys=[GEMINI_A, GEMINI_B],
        openai_keys=[OPENAI_A],
        gemini_rpm=None,
        gemini_rpd=None,
        openai_rpm=None,
        openai_rpd=None,
    )
    router = KeyPoolRouter(
        config,
        clients={
            "gemini": mock_client(g_handler),
            "openai_compatible": mock_client(o_handler),
        },
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "fallback"
    assert response.provider == "openai_compatible"
    assert g_calls == [GEMINI_A, GEMINI_B]
    assert o_calls == [OPENAI_A]
    assert clock.sleeps == []


def test_401_isolates_bad_key_without_crashing_pool(clock: FakeClock) -> None:
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [(401, {"error": {"message": "API key not valid"}}, None)],
            GEMINI_B: [(200, gemini_success("healthy"), None)],
        }
    )
    config = make_config(gemini_keys=[GEMINI_A, GEMINI_B], gemini_rpm=None, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "healthy"
    snap = {row["key_id"]: row for row in router.snapshot()}
    disabled = [row for row in snap.values() if row["disabled"]]
    assert len(disabled) == 1
    # Second call must skip the revoked key.
    handler2, calls2 = _gemini_handler(
        {GEMINI_B: [(200, gemini_success("again"), None)], GEMINI_A: []}
    )
    router._adapters["gemini"]._client = mock_client(handler2)  # type: ignore[attr-defined]
    again = router.complete(LLMRequest(prompt="discover"))
    assert again.text == "again"
    assert calls2 == [GEMINI_B]
    assert calls[0] == GEMINI_A


def test_403_then_all_keys_disabled_raises(clock: FakeClock) -> None:
    handler, _calls = _gemini_handler(
        {
            GEMINI_A: [(403, {"error": {"message": "forbidden"}}, None)],
            GEMINI_B: [(401, {"error": {"message": "invalid"}}, None)],
        }
    )
    config = make_config(gemini_keys=[GEMINI_A, GEMINI_B], gemini_rpm=None, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    with pytest.raises(AllKeysDisabledError, match="permanently disabled"):
        router.complete(LLMRequest(prompt="discover"))
    assert clock.sleeps == []


def test_5xx_transient_switches_key(clock: FakeClock) -> None:
    unavailable = (503, {"error": {"message": "unavailable"}}, {"Retry-After": "3"})
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [unavailable, unavailable, unavailable],
            GEMINI_B: [(200, gemini_success("recovered"), None)],
        }
    )
    config = make_config(gemini_keys=[GEMINI_A, GEMINI_B], gemini_rpm=None, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        jitter_fn=lambda delay: delay,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "recovered"
    assert calls == [GEMINI_A, GEMINI_A, GEMINI_A, GEMINI_B]


def test_all_keys_daily_quota_sleeps_until_utc_midnight(clock: FakeClock) -> None:
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [
                (429, gemini_quota_body(daily=True, retry_delay=None), None),
                (200, gemini_success("next-day"), None),
            ],
        }
    )
    config = make_config(
        gemini_keys=[GEMINI_A],
        gemini_rpm=None,
        gemini_rpd=10,
        rpd_reset="utc_midnight",
    )
    waits: list[tuple[float, float]] = []
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        on_wait=lambda delay, target: waits.append((delay, target)),
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "next-day"
    assert len(clock.sleeps) == 1
    expected = utc_midnight_after(1_700_000_000.0) - 1_700_000_000.0
    assert clock.sleeps[0] == pytest.approx(expected)
    assert waits and waits[0][1] == pytest.approx(utc_midnight_after(1_700_000_000.0))
    assert calls == [GEMINI_A, GEMINI_A]


def test_earliest_refill_mixed_rpm_cooldown_rpd(clock: FakeClock) -> None:
    """Sleep math uses the earliest of RPM window expiry, cooldown, and RPD reset."""
    config = make_config(
        gemini_keys=[GEMINI_A, GEMINI_B],
        openai_keys=[OPENAI_A],
        gemini_rpm=1,
        gemini_rpd=100,
        openai_rpm=10,
        openai_rpd=1,
        rpd_reset="utc_midnight",
    )
    # No HTTP — inspect pool state directly after synthetic accounting.
    router = KeyPoolRouter(
        config,
        clients={
            "gemini": mock_client(lambda r: httpx.Response(500)),
            "openai_compatible": mock_client(lambda r: httpx.Response(500)),
        },
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    now = clock.time()
    key_a, key_b, key_c = router._keys
    # Key A: RPM exhausted at t=now (window frees at now+60)
    key_a.record_attempt(now)
    # Key B: cooling down until now+90
    key_b.mark_cooldown(now + 90)
    # Key C: RPD exhausted, resets at next UTC midnight (>> 90s)
    key_c.record_attempt(now)
    assert key_c.daily_count >= 1
    assert not key_a.is_eligible(now)
    assert not key_b.is_eligible(now)
    assert not key_c.is_eligible(now)

    target = router.earliest_refill_at(now)
    assert target == pytest.approx(now + 60)

    router._wait_for_refill()
    assert clock.sleeps == [pytest.approx(60)]
    assert key_a.is_eligible(clock.time())
    assert not key_b.is_eligible(clock.time())
    assert not key_c.is_eligible(clock.time())


def test_rolling_24h_rpd_refill(clock: FakeClock) -> None:
    config = make_config(
        gemini_keys=[GEMINI_A],
        gemini_rpm=None,
        gemini_rpd=1,
        rpd_reset="rolling_24h",
    )
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(lambda r: httpx.Response(500))},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    key = router._keys[0]
    key.record_attempt(clock.time())
    assert not key.is_eligible(clock.time())
    target = router.earliest_refill_at()
    assert target == pytest.approx(clock.time() + 86_400)
    router._wait_for_refill()
    assert clock.sleeps[0] == pytest.approx(86_400)
    assert key.is_eligible(clock.time())


def test_max_wait_and_stop_event(clock: FakeClock) -> None:
    config = make_config(gemini_keys=[GEMINI_A], gemini_rpm=1, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(lambda r: httpx.Response(500))},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        max_wait_seconds=10,
    )
    router._keys[0].record_attempt(clock.time())
    with pytest.raises(WaitTimeoutError):
        router._wait_for_refill()

    stop = threading.Event()
    stop.set()
    router2 = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(lambda r: httpx.Response(500))},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        stop_event=stop,
    )
    with pytest.raises(RouterStoppedError):
        router2.complete(LLMRequest(prompt="x"))


def test_retry_after_http_date_cooldown_then_sleep(clock: FakeClock) -> None:
    retry_at = clock.http_date(25)
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [
                (429, gemini_quota_body(daily=False, retry_delay=None), {"Retry-After": retry_at}),
                (200, gemini_success("after-wait"), None),
            ]
        }
    )
    config = make_config(gemini_keys=[GEMINI_A], gemini_rpm=None, gemini_rpd=None)
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "after-wait"
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] == pytest.approx(25, abs=1.0)
    assert calls == [GEMINI_A, GEMINI_A]


def test_openai_keys_rotate_on_429(clock: FakeClock) -> None:
    handler, calls = _openai_handler(
        {
            OPENAI_A: [
                (
                    429,
                    {"error": {"message": "Rate limit exceeded"}},
                    {"Retry-After": "11", "x-ratelimit-reset-requests": "11s"},
                )
            ],
            OPENAI_B: [(200, openai_success("second-key"), None)],
        }
    )
    config = make_config(
        openai_keys=[OPENAI_A, OPENAI_B],
        openai_rpm=None,
        openai_rpd=None,
    )
    router = KeyPoolRouter(
        config,
        clients={"openai_compatible": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "second-key"
    assert calls == [OPENAI_A, OPENAI_B]


def test_gemini_pacific_midnight_rpd_sleep(clock: FakeClock) -> None:
    handler, calls = _gemini_handler(
        {
            GEMINI_A: [
                (429, gemini_quota_body(daily=True, retry_delay=None), None),
                (200, gemini_success("after-pacific-reset"), None),
            ],
        }
    )
    config = make_config(
        gemini_keys=[GEMINI_A],
        gemini_rpm=None,
        gemini_rpd=10,
        rpd_reset="pacific_midnight",
    )
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    response = router.complete(LLMRequest(prompt="discover"))
    assert response.text == "after-pacific-reset"
    expected = pacific_midnight_after(1_700_000_000.0) - 1_700_000_000.0
    utc_wait = utc_midnight_after(1_700_000_000.0) - 1_700_000_000.0
    assert clock.sleeps == [pytest.approx(expected)]
    assert expected != utc_wait
    assert calls == [GEMINI_A, GEMINI_A]


def test_router_state_round_trip_without_secret_leak(
    clock: FakeClock, tmp_path
) -> None:
    persist = tmp_path / "router_state.json"
    handler, _calls = _gemini_handler(
        {
            GEMINI_A: [(401, {"error": {"message": "API key not valid"}}, None)],
            GEMINI_B: [(429, gemini_quota_body(daily=False), {"Retry-After": "25"})],
        }
    )
    config = make_config(
        gemini_keys=[GEMINI_A, GEMINI_B],
        gemini_rpm=None,
        gemini_rpd=50,
        rpd_reset="pacific_midnight",
    )
    router = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(handler)},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        persist_path=persist,
        max_wait_seconds=1,
    )
    with pytest.raises(WaitTimeoutError):
        router.complete(LLMRequest(prompt="discover"))

    exported = router.export_state()
    blob = persist.read_text(encoding="utf-8")
    assert GEMINI_A not in blob
    assert GEMINI_B not in blob
    assert GEMINI_A not in str(exported)
    assert GEMINI_B not in str(exported)
    assert all(GEMINI_A not in key_id and GEMINI_B not in key_id for key_id in exported["keys"])

    disabled = [row for row in exported["keys"].values() if row["disabled"]]
    assert len(disabled) == 1
    cooled = [
        row for row in exported["keys"].values() if row["cooldown_until"] > clock.time()
    ]
    assert cooled
    assert any(row["daily_count"] >= 1 for row in exported["keys"].values())
    assert any(row["daily_date"] for row in exported["keys"].values())

    restored = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(lambda r: httpx.Response(500))},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
        persist_path=persist,
    )
    snap = restored.snapshot()
    assert sum(1 for row in snap if row["disabled"]) == 1
    assert any(row["rpd_count"] >= 1 for row in snap)
    assert any(row["cooldown_until"] > clock.time() for row in snap)

    fresh = KeyPoolRouter(
        config,
        clients={"gemini": mock_client(lambda r: httpx.Response(500))},
        clock_fn=clock.time,
        sleep_fn=clock.sleep,
    )
    fresh.import_state(exported)
    assert sum(1 for row in fresh.snapshot() if row["disabled"]) == 1
    fresh.save_state(tmp_path / "copy.json")
    copied = (tmp_path / "copy.json").read_text(encoding="utf-8")
    assert GEMINI_A not in copied
    assert GEMINI_B not in copied
