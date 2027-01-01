"""Preflight diagnostics for local research-loop installs."""

from __future__ import annotations

import json
import os
import socket
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from research_loop.config.keystore import load_keystore, secrets_path
from research_loop.config.loader import gemini_keys_from_env, load_config, openai_keys_from_env
from research_loop.config.secrets import mask_secret, redact_secrets

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


@dataclass
class CheckResult:
    name: str
    status: str
    detail: str
    action: str = ""

    def to_dict(self) -> dict[str, str]:
        payload = {"name": self.name, "status": self.status, "detail": self.detail}
        if self.action:
            payload["action"] = self.action
        return payload


@dataclass
class DoctorReport:
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(item.status != "fail" for item in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checks": [item.to_dict() for item in self.checks],
        }


def run_doctor(
    *,
    workspace: str | Path | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    environ: dict[str, str] | None = None,
) -> DoctorReport:
    env = dict(os.environ if environ is None else environ)
    report = DoctorReport()
    report.checks.append(_check_api_keys(env))
    report.checks.append(_check_search(env))
    report.checks.append(_check_secrets_permissions())
    report.checks.append(_check_workspace_writable(workspace))
    report.checks.append(_check_port(host, port))
    return report


def format_report(report: DoctorReport) -> str:
    lines = ["research-loop doctor", ""]
    for item in report.checks:
        mark = {"ok": "OK", "warn": "WARN", "fail": "FAIL"}.get(item.status, item.status.upper())
        lines.append(f"[{mark}] {item.name}: {item.detail}")
        if item.action:
            lines.append(f"      {item.action}")
    lines.append("")
    if report.ok:
        lines.append("Ready: no blocking issues.")
    else:
        lines.append("Not ready: fix the FAIL checks above, then re-run `research-loop doctor`.")
    return "\n".join(lines) + "\n"


def _check_api_keys(env: dict[str, str]) -> CheckResult:
    secrets: list[str] = []
    sources: list[str] = []
    gemini_env = gemini_keys_from_env(env)
    openai_env = openai_keys_from_env(env)
    store = load_keystore()
    gemini_store = list(store.get("gemini") or [])
    openai_store = list(store.get("openai") or []) + list(store.get("openai_compatible") or [])
    groq_store = list(store.get("groq") or [])
    groq_env = [part.strip() for part in (env.get("GROQ_API_KEY") or env.get("GROQ_API_KEYS") or "").split(",") if part.strip()]

    try:
        config = load_config(environ=env)
        configured = [provider for provider in config.providers if provider.api_keys]
        for provider in configured:
            secrets.extend(provider.api_keys)
            sources.append(f"{provider.name}:{len(provider.api_keys)}")
    except Exception as exc:  # noqa: BLE001 — doctor must still report other checks
        return CheckResult(
            name="api_keys",
            status="fail",
            detail=redact_secrets(f"could not load config: {exc}", secrets),
            action="Set GEMINI_API_KEY or GEMINI_API_KEYS, or paste a key with the desktop app / PUT /api/v1/keys.",
        )

    if gemini_env:
        sources.append("env:gemini")
    if openai_env:
        sources.append("env:openai")
    if groq_env or groq_store:
        sources.append("groq")
    if gemini_store or openai_store:
        sources.append("keystore")

    unique = []
    seen: set[str] = set()
    for key in secrets + gemini_env + openai_env + groq_env + gemini_store + openai_store + groq_store:
        if key and key not in seen:
            seen.add(key)
            unique.append(key)

    if not unique:
        return CheckResult(
            name="api_keys",
            status="fail",
            detail="no LLM API keys configured",
            action=(
                "Export GEMINI_API_KEY (or GEMINI_API_KEYS) / OPENAI_API_KEY, "
                "or run `research-loop serve` and PUT /api/v1/keys."
            ),
        )

    previews = ", ".join(mask_secret(key) for key in unique[:4])
    extra = "" if len(unique) <= 4 else f" (+{len(unique) - 4} more)"
    return CheckResult(
        name="api_keys",
        status="ok",
        detail=f"{len(unique)} key(s) configured [{previews}{extra}]",
    )


def _check_search(env: dict[str, str]) -> CheckResult:
    store = load_keystore()
    context_key = (env.get("CONTEXT_DEV_API_KEY") or "").strip()
    stored = store.get("context_dev") or []
    if not context_key and stored:
        context_key = stored[0]
    adapters = "arxiv, open_web"
    if context_key:
        return CheckResult(
            name="search",
            status="ok",
            detail=(
                f"Context.dev ready ({mask_secret(context_key)}); "
                f"fallback adapters available: {adapters}"
            ),
        )
    return CheckResult(
        name="search",
        status="ok",
        detail=f"no CONTEXT_DEV_API_KEY; search will use {adapters} with no extra key",
        action="Optional: export CONTEXT_DEV_API_KEY to enable Context.dev grounded web search.",
    )


def _check_secrets_permissions() -> CheckResult:
    path = secrets_path()
    if not path.exists():
        return CheckResult(
            name="secrets_permissions",
            status="ok",
            detail=f"{path} is not present yet (created on first key save)",
        )
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as exc:
        return CheckResult(
            name="secrets_permissions",
            status="fail",
            detail=f"could not stat {path}: {exc}",
            action=f"Ensure {path} is readable by the current user.",
        )
    if mode != 0o600:
        return CheckResult(
            name="secrets_permissions",
            status="fail",
            detail=f"{path} permissions are {oct(mode)}, expected 0o600",
            action=f"chmod 600 {path}",
        )
    parent = path.parent
    try:
        parent_mode = stat.S_IMODE(parent.stat().st_mode)
    except OSError:
        parent_mode = 0o700
    if parent_mode & 0o077:
        return CheckResult(
            name="secrets_permissions",
            status="warn",
            detail=f"{path} is 0o600, but {parent} is {oct(parent_mode)}",
            action=f"chmod 700 {parent}",
        )
    return CheckResult(
        name="secrets_permissions",
        status="ok",
        detail=f"{path} is 0o600",
    )


def _check_workspace_writable(workspace: str | Path | None) -> CheckResult:
    target = Path(workspace) if workspace is not None else Path.cwd()
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / f".research-loop-doctor-{os.getpid()}"
        probe.write_text("ok\n", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return CheckResult(
            name="workspace",
            status="fail",
            detail=f"{target} is not writable: {exc}",
            action="Choose a writable workspace directory and re-run doctor.",
        )
    # Also confirm the process can create a temp file, which init/run rely on.
    try:
        with tempfile.NamedTemporaryFile(prefix="research-loop-", dir=target, delete=True):
            pass
    except OSError as exc:
        return CheckResult(
            name="workspace",
            status="fail",
            detail=f"{target} rejected a temporary write: {exc}",
            action="Fix directory permissions, then re-run doctor.",
        )
    return CheckResult(
        name="workspace",
        status="ok",
        detail=f"{target} is writable",
    )


def _check_port(host: str, port: int) -> CheckResult:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, int(port)))
    except OSError:
        occupant = _probe_health(host, port)
        if occupant:
            return CheckResult(
                name="port",
                status="ok",
                detail=f"{host}:{port} already serving research-loop ({occupant})",
            )
        return CheckResult(
            name="port",
            status="fail",
            detail=f"{host}:{port} is already in use by another process",
            action="Stop the other listener or pass a different port to `research-loop serve --port`.",
        )
    finally:
        sock.close()
    return CheckResult(
        name="port",
        status="ok",
        detail=f"{host}:{port} is available",
    )


def _probe_health(host: str, port: int) -> str:
    url = f"http://{host}:{port}/api/v1/health"
    try:
        request = Request(url, headers={"Accept": "application/json"})
        with urlopen(request, timeout=0.6) as response:  # noqa: S310 — loopback diagnostic
            payload = json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
        return ""
    if isinstance(payload, dict) and payload.get("status") == "ok":
        version = str(payload.get("version") or "").strip()
        return f"version {version}" if version else "healthy"
    return ""
