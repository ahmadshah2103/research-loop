"""Typed errors raised by adapters and the key-pool router."""

from __future__ import annotations

from research_loop.config.secrets import mask_secret, redact_secrets


class RouterError(Exception):
    """Base error for routing and provider failures."""


class NoKeysConfiguredError(RouterError):
    """Raised when the router has no usable API keys."""


class AllKeysDisabledError(RouterError):
    """Raised when every configured key is permanently disabled (auth failure)."""


class WaitTimeoutError(RouterError):
    """Raised when waiting for refill would exceed max_wait_seconds."""


class RouterStoppedError(RouterError):
    """Raised when a stop event is set while waiting for refill."""


class ProviderError(RouterError):
    """Non-retryable provider failure."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        provider: str | None = None,
        secrets: list[str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.provider = provider
        safe = redact_secrets(message, secrets)
        super().__init__(safe)


class AuthError(ProviderError):
    """401/403 — key is invalid, revoked, or unauthorized."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        provider: str | None = None,
        key_id: str | None = None,
        secrets: list[str] | None = None,
    ) -> None:
        self.key_id = key_id or mask_secret("")
        super().__init__(
            message, status_code=status_code, provider=provider, secrets=secrets
        )


class RateLimitError(ProviderError):
    """429 or quota exhaustion. *quota_kind* is rpm, rpd, or unknown."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        quota_kind: str = "unknown",
        status_code: int = 429,
        provider: str | None = None,
        secrets: list[str] | None = None,
    ) -> None:
        self.retry_after = retry_after
        self.quota_kind = quota_kind
        super().__init__(
            message, status_code=status_code, provider=provider, secrets=secrets
        )


class TransientError(ProviderError):
    """Retryable 5xx, timeout, or network failure."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        status_code: int | None = None,
        provider: str | None = None,
        secrets: list[str] | None = None,
    ) -> None:
        self.retry_after = retry_after
        super().__init__(
            message, status_code=status_code, provider=provider, secrets=secrets
        )
