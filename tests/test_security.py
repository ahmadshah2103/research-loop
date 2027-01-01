"""Security regressions: path traversal, SSRF, key leakage, YAML safety."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from research_loop.config.keystore import save_provider_keys, secrets_path
from research_loop.config.secrets import redact_secrets
from research_loop.search.errors import UnsafeFetchURL
from research_loop.search.fetch import UrlFetcher
from research_loop.search.urls import require_safe_http_url
from research_loop.security import (
    SecurityError,
    assert_bind_host,
    url_is_safe_to_fetch,
    validate_project_id,
)
from tests.conftest import mock_client


def test_project_id_rejects_path_traversal() -> None:
    for bad in ("../etc", "..", "foo/bar", "foo\\bar", "%2e%2e", "Foo", "", "a" * 80):
        with pytest.raises(SecurityError):
            validate_project_id(bad)
    assert validate_project_id("sparse-coding-lab") == "sparse-coding-lab"


def test_ssrf_blocks_private_loopback_metadata_and_schemes() -> None:
    blocked = [
        "http://127.0.0.1/secret",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.8/internal",
        "http://192.168.1.10/router",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://example.com/pub",
        "http://user:pass@example.com/secret",
    ]
    for url in blocked:
        assert url_is_safe_to_fetch(url, resolve_dns=False) is False
        with pytest.raises((UnsafeFetchURL, ValueError)):
            require_safe_http_url(url, resolve_dns=False)
    assert url_is_safe_to_fetch("https://arxiv.org/abs/1706.03762", resolve_dns=True) is True
    assert url_is_safe_to_fetch("https://arxiv.org/abs/1706.03762", resolve_dns=False) is True


def test_fetcher_refuses_ssrf_targets() -> None:
    def handler(request):  # type: ignore[no-untyped-def]
        raise AssertionError(f"fetcher should not contact {request.url}")

    fetcher = UrlFetcher(client=mock_client(handler))
    assert fetcher.fetch("http://127.0.0.1:9/secret") is None
    assert fetcher.fetch("http://169.254.169.254/latest/meta-data") is None
    assert fetcher.fetch("file:///etc/passwd") is None


def test_secrets_file_mode_and_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "secrets.json"
    monkeypatch.setenv("RESEARCH_LOOP_SECRETS_PATH", str(path))
    secret = "super-secret-gemini-key-xyz"
    save_provider_keys("gemini", [secret], path=path)
    assert path.is_file()
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600
    raw = path.read_text(encoding="utf-8")
    assert secret in raw  # stored locally
    leaked = f"provider failed for key {secret} Authorization: Bearer {secret}"
    redacted = redact_secrets(leaked, [secret])
    assert secret not in redacted
    assert secrets_path() == path


def test_non_loopback_bind_requires_override() -> None:
    with pytest.raises(SecurityError):
        assert_bind_host("0.0.0.0")
    assert assert_bind_host("127.0.0.1") == "127.0.0.1"
    assert assert_bind_host("0.0.0.0", allow_non_loopback=True) == "0.0.0.0"


def test_yaml_loader_uses_safe_load() -> None:
    root = Path(__file__).resolve().parents[1]
    offenders: list[str] = []
    for path in (root / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "yaml.load(" in text and "yaml.safe_load(" not in text:
            offenders.append(str(path))
        if "yaml.unsafe_load" in text or "yaml.full_load" in text:
            offenders.append(str(path))
    assert offenders == []
    assert os.environ.get("RESEARCH_LOOP_SECRETS_PATH")
