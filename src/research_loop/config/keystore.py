"""Local API-key store outside any git repo: ~/.config/research-loop/secrets.json."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from research_loop.config.secrets import mask_secret
from research_loop.security import SecurityError
from research_loop.state.atomic import atomic_write_text

KNOWN_PROVIDERS = (
    "gemini",
    "openai",
    "openai_compatible",
    "groq",
    "context_dev",
)
_PROVIDER_ALIASES = {
    "openai-compatible": "openai_compatible",
    "openai_compat": "openai_compatible",
    "contextdev": "context_dev",
    "context-dev": "context_dev",
}


def config_dir() -> Path:
    override = os.environ.get("RESEARCH_LOOP_CONFIG_DIR")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "research-loop"
    return Path.home() / ".config" / "research-loop"


def secrets_path() -> Path:
    override = os.environ.get("RESEARCH_LOOP_SECRETS_PATH")
    if override:
        return Path(override)
    return config_dir() / "secrets.json"


def normalize_provider(name: str) -> str:
    value = (name or "").strip().lower().replace(" ", "_")
    value = _PROVIDER_ALIASES.get(value, value)
    if not value or any(ch in value for ch in ("/", "\\", "..", "\x00")):
        raise SecurityError("provider name is invalid")
    if not value.replace("_", "").isalnum():
        raise SecurityError("provider name is invalid")
    return value


def load_keystore(path: Path | None = None) -> dict[str, list[str]]:
    target = path or secrets_path()
    if not target.is_file():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    providers = raw.get("providers") if isinstance(raw, dict) else None
    if not isinstance(providers, dict):
        return {}
    out: dict[str, list[str]] = {}
    for name, keys in providers.items():
        try:
            provider = normalize_provider(str(name))
        except SecurityError:
            continue
        cleaned = _clean_keys(keys)
        if cleaned:
            out[provider] = cleaned
    return out


def save_provider_keys(
    provider: str,
    api_keys: list[str],
    *,
    path: Path | None = None,
) -> dict[str, list[str]]:
    target = path or secrets_path()
    name = normalize_provider(provider)
    store = load_keystore(target)
    cleaned = _clean_keys(api_keys)
    if cleaned:
        store[name] = cleaned
    else:
        store.pop(name, None)
    _write_keystore(target, store)
    return store


def public_key_status(path: Path | None = None) -> list[dict[str, Any]]:
    store = load_keystore(path)
    names = list(KNOWN_PROVIDERS)
    for extra in store:
        if extra not in names:
            names.append(extra)
    rows: list[dict[str, Any]] = []
    for name in names:
        keys = store.get(name) or []
        preview = mask_secret(keys[0]) if keys else ""
        rows.append(
            {
                "provider": name,
                "configured": bool(keys),
                "key_count": len(keys),
                "masked_preview": preview or None,
            }
        )
    return rows


def keys_for_provider(provider: str, path: Path | None = None) -> list[str]:
    return list(load_keystore(path).get(normalize_provider(provider)) or [])


def _clean_keys(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        raise SecurityError("api_keys must be a list of strings")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    return cleaned


def _write_keystore(path: Path, store: dict[str, list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    payload = json.dumps({"providers": store}, indent=2, sort_keys=True) + "\n"
    atomic_write_text(path, payload, mode=0o600)
