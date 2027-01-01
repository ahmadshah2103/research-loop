"""Gemini and OpenAI-compatible adapter HTTP behaviour."""

from __future__ import annotations

import json

import httpx
import pytest

from research_loop.router.adapters.gemini import GeminiAdapter
from research_loop.router.adapters.openai_compat import OpenAICompatibleAdapter
from research_loop.router.errors import AuthError, RateLimitError, TransientError
from research_loop.router.types import LLMRequest, Message
from tests.conftest import FakeClock, gemini_quota_body, gemini_success, mock_client, openai_success

SECRET = "gemini-secret-key-aaaa"


def test_gemini_success_sends_system_json_mode_and_masks_key() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(200, json=gemini_success("hello"))

    adapter = GeminiAdapter(model="gemini-test", client=mock_client(handler))
    response = adapter.complete(
        LLMRequest(
            messages=[Message(role="user", content="ping")],
            system="be terse",
            temperature=0.2,
            max_tokens=32,
            json_mode=True,
        ),
        SECRET,
    )
    assert response.text == "hello"
    assert SECRET not in response.key_id
    assert "generateContent" in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == SECRET
    assert captured["body"]["systemInstruction"]["parts"][0]["text"] == "be terse"
    assert captured["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert captured["body"]["generationConfig"]["maxOutputTokens"] == 32


def test_gemini_429_retry_after_seconds_and_daily_quota() -> None:
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "17"},
            json=gemini_quota_body(daily=True, retry_delay=None),
        )

    adapter = GeminiAdapter(client=mock_client(handler), clock_fn=clock.time)
    with pytest.raises(RateLimitError) as excinfo:
        adapter.complete(LLMRequest(prompt="x"), SECRET)
    err = excinfo.value
    assert err.retry_after == 17.0
    assert err.quota_kind == "rpd"
    assert SECRET not in str(err)


def test_gemini_429_http_date_and_retry_delay_body() -> None:
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": clock.http_date(33)},
            json=gemini_quota_body(daily=False, retry_delay="8s"),
        )

    adapter = GeminiAdapter(client=mock_client(handler), clock_fn=clock.time)
    with pytest.raises(RateLimitError) as excinfo:
        adapter.complete(LLMRequest(prompt="x"), SECRET)
    assert excinfo.value.quota_kind == "rpm"
    assert excinfo.value.retry_after is not None
    assert abs(excinfo.value.retry_after - 33) < 1.0


def test_gemini_auth_and_transient_errors() -> None:
    def handler_401(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "API key not valid"}})

    adapter = GeminiAdapter(client=mock_client(handler_401))
    with pytest.raises(AuthError) as excinfo:
        adapter.complete(LLMRequest(prompt="x"), SECRET)
    assert SECRET not in str(excinfo.value)

    def handler_503(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "unavailable"}})

    adapter = GeminiAdapter(client=mock_client(handler_503))
    with pytest.raises(TransientError):
        adapter.complete(LLMRequest(prompt="x"), SECRET)


def test_openai_compatible_headers_json_mode_and_rate_limit_headers() -> None:
    captured: dict = {}
    secret = "sk-openai-secret-bbbb"

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = {k.lower(): v for k, v in request.headers.items()}
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(200, json=openai_success("world"))

    adapter = OpenAICompatibleAdapter(
        base_url="https://example.test/v1",
        extra_headers={"X-Title": "research-loop"},
        client=mock_client(handler),
    )
    response = adapter.complete(
        LLMRequest(prompt="hi", system="sys", json_mode=True, max_tokens=16, temperature=0.1),
        secret,
    )
    assert response.text == "world"
    assert captured["url"].endswith("/chat/completions")
    assert captured["headers"]["authorization"] == f"Bearer {secret}"
    assert captured["headers"]["x-title"] == "research-loop"
    assert captured["body"]["response_format"] == {"type": "json_object"}
    assert captured["body"]["messages"][0]["role"] == "system"


def test_openai_429_uses_reset_headers_when_retry_after_missing() -> None:
    clock = FakeClock()
    secret = "sk-openai-secret-bbbb"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={
                "x-ratelimit-reset-requests": "2m0s",
                "x-ratelimit-reset-tokens": "10s",
            },
            json={"error": {"message": "Rate limit reached for requests per minute"}},
        )

    adapter = OpenAICompatibleAdapter(
        base_url="https://example.test/v1",
        client=mock_client(handler),
        clock_fn=clock.time,
    )
    with pytest.raises(RateLimitError) as excinfo:
        adapter.complete(LLMRequest(prompt="x"), secret)
    assert excinfo.value.retry_after == 120.0
    assert excinfo.value.quota_kind == "rpm"
    assert secret not in str(excinfo.value)


def test_openai_401_and_500() -> None:
    secret = "sk-openai-secret-bbbb"

    def handler_403(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "invalid api key"}})

    adapter = OpenAICompatibleAdapter(
        base_url="https://example.test/v1", client=mock_client(handler_403)
    )
    with pytest.raises(AuthError):
        adapter.complete(LLMRequest(prompt="x"), secret)

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, headers={"Retry-After": "4"}, text="boom")

    adapter = OpenAICompatibleAdapter(
        base_url="https://example.test/v1", client=mock_client(handler_500)
    )
    with pytest.raises(TransientError) as excinfo:
        adapter.complete(LLMRequest(prompt="x"), secret)
    assert excinfo.value.retry_after == 4.0
