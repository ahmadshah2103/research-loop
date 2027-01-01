"""Gemini adapter using the Generative Language REST API over httpx."""

from __future__ import annotations

from typing import Any

import httpx

from research_loop.config.secrets import mask_secret
from research_loop.router.adapters.base import (
    error_message,
    json_body,
    raise_for_transport,
    unexpected_status,
)
from research_loop.router.errors import AuthError, RateLimitError, TransientError
from research_loop.router.headers import (
    gemini_retry_after_and_quota,
    parse_retry_after,
)
from research_loop.router.types import LLMRequest, LLMResponse

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class GeminiAdapter:
    """Native Gemini generateContent client."""

    def __init__(
        self,
        *,
        name: str = "gemini",
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
        clock_fn: Any = None,
    ) -> None:
        self.name = name
        self.model = model or DEFAULT_MODEL
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._client = client
        self._owns_client = client is None
        self._clock_fn = clock_fn

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def complete(self, request: LLMRequest, api_key: str) -> LLMResponse:
        model = request.model or self.model
        url = f"{self.base_url}/models/{model}:generateContent"
        payload = self._build_payload(request)
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        secrets = [api_key]
        try:
            response = self._http().post(
                url, json=payload, headers=headers, timeout=self.timeout_seconds
            )
        except httpx.HTTPError as exc:
            raise_for_transport(exc, provider=self.name, secrets=secrets)

        now = self._now()
        body = json_body(response)
        if response.status_code == 200:
            return self._parse_success(response, body, model=model, api_key=api_key)

        message = error_message(response, body)
        retry_header = parse_retry_after(response.headers.get("Retry-After"), now=now)
        body_retry, quota_kind = gemini_retry_after_and_quota(body)
        retry_after = retry_header if retry_header is not None else body_retry

        if response.status_code in {401, 403}:
            raise AuthError(
                f"{self.name} auth failed ({response.status_code}) "
                f"for key {mask_secret(api_key)}: {message}",
                status_code=response.status_code,
                provider=self.name,
                key_id=mask_secret(api_key),
                secrets=secrets,
            )
        if response.status_code == 429:
            raise RateLimitError(
                f"{self.name} rate limited ({quota_kind}) "
                f"for key {mask_secret(api_key)}: {message}",
                retry_after=retry_after,
                quota_kind=quota_kind,
                provider=self.name,
                secrets=secrets,
            )
        if response.status_code >= 500:
            raise TransientError(
                f"{self.name} transient error {response.status_code} "
                f"for key {mask_secret(api_key)}: {message}",
                retry_after=retry_after,
                status_code=response.status_code,
                provider=self.name,
                secrets=secrets,
            )
        unexpected_status(response, provider=self.name, secrets=secrets)
        raise AssertionError("unreachable")

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client()
        return self._client

    def _now(self) -> float:
        if self._clock_fn is not None:
            return float(self._clock_fn())
        import time

        return time.time()

    def _build_payload(self, request: LLMRequest) -> dict[str, Any]:
        messages = request.resolved_messages()
        system = request.system
        contents: list[dict[str, Any]] = []
        for message in messages:
            role = message.role.lower()
            if role == "system":
                system = message.content if system is None else f"{system}\n{message.content}"
                continue
            gemini_role = "model" if role in {"assistant", "model"} else "user"
            contents.append({"role": gemini_role, "parts": [{"text": message.content}]})
        if not contents:
            contents.append({"role": "user", "parts": [{"text": ""}]})
        payload: dict[str, Any] = {"contents": contents}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        generation: dict[str, Any] = {}
        if request.temperature is not None:
            generation["temperature"] = request.temperature
        if request.max_tokens is not None:
            generation["maxOutputTokens"] = request.max_tokens
        if request.json_mode:
            generation["responseMimeType"] = "application/json"
        if generation:
            payload["generationConfig"] = generation
        return payload

    def _parse_success(
        self,
        response: httpx.Response,
        body: dict[str, Any] | None,
        *,
        model: str,
        api_key: str,
    ) -> LLMResponse:
        if not body:
            raise TransientError(
                f"{self.name} returned non-JSON success body",
                status_code=response.status_code,
                provider=self.name,
                secrets=[api_key],
            )
        text = _extract_text(body)
        usage = body.get("usageMetadata") if isinstance(body.get("usageMetadata"), dict) else None
        return LLMResponse(
            text=text,
            model=model,
            provider=self.name,
            key_id=mask_secret(api_key),
            usage=usage,
            raw=body,
        )


def _extract_text(body: dict[str, Any]) -> str:
    candidates = body.get("candidates") or []
    if not candidates:
        return ""
    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    chunks: list[str] = []
    for part in parts:
        if isinstance(part, dict) and part.get("text"):
            chunks.append(str(part["text"]))
    return "".join(chunks)
