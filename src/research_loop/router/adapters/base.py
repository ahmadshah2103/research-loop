"""Shared HTTP helpers for provider adapters."""

from __future__ import annotations

import json
from typing import Any

import httpx

from research_loop.config.secrets import redact_secrets
from research_loop.router.errors import ProviderError, TransientError


def json_body(response: httpx.Response) -> dict[str, Any] | None:
    try:
        data = response.json()
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def error_message(response: httpx.Response, body: dict[str, Any] | None) -> str:
    if body:
        error = body.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str):
            return error
        if body.get("message"):
            return str(body["message"])
    text = (response.text or "").strip()
    if text:
        return text[:500]
    return f"HTTP {response.status_code}"


def raise_for_transport(exc: Exception, *, provider: str, secrets: list[str]) -> None:
    raise TransientError(
        redact_secrets(f"{provider} transport error: {exc}", secrets),
        provider=provider,
        secrets=secrets,
    ) from exc


def unexpected_status(
    response: httpx.Response,
    *,
    provider: str,
    secrets: list[str],
) -> None:
    body = json_body(response)
    message = error_message(response, body)
    raise ProviderError(
        f"{provider} request failed ({response.status_code}): {message}",
        status_code=response.status_code,
        provider=provider,
        secrets=secrets,
    )
