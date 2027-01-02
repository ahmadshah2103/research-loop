"""Fresh-install and missing-key guards for the desktop control plane."""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

from research_loop.api.server import build_api_server
from research_loop.state.telemetry import TelemetryStore


def _request(port: int, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    conn.request(method, path, body=payload, headers=headers)
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    data = json.loads(raw.decode("utf-8")) if raw else {}
    return response.status, data


def _serve(projects: Path):
    server = build_api_server(host="127.0.0.1", port=0, projects_dir=str(projects))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop(server, thread) -> None:
    server.workers.stop_all()
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_fresh_projects_dir_lists_zero_projects(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEYS", raising=False)
    server, thread = _serve(tmp_path / "projects")
    try:
        status, payload = _request(server.server_address[1], "GET", "/api/v1/projects")
        assert status == 200
        assert payload["projects"] == []
    finally:
        _stop(server, thread)


def test_start_without_api_key_is_blocked_and_does_not_count_tokens(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEYS", raising=False)
    projects = tmp_path / "projects"
    server, thread = _serve(projects)
    port = server.server_address[1]
    try:
        status, created = _request(
            port,
            "POST",
            "/api/v1/projects",
            {
                "name": "No key project",
                "topic": "gating",
                "goal": "Refuse to start without a key",
            },
        )
        assert status == 201
        project_id = created["id"]
        status, payload = _request(port, "POST", f"/api/v1/projects/{project_id}/start")
        assert status == 400
        assert "API key" in payload["error"]
        detail_status, detail = _request(port, "GET", f"/api/v1/projects/{project_id}")
        assert detail_status == 200
        assert detail["status"] in {"idle", "stopped"}
        assert detail["tokens_burned"] == 0
        telemetry = TelemetryStore(projects / project_id).load()
        assert telemetry.tokens_burned == 0
        assert telemetry.status != "running"
    finally:
        _stop(server, thread)
