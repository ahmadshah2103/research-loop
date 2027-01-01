"""YAML/env config loading and secret masking."""

from __future__ import annotations

from pathlib import Path

import pytest

from research_loop.config import ConfigError, load_config, mask_secret, redact_secrets
from research_loop.config.loader import interpolate_env
from research_loop.config.models import DEFAULT_CAPS, default_state_caps


def test_mask_secret_never_returns_raw_value() -> None:
    secret = "AIzaSyDummySecretKeyValue"
    masked = mask_secret(secret)
    assert secret not in masked
    assert masked.startswith("AIza")
    assert masked.endswith("alue")
    assert mask_secret("short") == "****"
    assert mask_secret("") == ""


def test_redact_secrets_strips_keys_and_bearer_tokens() -> None:
    secret = "sk-live-super-secret-key"
    text = f"Authorization: Bearer {secret} failed for {secret}"
    redacted = redact_secrets(text, [secret])
    assert secret not in redacted
    assert "****" in redacted or "..." in redacted


def test_interpolate_env_replaces_placeholders() -> None:
    env = {"GEMINI_API_KEY_1": "abc12345"}
    assert interpolate_env("key=${GEMINI_API_KEY_1}", env) == "key=abc12345"
    with pytest.raises(ConfigError, match="MISSING"):
        interpolate_env("${MISSING}", env)


def test_load_yaml_with_env_interpolation(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
providers:
  - name: gemini
    type: gemini
    model: gemini-2.0-flash
    api_keys:
      - ${GEMINI_API_KEY_1}
      - ${GEMINI_API_KEY_2}
    rpm: 15
    rpd: 1500
    rpd_reset: utc_midnight
  - name: groq
    type: openai_compatible
    base_url: https://api.groq.com/openai/v1
    model: llama-3.3-70b-versatile
    api_keys:
      - ${GROQ_API_KEY}
    extra_headers:
      X-Title: research-loop
    priority: 1
state:
  workspace_dir: ./lab
  caps:
    beliefs:
      max_items: 5
      max_bytes: 1024
router:
  default_cooldown_seconds: 12
""",
        encoding="utf-8",
    )
    env = {
        "GEMINI_API_KEY_1": "gemini-key-aaaa1111",
        "GEMINI_API_KEY_2": "gemini-key-bbbb2222",
        "GROQ_API_KEY": "groq-key-cccc3333",
    }
    config = load_config(config_path, environ=env)
    assert [p.name for p in config.sorted_providers()] == ["gemini", "groq"]
    assert config.providers[0].api_keys == [
        "gemini-key-aaaa1111",
        "gemini-key-bbbb2222",
    ]
    assert config.providers[1].extra_headers["X-Title"] == "research-loop"
    assert config.state.workspace_dir == "./lab"
    assert config.state.caps["beliefs"].max_items == 5
    assert config.router.default_cooldown_seconds == 12
    rendered = repr(config)
    for secret in env.values():
        assert secret not in rendered


def test_load_from_environment_when_no_yaml() -> None:
    env = {
        "GEMINI_API_KEYS": "g1-aaaa1111, g2-bbbb2222",
        "GEMINI_MODEL": "gemini-flash",
        "OPENAI_API_KEYS": "oa-cccc3333",
        "OPENAI_BASE_URL": "https://openrouter.ai/api/v1",
        "OPENAI_MODEL": "openrouter/auto",
    }
    config = load_config(environ=env)
    assert len(config.providers) == 2
    gemini = config.providers[0]
    openai = config.providers[1]
    assert gemini.type == "gemini"
    assert gemini.api_keys == ["g1-aaaa1111", "g2-bbbb2222"]
    assert gemini.model == "gemini-flash"
    assert openai.base_url == "https://openrouter.ai/api/v1"
    assert openai.model == "openrouter/auto"
    assert "g1-aaaa1111" not in repr(config)


def test_env_keys_fill_empty_yaml_provider(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        """
providers:
  - name: gemini
    type: gemini
    model: gemini-2.0-flash
    api_keys: []
""",
        encoding="utf-8",
    )
    config = load_config(path, environ={"GEMINI_API_KEYS": "from-env-zzzz9999"})
    assert config.providers[0].api_keys == ["from-env-zzzz9999"]
    assert config.providers[0].rpd_reset == "pacific_midnight"


def test_gemini_env_defaults_use_35_flash_lite_and_pacific_midnight() -> None:
    config = load_config(environ={"GEMINI_API_KEYS": "g1-aaaa1111"})
    gemini = config.providers[0]
    assert gemini.model == "gemini-3.5-flash-lite"
    assert gemini.rpd_reset == "pacific_midnight"


def test_default_living_state_caps_are_compact() -> None:
    caps = default_state_caps()
    total_bytes = sum(cap.max_bytes for cap in caps.values())
    assert 45_000 <= total_bytes <= 55_000
    for name, cap in caps.items():
        assert 15 <= cap.max_items <= 20, name
        assert DEFAULT_CAPS[name]["max_items"] == cap.max_items
    assert caps["analogies"].max_bytes >= 16_384
    assert caps["dead_ends"].max_bytes >= 16_384
    for name in ("beliefs", "tensions", "discoveries"):
        assert 4_096 <= caps[name].max_bytes <= 8_192, name


def test_example_yaml_gemini_uses_pacific_midnight(tmp_path: Path) -> None:
    example = Path("config.example.yaml").read_text(encoding="utf-8")
    path = tmp_path / "config.yaml"
    path.write_text(example, encoding="utf-8")
    config = load_config(
        path,
        environ={
            "GEMINI_API_KEYS": "gemini-key-aaaa1111,gemini-key-bbbb2222",
        },
    )
    gemini = next(p for p in config.providers if p.type == "gemini")
    assert gemini.model == "gemini-3.5-flash-lite"
    assert gemini.rpd_reset == "pacific_midnight"
    assert config.state.caps["beliefs"].max_items == 20
    assert config.state.caps["analogies"].max_bytes == 16384
    assert config.state.caps["dead_ends"].max_bytes == 16384
