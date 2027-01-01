"""Load research-loop configuration from YAML and environment variables."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

from research_loop.config.keystore import keys_for_provider, load_keystore
from research_loop.config.models import (
    DEFAULT_SEARCH_ADAPTERS,
    AppConfig,
    LoopConfig,
    ProviderConfig,
    ProviderType,
    RouterConfig,
    RpdReset,
    SearchConfig,
    StateConfig,
    parse_caps,
)
from research_loop.config.secrets import redact_secrets

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VALID_TYPES = {"gemini", "openai_compatible"}
_VALID_RPD_RESET = {"utc_midnight", "pacific_midnight", "rolling_24h"}
_VALID_SEARCH_ADAPTERS = {"context_dev", "arxiv", "open_web"}
# Plural names stay canonical; singular forms are accepted as onboarding fallbacks.
_ENV_ALIASES: dict[str, tuple[str, ...]] = {
    "GEMINI_API_KEYS": ("GEMINI_API_KEY",),
    "GEMINI_API_KEY": ("GEMINI_API_KEYS",),
    "OPENAI_API_KEYS": ("OPENAI_API_KEY", "OPENAI_COMPAT_API_KEYS"),
    "OPENAI_API_KEY": ("OPENAI_API_KEYS", "OPENAI_COMPAT_API_KEYS"),
    "OPENAI_COMPAT_API_KEYS": ("OPENAI_API_KEYS", "OPENAI_API_KEY"),
}


class ConfigError(ValueError):
    """Raised when configuration is missing or invalid."""


def interpolate_env(value: Any, environ: dict[str, str] | None = None) -> Any:
    """Recursively replace ``${VAR}`` placeholders using *environ* (default: os.environ)."""
    env = os.environ if environ is None else environ
    if isinstance(value, str):

        def _replace(match: re.Match[str]) -> str:
            name = match.group(1)
            resolved = _lookup_env(name, env)
            if resolved is None:
                raise ConfigError(f"Environment variable {name} is not set")
            return resolved

        return _ENV_PATTERN.sub(_replace, value)
    if isinstance(value, list):
        return [interpolate_env(item, env) for item in value]
    if isinstance(value, dict):
        return {k: interpolate_env(v, env) for k, v in value.items()}
    return value


def _lookup_env(name: str, env: dict[str, str]) -> str | None:
    if name in env and str(env[name]).strip():
        return env[name]
    for alias in _ENV_ALIASES.get(name, ()):
        if alias in env and str(env[alias]).strip():
            return env[alias]
    if name in env:
        return env[name]
    return None


def _split_keys(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def gemini_keys_from_env(environ: dict[str, str]) -> list[str]:
    """Return Gemini keys from GEMINI_API_KEYS, falling back to GEMINI_API_KEY."""
    return _split_keys(environ.get("GEMINI_API_KEYS") or environ.get("GEMINI_API_KEY"))


def openai_keys_from_env(environ: dict[str, str]) -> list[str]:
    """Return OpenAI-compatible keys from plural env vars, then OPENAI_API_KEY."""
    return _split_keys(
        environ.get("OPENAI_API_KEYS")
        or environ.get("OPENAI_COMPAT_API_KEYS")
        or environ.get("OPENAI_API_KEY")
    )


def _as_keys(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return _split_keys(value)
    if isinstance(value, list):
        keys: list[str] = []
        for item in value:
            if item is None:
                continue
            text = str(item).strip()
            if text:
                keys.append(text)
        return keys
    raise ConfigError("api_keys must be a string or list of strings")


def _provider_from_mapping(raw: dict[str, Any], index: int) -> ProviderConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"providers[{index}] must be a mapping")
    ptype = str(raw.get("type", "")).strip()
    if ptype not in _VALID_TYPES:
        raise ConfigError(
            f"providers[{index}] has unsupported type {ptype!r}; "
            "expected 'gemini' or 'openai_compatible'"
        )
    name = str(raw.get("name") or ptype).strip()
    default_reset = "pacific_midnight" if ptype == "gemini" else "utc_midnight"
    rpd_reset = str(raw.get("rpd_reset") or default_reset)
    if rpd_reset not in _VALID_RPD_RESET:
        raise ConfigError(
            f"providers[{index}] rpd_reset must be "
            "'utc_midnight', 'pacific_midnight', or 'rolling_24h'"
        )
    extra = raw.get("extra_headers") or {}
    if not isinstance(extra, dict):
        raise ConfigError(f"providers[{index}] extra_headers must be a mapping")
    rpm = raw.get("rpm")
    rpd = raw.get("rpd")
    timeout = raw.get("timeout_seconds", 60)
    typed: ProviderType = "gemini" if ptype == "gemini" else "openai_compatible"
    reset: RpdReset
    if rpd_reset == "rolling_24h":
        reset = "rolling_24h"
    elif rpd_reset == "pacific_midnight":
        reset = "pacific_midnight"
    else:
        reset = "utc_midnight"
    default_model = "gemini-3.5-flash-lite" if typed == "gemini" else ""
    return ProviderConfig(
        name=name,
        type=typed,
        api_keys=_as_keys(raw.get("api_keys")),
        model=str(raw.get("model") or default_model),
        priority=int(raw.get("priority", index)),
        base_url=(str(raw["base_url"]) if raw.get("base_url") else None),
        extra_headers={str(k): str(v) for k, v in extra.items()},
        rpm=int(rpm) if rpm is not None else None,
        rpd=int(rpd) if rpd is not None else None,
        rpd_reset=reset,
        timeout_seconds=float(timeout),
    )


def _providers_from_env(environ: dict[str, str]) -> list[ProviderConfig]:
    providers: list[ProviderConfig] = []
    gemini_keys = gemini_keys_from_env(environ)
    if gemini_keys:
        providers.append(
            ProviderConfig(
                name="gemini",
                type="gemini",
                api_keys=gemini_keys,
                model=environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite",
                priority=0,
                rpm=_optional_int(environ.get("GEMINI_RPM")),
                rpd=_optional_int(environ.get("GEMINI_RPD")),
                rpd_reset="pacific_midnight",
            )
        )
    openai_keys = openai_keys_from_env(environ)
    if openai_keys:
        providers.append(
            ProviderConfig(
                name="openai_compatible",
                type="openai_compatible",
                api_keys=openai_keys,
                model=environ.get("OPENAI_MODEL") or "gpt-4o-mini",
                priority=1,
                base_url=environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1",
                rpm=_optional_int(environ.get("OPENAI_RPM")),
                rpd=_optional_int(environ.get("OPENAI_RPD")),
            )
        )
    return providers


def _optional_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _merge_env_keys(providers: list[ProviderConfig], environ: dict[str, str]) -> None:
    gemini_keys = gemini_keys_from_env(environ)
    openai_keys = openai_keys_from_env(environ)
    groq_keys = _split_keys(environ.get("GROQ_API_KEY") or environ.get("GROQ_API_KEYS"))
    for provider in providers:
        if provider.type == "gemini":
            if gemini_keys and not provider.api_keys:
                provider.api_keys = list(gemini_keys)
            elif gemini_keys:
                for key in gemini_keys:
                    if key not in provider.api_keys:
                        provider.api_keys.append(key)
            if not provider.model and environ.get("GEMINI_MODEL"):
                provider.model = environ["GEMINI_MODEL"]
        elif provider.type == "openai_compatible":
            if openai_keys and not provider.api_keys:
                provider.api_keys = list(openai_keys)
            elif openai_keys and provider.name in {"openai", "openai_compatible"}:
                for key in openai_keys:
                    if key not in provider.api_keys:
                        provider.api_keys.append(key)
            if not provider.base_url and environ.get("OPENAI_BASE_URL"):
                provider.base_url = environ["OPENAI_BASE_URL"]
            if not provider.model and environ.get("OPENAI_MODEL"):
                provider.model = environ["OPENAI_MODEL"]
            if groq_keys and provider.name == "groq":
                for key in groq_keys:
                    if key not in provider.api_keys:
                        provider.api_keys.append(key)


def load_config(
    path: str | Path | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> AppConfig:
    """Load configuration from YAML (optional) and environment variables.

    Resolution order:
    1. Explicit *path*, else ``RESEARCH_LOOP_CONFIG``, else ``config.yaml`` if present.
    2. ``${ENV_VAR}`` interpolation inside YAML.
    3. Environment key lists fill or extend provider keys.
    4. If no YAML providers exist, build providers entirely from the environment.
    """
    env = dict(os.environ if environ is None else environ)
    config_path = _resolve_path(path, env)
    raw: dict[str, Any] = {}
    if config_path is not None:
        try:
            text = Path(config_path).read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError(f"Unable to read config file {config_path}: {exc}") from exc
        loaded = yaml.safe_load(text) or {}
        if not isinstance(loaded, dict):
            raise ConfigError("Config root must be a mapping")
        raw = interpolate_env(loaded, env)

    providers_raw = raw.get("providers") or []
    if providers_raw and not isinstance(providers_raw, list):
        raise ConfigError("providers must be a list")
    providers = [_provider_from_mapping(item, i) for i, item in enumerate(providers_raw)]
    _merge_env_keys(providers, env)
    _merge_keystore_keys(providers)
    if not providers:
        providers = _providers_from_env(env)
        _merge_keystore_keys(providers)
        if not providers:
            providers = _providers_from_keystore()

    router_raw = raw.get("router") or {}
    if not isinstance(router_raw, dict):
        raise ConfigError("router must be a mapping")
    max_wait = router_raw.get("max_wait_seconds")
    try:
        router = RouterConfig(
            default_cooldown_seconds=float(router_raw.get("default_cooldown_seconds", 60)),
            transient_cooldown_seconds=float(router_raw.get("transient_cooldown_seconds", 5)),
            max_wait_seconds=float(max_wait) if max_wait is not None else None,
            max_transient_retries=int(router_raw.get("max_transient_retries", 3)),
            transient_backoff_base_seconds=float(
                router_raw.get("transient_backoff_base_seconds", 5)
            ),
            transient_backoff_cap_seconds=float(
                router_raw.get("transient_backoff_cap_seconds", 60)
            ),
            transient_failover_cooldown_seconds=float(
                router_raw.get("transient_failover_cooldown_seconds", 60)
            ),
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc

    state_raw = raw.get("state") or {}
    if not isinstance(state_raw, dict):
        raise ConfigError("state must be a mapping")
    workspace = str(
        state_raw.get("workspace_dir")
        or env.get("RESEARCH_LOOP_WORKSPACE")
        or "./workspace"
    )
    state = StateConfig(workspace_dir=workspace, caps=parse_caps(state_raw.get("caps")))

    search = _parse_search(raw.get("search"), env)
    loop = _parse_loop(raw.get("loop"))

    config = AppConfig(
        providers=providers, router=router, state=state, search=search, loop=loop
    )
    # Touch repr so a buggy mask would fail closed in debug paths.
    _ = redact_secrets(repr(config), config.all_secrets())
    return config


def _merge_keystore_keys(providers: list[ProviderConfig]) -> None:
    store = load_keystore()
    if not store:
        return
    gemini_keys = store.get("gemini") or []
    openai_keys = (store.get("openai") or []) + (store.get("openai_compatible") or [])
    groq_keys = store.get("groq") or []
    for provider in providers:
        if provider.type == "gemini":
            for key in gemini_keys:
                if key not in provider.api_keys:
                    provider.api_keys.append(key)
        elif provider.type == "openai_compatible":
            extra = groq_keys if provider.name == "groq" else openai_keys
            for key in extra:
                if key not in provider.api_keys:
                    provider.api_keys.append(key)


def _providers_from_keystore() -> list[ProviderConfig]:
    providers: list[ProviderConfig] = []
    gemini_keys = keys_for_provider("gemini")
    if gemini_keys:
        providers.append(
            ProviderConfig(
                name="gemini",
                type="gemini",
                api_keys=gemini_keys,
                model="gemini-3.5-flash-lite",
                priority=0,
                rpd_reset="pacific_midnight",
            )
        )
    openai_keys = keys_for_provider("openai") or keys_for_provider("openai_compatible")
    if openai_keys:
        providers.append(
            ProviderConfig(
                name="openai_compatible",
                type="openai_compatible",
                api_keys=openai_keys,
                model="gpt-4o-mini",
                priority=1,
                base_url="https://api.openai.com/v1",
            )
        )
    groq_keys = keys_for_provider("groq")
    if groq_keys:
        providers.append(
            ProviderConfig(
                name="groq",
                type="openai_compatible",
                api_keys=groq_keys,
                model="llama-3.3-70b-versatile",
                priority=2,
                base_url="https://api.groq.com/openai/v1",
            )
        )
    return providers


def _parse_search(raw: Any, env: dict[str, str]) -> SearchConfig:
    data = raw or {}
    if not isinstance(data, dict):
        raise ConfigError("search must be a mapping")
    adapters_raw = data.get("adapters")
    if adapters_raw is None:
        adapters = list(DEFAULT_SEARCH_ADAPTERS)
    elif isinstance(adapters_raw, str):
        adapters = [part.strip() for part in adapters_raw.split(",") if part.strip()]
    elif isinstance(adapters_raw, list):
        adapters = [str(item).strip() for item in adapters_raw if str(item).strip()]
    else:
        raise ConfigError("search.adapters must be a list of adapter names")
    for name in adapters:
        if name not in _VALID_SEARCH_ADAPTERS:
            raise ConfigError(
                f"Unknown search adapter {name!r}; expected one of "
                f"{sorted(_VALID_SEARCH_ADAPTERS)}"
            )
    stored_context = ""
    stored = load_keystore().get("context_dev") or []
    if stored:
        stored_context = stored[0]
    key = str(
        data.get("context_dev_api_key") or env.get("CONTEXT_DEV_API_KEY") or stored_context or ""
    ).strip()
    try:
        return SearchConfig(
            adapters=adapters or list(DEFAULT_SEARCH_ADAPTERS),
            max_queries_per_cycle=int(data.get("max_queries_per_cycle", 3)),
            max_results_per_query=int(data.get("max_results_per_query", 8)),
            fetch_top_pages=int(data.get("fetch_top_pages", 2)),
            max_fetched_page_chars=int(data.get("max_fetched_page_chars", 10_000)),
            timeout_seconds=float(data.get("timeout_seconds", 20)),
            max_fetch_bytes=int(data.get("max_fetch_bytes", 500_000)),
            arxiv_min_interval_seconds=float(data.get("arxiv_min_interval_seconds", 3.0)),
            context_dev_api_key=key,
            context_dev_base_url=str(
                data.get("context_dev_base_url") or "https://api.context.dev/v1"
            ),
            user_agent=str(
                data.get("user_agent")
                or "research-loop/0.7 (https://github.com/ahmadshah2103/research-loop)"
            ),
            max_retry_wait_seconds=float(data.get("max_retry_wait_seconds", 5.0)),
            mode=str(data.get("mode") or "merge"),
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_loop(raw: Any) -> LoopConfig:
    data = raw or {}
    if not isinstance(data, dict):
        raise ConfigError("loop must be a mapping")
    persist = data.get("persist_router_state", True)
    if isinstance(persist, str):
        persist = persist.strip().lower() in {"1", "true", "yes", "on"}
    prior_art_enabled = data.get("prior_art_enabled", True)
    if isinstance(prior_art_enabled, str):
        prior_art_enabled = prior_art_enabled.strip().lower() in {"1", "true", "yes", "on"}
    try:
        temperatures = data.get("temperatures") or {}
        if temperatures and not isinstance(temperatures, dict):
            raise ConfigError("loop.temperatures must be a mapping")
        parsed_temps = {
            str(key): float(value) for key, value in dict(temperatures).items()
        }
        return LoopConfig(
            dry_cycle_threshold=int(data.get("dry_cycle_threshold", 3)),
            max_json_retries=int(data.get("max_json_retries", 2)),
            explore_queries=int(data.get("explore_queries", 2)),
            falsify_queries=int(data.get("falsify_queries", 1)),
            persist_router_state=bool(persist),
            daemon_idle_seconds=float(data.get("daemon_idle_seconds", 1.0)),
            prior_art_enabled=bool(prior_art_enabled),
            prior_art_queries=int(data.get("prior_art_queries", 2)),
            max_consecutive_same_frontier=int(data.get("max_consecutive_same_frontier", 2)),
            max_fetched_page_chars=int(data.get("max_fetched_page_chars", 10_000)),
            max_tokens_per_cycle=int(data.get("max_tokens_per_cycle", 100_000)),
            max_tokens_per_run=int(data.get("max_tokens_per_run", 0)),
            temperatures=parsed_temps,
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _resolve_path(path: str | Path | None, env: dict[str, str]) -> Path | None:
    if path is not None:
        return Path(path)
    env_path = env.get("RESEARCH_LOOP_CONFIG")
    if env_path:
        return Path(env_path)
    default = Path("config.yaml")
    if default.is_file():
        return default
    return None
