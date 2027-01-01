"""Localhost control API lifecycle, CORS, keys, and worker start/stop/continue."""

from __future__ import annotations

import json
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

from research_loop.api.server import build_api_server
from research_loop.loop.engine import CognitiveLoop
from research_loop.search.router import SearchRouter
from research_loop.state.telemetry import TelemetryStore
from tests.fakes import FakeLLM, FakeSearchAdapter


class BlockingLLM(FakeLLM):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def complete(self, request):  # type: ignore[no-untyped-def]
        self.entered.set()
        self.release.wait(timeout=10)
        return super().complete(request)


def _factory(llm: FakeLLM):
    def factory(*, store, config, stop_event, telemetry=None):
        return CognitiveLoop(
            store,
            llm,
            SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
            loop_config=config.loop,
            fetch_top_pages=0,
            stop_event=stop_event,
            telemetry=telemetry or TelemetryStore(store.workspace),
        )

    return factory


class ApiHarness:
    def __init__(self, tmp_path: Path, llm: FakeLLM | None = None) -> None:
        self.projects = tmp_path / "projects"
        self.llm = llm or FakeLLM()
        self.server = build_api_server(
            host="127.0.0.1",
            port=0,
            projects_dir=str(self.projects),
            loop_factory=_factory(self.llm),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def close(self) -> None:
        self.server.workers.stop_all()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=15)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        req_headers = {"Content-Type": "application/json"}
        if headers:
            req_headers.update(headers)
        conn.request(method, path, body=payload, headers=req_headers)
        response = conn.getresponse()
        raw = response.read()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        hdrs = {key: value for key, value in response.getheaders()}
        conn.close()
        return response.status, data, hdrs


def _wait_status(harness: ApiHarness, project_id: str, wanted: set[str], timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        status, payload, _ = harness.request("GET", f"/api/v1/projects/{project_id}")
        assert status == 200
        last = payload
        if payload.get("status") in wanted:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"status {last.get('status')!r} not in {wanted}")


def test_health_keys_and_cors(tmp_path: Path) -> None:
    harness = ApiHarness(tmp_path)
    try:
        status, payload, headers = harness.request(
            "GET",
            "/api/v1/health",
            headers={"Origin": "http://localhost:1420"},
        )
        assert status == 200
        assert payload["status"] == "ok"
        assert payload["version"]
        assert payload["python_version"]
        assert headers.get("Access-Control-Allow-Origin") == "http://localhost:1420"

        status, _, headers = harness.request(
            "GET",
            "/api/v1/health",
            headers={"Origin": "https://evil.example"},
        )
        assert status == 200
        assert "Access-Control-Allow-Origin" not in headers

        status, _, headers = harness.request(
            "GET",
            "/api/v1/health",
            headers={"Origin": "tauri://localhost"},
        )
        assert headers.get("Access-Control-Allow-Origin") == "tauri://localhost"

        secret = "gemini-secret-key-123456"
        status, payload, _ = harness.request(
            "PUT",
            "/api/v1/keys",
            {"provider": "gemini", "api_keys": [secret]},
        )
        assert status == 200
        dumped = json.dumps(payload)
        assert secret not in dumped
        gemini = next(row for row in payload["providers"] if row["provider"] == "gemini")
        assert gemini["configured"] is True
        assert gemini["key_count"] == 1
        assert gemini["masked_preview"]
        assert secret not in gemini["masked_preview"]

        status, payload, _ = harness.request("GET", "/api/v1/keys")
        assert secret not in json.dumps(payload)
    finally:
        harness.close()


def test_project_lifecycle_start_stop_continue(tmp_path: Path) -> None:
    llm = BlockingLLM()
    harness = ApiHarness(tmp_path, llm=llm)
    try:
        status, created, _ = harness.request(
            "POST",
            "/api/v1/projects",
            {
                "name": "Sparse coding lab",
                "topic": "sparse coding",
                "goal": "Test inhibition",
                "constraints": ["offline fakes"],
                "seed_questions": ["does inhibition help?"],
                "max_cycles": 2,
            },
        )
        assert status == 201
        project_id = created["id"]
        assert created["status"] in {"idle", "running"}
        assert "living" in created
        assert "beliefs" in created["living"]

        status, listed, _ = harness.request("GET", "/api/v1/projects")
        assert status == 200
        assert any(row["id"] == project_id for row in listed["projects"])

        status, started, _ = harness.request("POST", f"/api/v1/projects/{project_id}/start")
        assert status == 200
        assert started["status"] == "running"
        assert llm.entered.wait(timeout=3)

        releaser = threading.Thread(target=lambda: (time.sleep(0.2), llm.release.set()), daemon=True)
        releaser.start()
        status, stopped, _ = harness.request("POST", f"/api/v1/projects/{project_id}/stop")
        assert status == 200
        llm.release.set()
        releaser.join(timeout=2)
        stopped = _wait_status(harness, project_id, {"stopped", "paused", "idle", "completed"})
        assert stopped["status"] in {"stopped", "paused", "idle", "completed"}

        llm.entered.clear()
        llm.release.set()
        status, continued, _ = harness.request("POST", f"/api/v1/projects/{project_id}/continue")
        assert status == 200
        finished = _wait_status(harness, project_id, {"completed", "idle", "stopped", "paused"})
        assert finished["current_cycle"] >= 1
        detail_status, detail, _ = harness.request("GET", f"/api/v1/projects/{project_id}")
        assert detail_status == 200
        assert "searches" in detail
        assert "telemetry" in detail
        assert "report" in detail["living"]
        for key in (
            "elapsed_seconds",
            "tokens_burned",
            "prompt_tokens",
            "completion_tokens",
            "error_rate",
            "blockers",
        ):
            assert key in detail
    finally:
        llm.release.set()
        harness.close()


def test_bind_refuses_non_loopback(tmp_path: Path) -> None:
    try:
        build_api_server(host="0.0.0.0", port=0, projects_dir=str(tmp_path / "projects"))
        raise AssertionError("expected non-loopback bind to fail")
    except ValueError as exc:
        assert "loopback" in str(exc).lower() or "non-loopback" in str(exc).lower()
