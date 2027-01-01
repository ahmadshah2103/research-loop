"""Validate provider API keys without writing them to logs or responses."""

from __future__ import annotations

from typing import Any

import httpx

from research_loop.config.keystore import normalize_provider
from research_loop.config.secrets import mask_secret, redact_secrets
from research_loop.security import SecurityError

GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
OPENAI_MODELS_URL = "https://api.openai.com/v1/models"
VALIDATE_TIMEOUT_SECONDS = 12.0

# Tests may replace this with a fake that never touches the network.
KEY_VALIDATOR = None


def validate_provider_keys(
    provider: str,
    api_keys: list[str],
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Return a masked validation report for one or more keys."""
    name = normalize_provider(provider)
    cleaned = [str(item).strip() for item in api_keys if str(item).strip()]
    if not cleaned:
        raise ValueError("api_keys must include at least one key")
    validator = KEY_VALIDATOR or _validate_one
    results = [validator(name, key, client=client) for key in cleaned]
    ok = all(item.get("ok") for item in results)
    first_error = next((item.get("error") for item in results if not item.get("ok")), None)
    return {
        "ok": ok,
        "provider": name,
        "checked": len(results),
        "results": results,
        "error": None if ok else (first_error or "key validation failed"),
    }


def _validate_one(
    provider: str,
    api_key: str,
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    preview = mask_secret(api_key)
    try:
        if provider == "gemini":
            status = _probe(
                GEMINI_MODELS_URL,
                headers={"x-goog-api-key": api_key, "Accept": "application/json"},
                client=client,
            )
        elif provider in {"openai", "openai_compatible", "groq"}:
            status = _probe(
                OPENAI_MODELS_URL,
                headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
                client=client,
            )
        elif provider == "context_dev":
            return {
                "ok": True,
                "masked_preview": preview,
                "detail": "Context.dev keys are stored without a live probe.",
            }
        else:
            raise SecurityError("provider name is invalid")
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "masked_preview": preview,
            "error": redact_secrets(f"could not reach {provider}: {exc}", [api_key]),
        }

    if status == 200:
        return {"ok": True, "masked_preview": preview, "detail": f"{provider} accepted the key"}
    if status in {400, 401, 403}:
        return {
            "ok": False,
            "masked_preview": preview,
            "error": f"{provider} rejected the key ({status})",
        }
    if status == 429:
        # Auth succeeded far enough to hit quota; treat as usable.
        return {
            "ok": True,
            "masked_preview": preview,
            "detail": f"{provider} accepted the key (rate limited)",
        }
    return {
        "ok": False,
        "masked_preview": preview,
        "error": f"{provider} returned HTTP {status} while checking the key",
    }


def _probe(url: str, *, headers: dict[str, str], client: httpx.Client | None) -> int:
    owns = client is None
    http = client or httpx.Client(timeout=VALIDATE_TIMEOUT_SECONDS)
    try:
        response = http.get(url, headers=headers)
        return int(response.status_code)
    finally:
        if owns:
            http.close()
