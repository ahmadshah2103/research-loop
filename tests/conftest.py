"""Shared fakes for deterministic router and adapter tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import format_datetime

import httpx
import pytest

from research_loop.config.models import AppConfig, ProviderConfig, RouterConfig


class FakeClock:
    """Injectable clock + sleep that never waits on the real wall clock."""

    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.t = start
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += max(0.0, seconds)

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def http_date(self, offset: float = 0.0) -> str:
        when = datetime.fromtimestamp(self.t + offset, tz=UTC)
        return format_datetime(when, usegmt=True)


def gemini_success(text: str = "ok") -> dict:
    return {
        "candidates": [{"content": {"parts": [{"text": text}], "role": "model"}}],
        "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
    }


def openai_success(text: str = "ok", model: str = "gpt-test") -> dict:
    return {
        "id": "chatcmpl-test",
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
    }


def gemini_quota_body(*, daily: bool = False, retry_delay: str | None = "12s") -> dict:
    quota_id = (
        "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
        if daily
        else "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"
    )
    details: list[dict] = [
        {
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaId": quota_id}],
        }
    ]
    if retry_delay:
        details.append(
            {
                "@type": "type.googleapis.com/google.rpc.RetryInfo",
                "retryDelay": retry_delay,
            }
        )
    return {
        "error": {
            "code": 429,
            "message": "Resource has been exhausted (e.g. check quota).",
            "status": "RESOURCE_EXHAUSTED",
            "details": details,
        }
    }


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(autouse=True)
def isolate_local_secrets(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests from reading or writing the developer's real API-key store."""
    config_dir = tmp_path_factory.mktemp("rl-config")
    data_dir = tmp_path_factory.mktemp("rl-data")
    monkeypatch.setenv("RESEARCH_LOOP_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("RESEARCH_LOOP_SECRETS_PATH", str(config_dir / "secrets.json"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_dir.parent))
    monkeypatch.setenv("XDG_DATA_HOME", str(data_dir))
    monkeypatch.setenv("RESEARCH_LOOP_PROJECTS_DIR", str(data_dir / "projects"))


def make_config(
    *,
    gemini_keys: list[str] | None = None,
    openai_keys: list[str] | None = None,
    gemini_rpm: int | None = 10,
    gemini_rpd: int | None = 100,
    openai_rpm: int | None = 10,
    openai_rpd: int | None = 100,
    rpd_reset: str = "utc_midnight",
    default_cooldown: float = 30.0,
    transient_cooldown: float = 5.0,
) -> AppConfig:
    providers: list[ProviderConfig] = []
    if gemini_keys is not None:
        providers.append(
            ProviderConfig(
                name="gemini",
                type="gemini",
                api_keys=gemini_keys,
                model="gemini-test",
                priority=0,
                rpm=gemini_rpm,
                rpd=gemini_rpd,
                rpd_reset=rpd_reset,  # type: ignore[arg-type]
            )
        )
    if openai_keys is not None:
        providers.append(
            ProviderConfig(
                name="openai_compatible",
                type="openai_compatible",
                api_keys=openai_keys,
                model="gpt-test",
                priority=1,
                base_url="https://example.test/v1",
                rpm=openai_rpm,
                rpd=openai_rpd,
                rpd_reset=rpd_reset,  # type: ignore[arg-type]
            )
        )
    return AppConfig(
        providers=providers,
        router=RouterConfig(
            default_cooldown_seconds=default_cooldown,
            transient_cooldown_seconds=transient_cooldown,
        ),
    )


def mock_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))
