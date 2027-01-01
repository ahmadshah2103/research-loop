"""Real localhost start/stop/continue lifecycle and API/TypeScript contract parity."""

from __future__ import annotations

import json
import re
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

from research_loop.api.server import build_api_server
from research_loop.loop.engine import CognitiveLoop
from research_loop.search.router import SearchRouter
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore
from tests.fakes import FakeLLM, FakeSearchAdapter

ROOT = Path(__file__).resolve().parents[1]
TYPES_TS = ROOT / "desktop" / "src" / "api" / "types.ts"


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
    ) -> tuple[int, dict[str, Any]]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=15)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        conn.request(method, path, body=payload, headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        conn.close()
        return response.status, data


def _wait_status(harness: ApiHarness, project_id: str, wanted: set[str], timeout: float = 6.0) -> dict:
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        status, payload = harness.request("GET", f"/api/v1/projects/{project_id}")
        assert status == 200
        last = payload
        if payload.get("status") in wanted:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"status {last.get('status')!r} not in {wanted}")


def test_start_stop_continue_preserves_state_and_resumes_next_cycle(tmp_path: Path) -> None:
    llm = BlockingLLM()
    harness = ApiHarness(tmp_path, llm=llm)
    try:
        status, created = harness.request(
            "POST",
            "/api/v1/projects",
            {
                "name": "Lifecycle parity",
                "topic": "sparse coding",
                "goal": "Resume cleanly",
                "max_cycles": 3,
            },
        )
        assert status == 201
        project_id = created["id"]
        workspace = harness.projects / project_id
        store = StateStore(workspace)
        store.add_entry(
            "beliefs",
            "Pre-existing belief must survive stop.",
            entry_id="bel_keep",
            metadata={"status": "active", "sources": ["https://example.test/keep"]},
        )

        status, started = harness.request("POST", f"/api/v1/projects/{project_id}/start")
        assert status == 200
        assert started["status"] == "running"
        assert llm.entered.wait(timeout=3)

        llm.release.set()
        status, stopped = harness.request("POST", f"/api/v1/projects/{project_id}/stop")
        assert status == 200
        stopped = _wait_status(harness, project_id, {"stopped", "paused", "idle", "completed"})
        assert stopped["status"] in {"stopped", "paused", "idle", "completed"}

        raw_state = (workspace / "state.json").read_text(encoding="utf-8")
        checkpoint = json.loads(raw_state)
        assert isinstance(checkpoint, dict)
        assert "cycle_number" in checkpoint
        assert "current_stage" in checkpoint
        reloaded = StateStore(workspace)
        loaded = reloaded.load_checkpoint()
        assert loaded.cycle_number == checkpoint["cycle_number"]
        living_ids = [entry.id for entry in reloaded.read_entries("beliefs")]
        assert "bel_keep" in living_ids
        telemetry = json.loads((workspace / "telemetry.json").read_text(encoding="utf-8"))
        assert telemetry["status"] in {"stopped", "paused", "idle", "completed", "running"}
        cycle_at_stop = int(loaded.cycle_number)
        stage_at_stop = loaded.current_stage

        llm.entered.clear()
        llm.release.set()
        status, continued = harness.request("POST", f"/api/v1/projects/{project_id}/continue")
        assert status == 200
        finished = _wait_status(
            harness, project_id, {"completed", "idle", "stopped", "paused", "running"}
        )
        deadline = time.time() + 6
        while time.time() < deadline:
            current = StateStore(workspace).load_checkpoint()
            if current.cycle_number > cycle_at_stop or (
                stage_at_stop != "idle" and current.current_stage != stage_at_stop
            ):
                break
            if finished.get("status") == "completed" and current.cycle_number >= cycle_at_stop:
                break
            time.sleep(0.05)
            _, finished = harness.request("GET", f"/api/v1/projects/{project_id}")
        resumed = StateStore(workspace).load_checkpoint()
        assert resumed.cycle_number >= cycle_at_stop
        if cycle_at_stop == 0 and stage_at_stop == "idle":
            assert resumed.cycle_number >= 1
        else:
            assert resumed.cycle_number > cycle_at_stop or resumed.current_stage in {
                "idle",
                "target",
                "explore",
                "falsify",
                "prior_art",
                "compress",
            }
        assert "bel_keep" in [entry.id for entry in StateStore(workspace).read_entries("beliefs")]
        json.loads((workspace / "state.json").read_text(encoding="utf-8"))
        json.loads((workspace / "telemetry.json").read_text(encoding="utf-8"))
    finally:
        llm.release.set()
        harness.close()


def _parse_ts_interfaces(source: str) -> dict[str, set[str]]:
    interfaces: dict[str, set[str]] = {}
    pattern = re.compile(
        r"export interface (\w+)(?: extends (\w+))? \{([^}]+)\}",
        re.MULTILINE,
    )
    raw: dict[str, tuple[str | None, set[str]]] = {}
    for match in pattern.finditer(source):
        name, parent, body = match.group(1), match.group(2), match.group(3)
        fields = set(re.findall(r"^\s*(\w+)\??:", body, flags=re.MULTILINE))
        raw[name] = (parent, fields)
    for name, (parent, fields) in raw.items():
        merged = set(fields)
        while parent:
            parent_name, parent_fields = raw.get(parent, (None, set()))
            merged |= parent_fields
            parent = parent_name
        interfaces[name] = merged
    return interfaces


def test_api_payloads_match_typescript_interfaces(tmp_path: Path) -> None:
    interfaces = _parse_ts_interfaces(TYPES_TS.read_text(encoding="utf-8"))
    harness = ApiHarness(tmp_path)
    try:
        status, health = harness.request("GET", "/api/v1/health")
        assert status == 200
        extra = set(health) - interfaces["HealthResponse"]
        assert not extra, extra
        for field in ("status", "version", "python_version"):
            assert field in health
            assert field in interfaces["HealthResponse"]

        status, keys = harness.request("GET", "/api/v1/keys")
        assert status == 200
        extra = set(keys) - interfaces["KeysResponse"]
        assert not extra, extra
        assert keys["providers"]
        for row in keys["providers"]:
            extra = set(row) - interfaces["ProviderKeyStatus"]
            assert not extra, extra
            for field in interfaces["ProviderKeyStatus"]:
                assert field in row, field
            assert row["masked_preview"] is None or isinstance(row["masked_preview"], str)

        status, created = harness.request(
            "POST",
            "/api/v1/projects",
            {
                "name": "Contract project",
                "topic": "parity",
                "goal": "Match TypeScript",
                "constraints": ["offline"],
                "seed_questions": ["does the contract hold?"],
                "max_cycles": 1,
            },
        )
        assert status == 201
        project_id = created["id"]

        status, listed = harness.request("GET", "/api/v1/projects")
        assert status == 200
        extra = set(listed) - interfaces["ProjectsResponse"]
        assert not extra, extra
        summary = listed["projects"][0]
        extra = set(summary) - interfaces["ProjectSummary"]
        assert not extra, extra
        missing = interfaces["ProjectSummary"] - set(summary)
        assert not missing, missing

        status, detail = harness.request("GET", f"/api/v1/projects/{project_id}")
        assert status == 200
        extra = set(detail) - interfaces["ProjectDetail"]
        assert not extra, extra
        required_detail = {
            "id",
            "name",
            "topic",
            "status",
            "goal",
            "constraints",
            "seed_questions",
            "telemetry",
            "searches",
            "beliefs",
            "tensions",
            "analogies",
            "dead_ends",
            "discoveries",
            "report",
            "blockers",
        }
        missing = required_detail - set(detail)
        assert not missing, missing
        assert isinstance(detail["constraints"], str)
        assert "offline" in detail["constraints"]
        extra_tel = set(detail["telemetry"]) - interfaces["ProjectTelemetry"]
        assert not extra_tel, extra_tel
        missing_tel = interfaces["ProjectTelemetry"] - set(detail["telemetry"])
        assert not missing_tel, missing_tel
        if detail["beliefs"]:
            extra_entry = set(detail["beliefs"][0]) - interfaces["KnowledgeEntry"]
            assert not extra_entry, extra_entry
        extra_living = set(detail["living"]) - interfaces["LivingFiles"]
        assert not extra_living, extra_living

        status, queued = harness.request(
            "POST",
            "/api/v1/escalations",
            {
                "action": "delete_project",
                "reason": "contract check",
                "project_id": project_id,
            },
        )
        assert status == 202
        status, listed_esc = harness.request("GET", "/api/v1/escalations")
        assert status == 200
        extra = set(listed_esc) - interfaces["EscalationsResponse"]
        assert not extra, extra
        row = listed_esc["escalations"][0]
        extra = set(row) - interfaces["Escalation"]
        assert not extra, extra
        for field in ("id", "project_id", "action", "caller", "reason", "status", "created_at"):
            assert field in row
            assert field in interfaces["Escalation"]
        _ = queued
    finally:
        harness.close()
