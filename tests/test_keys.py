"""Provider key validation stays offline in unit tests and never echoes secrets."""

from __future__ import annotations

import json

import httpx

from research_loop.keys import validate_provider_keys
from tests.conftest import mock_client
from tests.test_api import ApiHarness


def test_validate_gemini_key_accepts_200_and_masks_secret() -> None:
    secret = "gemini-secret-key-validate-9999"

    def handler(request: httpx.Request) -> httpx.Response:
        assert secret not in str(request.url)
        assert request.headers.get("x-goog-api-key") == secret
        return httpx.Response(200, json={"models": []})

    report = validate_provider_keys("gemini", [secret], client=mock_client(handler))
    dumped = json.dumps(report)
    assert report["ok"] is True
    assert secret not in dumped
    assert report["results"][0]["masked_preview"]


def test_validate_openai_key_rejects_401() -> None:
    secret = "sk-openai-secret-key-0000"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == f"Bearer {secret}"
        return httpx.Response(401, json={"error": {"message": "invalid"}})

    report = validate_provider_keys("openai_compat", [secret], client=mock_client(handler))
    assert report["ok"] is False
    assert secret not in json.dumps(report)
    assert "401" in (report["error"] or "")
    assert "rejected" in (report["error"] or "")


def test_health_alias_validate_and_doctor_endpoints(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "research_loop.api.server.validate_provider_keys",
        lambda provider, keys: {
            "ok": True,
            "provider": provider,
            "checked": len(keys),
            "results": [{"ok": True, "masked_preview": "gem...9999"}],
            "error": None,
        },
    )
    harness = ApiHarness(tmp_path)
    try:
        status, payload, _ = harness.request("GET", "/health")
        assert status == 200
        assert payload["status"] == "ok"
        assert payload["version"] == "0.10.0"

        secret = "gemini-secret-key-api-validate"
        status, payload, _ = harness.request(
            "POST",
            "/api/v1/keys/validate",
            {"provider": "gemini", "api_keys": [secret]},
        )
        assert status == 200
        assert payload["ok"] is True
        assert secret not in json.dumps(payload)

        status, payload, _ = harness.request("GET", "/api/v1/doctor")
        assert status == 200
        assert "checks" in payload
        assert secret not in json.dumps(payload)
    finally:
        harness.close()
