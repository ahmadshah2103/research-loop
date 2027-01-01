"""MCP JSON-RPC tools, blocked destructive attempts, escalations, and snapshots."""

from __future__ import annotations

import json
from pathlib import Path

from research_loop.cli import main
from research_loop.escalations import EscalationQueue
from research_loop.loop.engine import CognitiveLoop
from research_loop.mcp.server import SAFE_TOOLS, McpServer
from research_loop.search.router import SearchRouter
from research_loop.state.snapshots import snapshot_dir
from research_loop.state.store import StateStore
from tests.fakes import FakeLLM, FakeSearchAdapter
from tests.test_api import ApiHarness


def _server(tmp_path: Path) -> McpServer:
    return McpServer(projects_dir=str(tmp_path / "projects"), prefer_daemon=False)


def _rpc(server: McpServer, method: str, params: dict | None = None, msg_id: int = 1) -> dict:
    message = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    reply = server.handle(message)
    assert reply is not None
    return reply


def test_mcp_initialize_and_tools_list_excludes_destructive_tools(tmp_path: Path) -> None:
    server = _server(tmp_path)
    init = _rpc(
        server,
        "initialize",
        {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test"}},
    )
    assert init["result"]["serverInfo"]["name"] == "research-loop"
    listed = _rpc(server, "tools/list")
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert names == {tool["name"] for tool in SAFE_TOOLS}
    for banned in (
        "delete_project",
        "wipe_state",
        "overwrite_files",
        "run_shell",
        "read_api_keys",
        "write_api_keys",
    ):
        assert banned not in names


def test_mcp_create_status_results_and_resources(tmp_path: Path) -> None:
    server = _server(tmp_path)
    created = _rpc(
        server,
        "tools/call",
        {
            "name": "create_project",
            "arguments": {
                "name": "MCP lab",
                "topic": "sparse coding",
                "goal": "Test inhibition",
                "max_cycles": 1,
            },
        },
    )
    payload = created["result"]["structuredContent"]
    project_id = payload["id"]
    status = _rpc(
        server,
        "tools/call",
        {"name": "get_project_status", "arguments": {"project_id": project_id}},
    )
    assert status["result"]["structuredContent"]["id"] == project_id
    results = _rpc(
        server,
        "tools/call",
        {"name": "get_project_results", "arguments": {"project_id": project_id}},
    )
    body = results["result"]["structuredContent"]
    for key in ("beliefs", "tensions", "analogies", "dead_ends", "discoveries", "report", "searches"):
        assert key in body
    resources = _rpc(server, "resources/list")
    uris = {item["uri"] for item in resources["result"]["resources"]}
    assert f"research-loop://projects/{project_id}/beliefs" in uris
    read = _rpc(
        server,
        "resources/read",
        {"uri": f"research-loop://projects/{project_id}/beliefs"},
    )
    assert "Beliefs" in read["result"]["contents"][0]["text"]


def test_mcp_destructive_tool_is_refused_and_queued(tmp_path: Path) -> None:
    server = _server(tmp_path)
    created = _rpc(
        server,
        "tools/call",
        {
            "name": "create_project",
            "arguments": {"name": "Keep me", "topic": "safety", "goal": "do not delete"},
        },
    )
    project_id = created["result"]["structuredContent"]["id"]
    refused = _rpc(
        server,
        "tools/call",
        {
            "name": "delete_project",
            "arguments": {"project_id": project_id, "reason": "cleanup"},
        },
    )
    assert refused["result"]["isError"] is True
    queued = refused["result"]["structuredContent"]
    assert queued["executed"] is False
    assert queued["queued"] is True
    assert "Human approval is required" in queued["message"]
    assert (tmp_path / "projects" / project_id).is_dir()
    pending = EscalationQueue(projects_dir=tmp_path / "projects").list(status="pending")
    assert pending
    assert pending[0]["action"] == "delete_project"
    assert pending[0]["caller"] == "mcp"
    assert pending[0]["created_at"]


def test_request_escalation_tool_queues_constraint_edit(tmp_path: Path) -> None:
    server = _server(tmp_path)
    reply = _rpc(
        server,
        "tools/call",
        {
            "name": "request_escalation",
            "arguments": {
                "action": "edit_constraints",
                "reason": "agent wants to drop a safety constraint",
                "project_id": "mcp-lab",
            },
        },
    )
    payload = reply["result"]["structuredContent"]
    assert payload["executed"] is False
    assert payload["escalation"]["status"] == "pending"
    assert payload["escalation"]["action"] == "edit_constraints"


def test_cycle_snapshot_is_append_only_and_survives_living_state_edits(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    store = StateStore(workspace)
    (workspace / "brief.md").write_text("# Brief\n\nSnapshot me.\n", encoding="utf-8")
    loop = CognitiveLoop(
        store,
        FakeLLM(),
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    snap = snapshot_dir(workspace, 1)
    assert snap.is_dir()
    original = (snap / "beliefs.md").read_text(encoding="utf-8")
    (workspace / "beliefs.md").write_text("# Beliefs\n\ncorrupted\n", encoding="utf-8")
    loop.run_cycle()
    assert (snap / "beliefs.md").read_text(encoding="utf-8") == original
    assert snapshot_dir(workspace, 2).is_dir()
    manifest = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["immutable"] is True


def test_api_escalation_queue_and_resolve(tmp_path: Path) -> None:
    harness = ApiHarness(tmp_path)
    try:
        status, created, _ = harness.request(
            "POST",
            "/api/v1/projects",
            {"name": "Escalate me", "topic": "safety", "goal": "queue delete"},
        )
        assert status == 201
        project_id = created["id"]
        status, queued, _ = harness.request(
            "POST",
            "/api/v1/escalations",
            {
                "action": "delete_project",
                "reason": "agent requested delete",
                "project_id": project_id,
                "caller": "mcp",
            },
        )
        assert status == 202
        assert queued["executed"] is False
        escalation_id = queued["escalation"]["id"]
        status, listed, _ = harness.request("GET", "/api/v1/escalations")
        assert status == 200
        assert any(row["id"] == escalation_id for row in listed["escalations"])
        status, denied, _ = harness.request(
            "POST",
            f"/api/v1/escalations/{escalation_id}/resolve",
            {"decision": "deny"},
        )
        assert status == 200
        assert denied["status"] == "denied"
        assert (tmp_path / "projects" / project_id).is_dir()
    finally:
        harness.close()


def test_cli_escalations_lists_pending(tmp_path: Path, capsys) -> None:
    projects = tmp_path / "projects"
    queue = EscalationQueue(projects_dir=projects)
    queue.enqueue(action="reset_state", reason="agent asked to wipe", caller="mcp")
    assert main(["escalations", "--projects-dir", str(projects)]) == 0
    out = capsys.readouterr().out
    assert "reset_state" in out
    assert "pending" in out
