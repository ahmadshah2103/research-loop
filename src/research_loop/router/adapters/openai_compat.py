"""OpenAI-compatible chat completions adapter over httpx."""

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
from research_loop.router.headers import classify_quota_kind, openai_retry_after
from research_loop.router.types import LLMRequest, LLMResponse

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"


class OpenAICompatibleAdapter:
    """Chat Completions client for OpenAI, OpenRouter, Groq, Cerebras, Ollama, etc."""

    def __init__(
        self,
        *,
        name: str = "openai_compatible",
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        extra_headers: dict[str, str] | None = None,
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
        clock_fn: Any = None,
    ) -> None:
        self.name = name
        self.model = model or DEFAULT_MODEL
        self.base_url = base_url.rstrip("/")
        self.extra_headers = dict(extra_headers or {})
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
        url = f"{self.base_url}/chat/completions"
        payload = self._build_payload(request, model=model)
        headers = {str(k): str(v) for k, v in self.extra_headers.items()}
        headers["Content-Type"] = "application/json"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        secrets = [api_key] if api_key else []
        try:
            response = self._http().post(
                url, json=payload, headers=headers, timeout=self.timeout_seconds
            )
        except httpx.HTTPError as exc:
            raise_for_transport(exc, provider=self.name, secrets=secrets)

        now = self._now()
        body = json_body(response)
        header_map = {k: v for k, v in response.headers.items()}
        if response.status_code == 200:
            return self._parse_success(response, body, model=model, api_key=api_key)

        message = error_message(response, body)
        retry_after = openai_retry_after(header_map, now=now)
        quota_kind = classify_quota_kind(message, body, header_map)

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

    def _build_payload(self, request: LLMRequest, *, model: str) -> dict[str, Any]:
        messages: list[dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for message in request.resolved_messages():
            messages.append({"role": message.role, "content": message.content})
        payload: dict[str, Any] = {"model": model, "messages": messages}
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}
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
                secrets=[api_key] if api_key else [],
            )
        text = _extract_text(body)
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else None
        used_model = str(body.get("model") or model)
        return LLMResponse(
            text=text,
            model=used_model,
            provider=self.name,
            key_id=mask_secret(api_key),
            usage=usage,
            raw=body,
        )


def _extract_text(body: dict[str, Any]) -> str:
    choices = body.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if content is None:
        return ""
    if isinstance(content, list):
        chunks = []
        for part in content:
            if isinstance(part, dict) and part.get("text"):
                chunks.append(str(part["text"]))
            elif isinstance(part, str):
                chunks.append(part)
        return "".join(chunks)
    return str(content)
