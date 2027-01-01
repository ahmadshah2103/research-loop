"""Multi-key, multi-provider LLM router with earliest-refill sleep."""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from research_loop.config.models import AppConfig, ProviderConfig
from research_loop.config.secrets import redact_secrets
from research_loop.router.adapters.gemini import DEFAULT_MODEL as GEMINI_DEFAULT_MODEL
from research_loop.router.adapters.gemini import GeminiAdapter
from research_loop.router.adapters.openai_compat import OpenAICompatibleAdapter
from research_loop.router.errors import (
    AllKeysDisabledError,
    AuthError,
    NoKeysConfiguredError,
    ProviderError,
    RateLimitError,
    RouterStoppedError,
    TransientError,
    WaitTimeoutError,
)
from research_loop.router.headers import rpd_reset_after
from research_loop.router.pool import KeyState
from research_loop.router.types import LLMRequest, LLMResponse, ProviderAdapter
from research_loop.state.atomic import atomic_write_text

logger = logging.getLogger(__name__)

ClockFn = Callable[[], float]
SleepFn = Callable[[float], None]
WaitCallback = Callable[[float, float], None]
JitterFn = Callable[[float], float]


class KeyPoolRouter:
    """Rotate keys within a provider, then fall back by provider priority."""

    def __init__(
        self,
        config: AppConfig,
        *,
        adapters: dict[str, ProviderAdapter] | None = None,
        clients: dict[str, httpx.Client] | None = None,
        clock_fn: ClockFn | None = None,
        sleep_fn: SleepFn | None = None,
        stop_event: threading.Event | None = None,
        on_wait: WaitCallback | None = None,
        max_wait_seconds: float | None = None,
        persist_path: str | Path | None = None,
        jitter_fn: JitterFn | None = None,
        random_fn: Callable[[], float] | None = None,
        telemetry: Any | None = None,
    ) -> None:
        self.config = config
        self.clock_fn: ClockFn = clock_fn or time.time
        self.sleep_fn: SleepFn = sleep_fn or time.sleep
        self.jitter_fn = jitter_fn
        self.random_fn = random_fn
        self.stop_event = stop_event
        self.on_wait = on_wait
        self._retry_key: KeyState | None = None
        self.max_wait_seconds = (
            max_wait_seconds
            if max_wait_seconds is not None
            else config.router.max_wait_seconds
        )
        self._secrets = config.all_secrets()
        self._providers = [p for p in config.sorted_providers() if p.api_keys]
        self._keys: list[KeyState] = []
        self._adapters: dict[str, ProviderAdapter] = {}
        self._rr_index: dict[str, int] = {}
        self._clients = clients or {}
        self.persist_path = Path(persist_path) if persist_path is not None else None
        self.telemetry = telemetry
        self._build_pool(adapters or {})
        if self.persist_path is not None and self.persist_path.is_file():
            self.load_state(self.persist_path)

    def close(self) -> None:
        for adapter in self._adapters.values():
            close = getattr(adapter, "close", None)
            if callable(close):
                close()

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Send *request*, rotating keys and sleeping until refill as needed."""
        if not self._keys:
            raise NoKeysConfiguredError("No API keys configured for any provider")
        while True:
            self._raise_if_stopped()
            if self._all_disabled():
                raise AllKeysDisabledError(
                    "All API keys are permanently disabled (auth failures)"
                )
            key = self._pick_retry_or_eligible()
            if key is None:
                self._wait_for_refill()
                continue
            adapter = self._adapters[key.provider_name]
            now = self.clock_fn()
            key.record_attempt(now)
            self._persist_if_configured()
            try:
                response = adapter.complete(request, key.secret)
            except AuthError as exc:
                logger.warning(
                    "Disabling key %s after auth error: %s",
                    key.key_id,
                    redact_secrets(str(exc), self._secrets),
                )
                self._record_provider_failure(
                    exc,
                    blocker=f"auth failure on {key.provider_name} key {key.key_id}",
                )
                key.disable()
                self._retry_key = None
                self._persist_if_configured()
                continue
            except RateLimitError as exc:
                self._apply_rate_limit(key, exc)
                cooldown = self._cooldown_remaining(key)
                status = exc.status_code or 429
                self._record_provider_failure(
                    exc,
                    blocker=(
                        f"HTTP {status} cooldown on {key.provider_name} "
                        f"({exc.quota_kind}): retry in {cooldown:.0f}s"
                    ),
                )
                self._retry_key = None
                self._persist_if_configured()
                logger.info(
                    "Key %s rate-limited (%s); switching. retry_after=%s",
                    key.key_id,
                    exc.quota_kind,
                    exc.retry_after,
                )
                continue
            except TransientError as exc:
                status = exc.status_code or 503
                self._record_provider_failure(
                    exc,
                    blocker=(
                        f"HTTP {status} transient error on {key.provider_name}; "
                        f"retrying or cooling down"
                    ),
                )
                self._handle_transient(key, exc)
                continue
            except ProviderError as exc:
                self._record_provider_failure(exc, count_request=False)
                raise
            key.consecutive_transient = 0
            self._retry_key = None
            response.key_id = key.key_id
            self._persist_if_configured()
            return response

    def earliest_refill_at(self, now: float | None = None) -> float | None:
        """Earliest timestamp any non-disabled key becomes eligible, or None."""
        ts = self.clock_fn() if now is None else now
        times: list[float] = []
        for key in self._keys:
            ready = key.next_eligible_at(ts)
            if ready is not None:
                times.append(ready)
        if not times:
            return None
        return min(times)

    def snapshot(self) -> list[dict[str, Any]]:
        now = self.clock_fn()
        rows = []
        for key in self._keys:
            rows.append(
                {
                    "key_id": key.key_id,
                    "provider": key.provider_name,
                    "disabled": key.disabled,
                    "cooldown_until": key.cooldown_until,
                    "rpm_count": key.rpm_count(now),
                    "rpd_count": key.rpd_count(now),
                    "eligible": key.is_eligible(now),
                    "next_eligible_at": key.next_eligible_at(now),
                    "consecutive_transient": key.consecutive_transient,
                }
            )
        return rows

    def export_state(self) -> dict[str, Any]:
        """Return persistable per-key quota state keyed by masked ``key_id``."""
        keys = {key.key_id: key.export_quota_state() for key in self._keys}
        payload = {"version": 1, "keys": keys}
        serialized = json.dumps(payload)
        leaked = [secret for secret in self._secrets if secret and secret in serialized]
        if leaked:
            raise RuntimeError("Refusing to export router state that contains a raw API key")
        return payload

    def import_state(self, data: dict[str, Any]) -> None:
        """Restore cooldowns, RPD counters, and disabled flags from *data*."""
        raw_keys = data.get("keys") if isinstance(data, dict) else None
        if not isinstance(raw_keys, dict):
            raise ValueError("Router state must contain a 'keys' mapping")
        by_id = {key.key_id: key for key in self._keys}
        for key_id, quota in raw_keys.items():
            key = by_id.get(str(key_id))
            if key is None or not isinstance(quota, dict):
                continue
            key.import_quota_state(quota)

    def save_state(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path is not None else self.persist_path
        if target is None:
            raise ValueError("No persist path configured for router state")
        payload = json.dumps(self.export_state(), indent=2, sort_keys=True) + "\n"
        atomic_write_text(target, payload)
        return target

    def load_state(self, path: str | Path | None = None) -> None:
        target = Path(path) if path is not None else self.persist_path
        if target is None:
            raise ValueError("No persist path configured for router state")
        raw = json.loads(Path(target).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Router state file must contain a JSON object")
        self.import_state(raw)

    def _persist_if_configured(self) -> None:
        if self.persist_path is not None:
            self.save_state(self.persist_path)

    def _build_pool(self, adapters: dict[str, ProviderAdapter]) -> None:
        for provider in self._providers:
            self._adapters[provider.name] = adapters.get(provider.name) or self._make_adapter(
                provider
            )
            self._rr_index[provider.name] = 0
            for index, secret in enumerate(provider.api_keys):
                if not secret:
                    continue
                self._keys.append(
                    KeyState(
                        provider_name=provider.name,
                        key_index=index,
                        secret=secret,
                        rpm=provider.rpm,
                        rpd=provider.rpd,
                        rpd_reset=provider.rpd_reset,
                    )
                )

    def _make_adapter(self, provider: ProviderConfig) -> ProviderAdapter:
        client = self._clients.get(provider.name)
        if provider.type == "gemini":
            kwargs: dict[str, Any] = {
                "name": provider.name,
                "model": provider.model or GEMINI_DEFAULT_MODEL,
                "timeout_seconds": provider.timeout_seconds,
                "client": client,
                "clock_fn": self.clock_fn,
            }
            if provider.base_url:
                kwargs["base_url"] = provider.base_url
            return GeminiAdapter(**kwargs)
        return OpenAICompatibleAdapter(
            name=provider.name,
            model=provider.model or "gpt-4o-mini",
            base_url=provider.base_url or "https://api.openai.com/v1",
            extra_headers=provider.extra_headers,
            timeout_seconds=provider.timeout_seconds,
            client=client,
            clock_fn=self.clock_fn,
        )

    def _pick_retry_or_eligible(self) -> KeyState | None:
        now = self.clock_fn()
        retry = self._retry_key
        if retry is not None:
            self._retry_key = None
            if retry.is_eligible(now):
                return retry
        return self._pick_eligible()

    def _pick_eligible(self) -> KeyState | None:
        now = self.clock_fn()
        for provider in self._providers:
            keys = [k for k in self._keys if k.provider_name == provider.name]
            if not keys:
                continue
            start = self._rr_index[provider.name] % len(keys)
            for offset in range(len(keys)):
                key = keys[(start + offset) % len(keys)]
                if key.is_eligible(now):
                    self._rr_index[provider.name] = (start + offset + 1) % len(keys)
                    return key
        return None

    def _apply_rate_limit(self, key: KeyState, exc: RateLimitError) -> None:
        now = self.clock_fn()
        default = self.config.router.default_cooldown_seconds
        if exc.quota_kind == "rpd":
            if key.rpd_reset == "rolling_24h":
                ready = key.next_eligible_at(now) or (now + 86_400)
                # Force daily exhaustion locally so refill math uses the window.
                if key.rpd is None:
                    key.rpd = max(1, key.daily_count)
                until = max(ready, now + (exc.retry_after or 0.0))
            else:
                until = rpd_reset_after(now, key.rpd_reset)
                if exc.retry_after is not None:
                    until = max(until, now + exc.retry_after)
            key.mark_cooldown(until)
            if key.rpd is not None:
                key.daily_count = max(key.daily_count, key.rpd)
            return
        delay = exc.retry_after if exc.retry_after is not None else default
        key.mark_cooldown(now + max(0.0, delay))

    def _handle_transient(self, key: KeyState, exc: TransientError) -> None:
        key.consecutive_transient += 1
        max_retries = self.config.router.max_transient_retries
        delay = self._transient_backoff_seconds(key.consecutive_transient, exc.retry_after)
        if key.consecutive_transient < max_retries:
            logger.info(
                "Transient error on key %s (attempt %s/%s); backing off %.2fs: %s",
                key.key_id,
                key.consecutive_transient,
                max_retries,
                delay,
                redact_secrets(str(exc), self._secrets),
            )
            self._sleep(delay)
            self._retry_key = key
            self._persist_if_configured()
            return
        cooldown = max(delay, self.config.router.transient_failover_cooldown_seconds)
        if exc.retry_after is not None:
            cooldown = max(cooldown, float(exc.retry_after))
        key.mark_cooldown(self.clock_fn() + max(0.0, cooldown))
        self._retry_key = None
        self._persist_if_configured()
        logger.info(
            "Transient error on key %s exhausted %s retries; cooling down %.2fs and failing over: %s",
            key.key_id,
            max_retries,
            cooldown,
            redact_secrets(str(exc), self._secrets),
        )

    def _transient_backoff_seconds(
        self, consecutive: int, retry_after: float | None
    ) -> float:
        base = self.config.router.transient_backoff_base_seconds
        cap = self.config.router.transient_backoff_cap_seconds
        exponent = max(0, consecutive - 1)
        delay = min(cap, base * (2**exponent))
        if retry_after is not None:
            delay = max(delay, min(cap, float(retry_after)))
        return self._apply_jitter(delay)

    def _apply_jitter(self, delay: float) -> float:
        if delay <= 0:
            return 0.0
        if self.jitter_fn is not None:
            return max(0.0, float(self.jitter_fn(delay)))
        draw = float(self.random_fn()) if self.random_fn is not None else random.random()
        # Equal jitter: half the delay plus a random fraction of the other half.
        return max(0.0, delay * (0.5 + 0.5 * draw))

    def _all_disabled(self) -> bool:
        return bool(self._keys) and all(k.disabled for k in self._keys)

    def _wait_for_refill(self) -> None:
        now = self.clock_fn()
        target = self.earliest_refill_at(now)
        if target is None:
            raise AllKeysDisabledError(
                "All API keys are permanently disabled (auth failures)"
            )
        delay = max(0.0, target - now)
        if self.max_wait_seconds is not None and delay > self.max_wait_seconds:
            raise WaitTimeoutError(
                f"Earliest refill in {delay:.2f}s exceeds max_wait_seconds="
                f"{self.max_wait_seconds}"
            )
        if self.on_wait is not None:
            self.on_wait(delay, target)
        self._record_cooldown(
            f"provider cooldown: all keys exhausted; waiting {delay:.0f}s until refill"
        )
        logger.info("All keys exhausted; sleeping %.2fs until refill at %.3f", delay, target)
        self._sleep(delay)

    def _sleep(self, delay: float) -> None:
        self._raise_if_stopped()
        if delay <= 0:
            return
        if self.stop_event is None:
            self.sleep_fn(delay)
            return
        # Chunked wait so a stop event can interrupt production sleeps.
        # Injectable sleep_fn still owns the delay for deterministic tests:
        # if a custom sleep_fn is provided, call it once (tests advance a fake clock).
        if self.sleep_fn is not time.sleep:
            self.sleep_fn(delay)
            self._raise_if_stopped()
            return
        deadline = self.clock_fn() + delay
        while True:
            self._raise_if_stopped()
            remaining = deadline - self.clock_fn()
            if remaining <= 0:
                return
            self.stop_event.wait(timeout=min(0.5, remaining))

    def _raise_if_stopped(self) -> None:
        if self.stop_event is not None and self.stop_event.is_set():
            raise RouterStoppedError("Router stopped while waiting for key refill")

    def _cooldown_remaining(self, key: KeyState) -> float:
        now = self.clock_fn()
        ready = key.next_eligible_at(now)
        if ready is None:
            return 0.0
        return max(0.0, ready - now)

    def _record_provider_failure(
        self,
        exc: Exception,
        *,
        blocker: str | None = None,
        count_request: bool = True,
    ) -> None:
        store = self.telemetry
        if store is None:
            return
        message = redact_secrets(str(exc), self._secrets)
        try:
            if count_request and hasattr(store, "record_provider_attempt"):
                store.record_provider_attempt(error=message, failed=True, blocker=blocker)
            elif hasattr(store, "record_llm_failure") and count_request:
                store.record_llm_failure(message)
                if blocker and hasattr(store, "add_blocker"):
                    store.add_blocker(blocker)
            elif blocker and hasattr(store, "record_provider_cooldown"):
                store.record_provider_cooldown(blocker)
            elif blocker and hasattr(store, "add_blocker"):
                store.add_blocker(blocker)
        except Exception:  # noqa: BLE001 — telemetry must never break routing
            logger.info("Failed to persist provider telemetry for %s", type(exc).__name__)

    def _record_cooldown(self, message: str) -> None:
        store = self.telemetry
        if store is None:
            return
        try:
            if hasattr(store, "record_provider_cooldown"):
                store.record_provider_cooldown(message)
            elif hasattr(store, "add_blocker"):
                store.add_blocker(message)
        except Exception:  # noqa: BLE001
            logger.info("Failed to persist cooldown telemetry")
