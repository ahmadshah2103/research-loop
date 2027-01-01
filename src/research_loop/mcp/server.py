"""MCP JSON-RPC 2.0 server over stdio with anti-destruction guardrails."""

from __future__ import annotations

import json
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from research_loop import __version__
from research_loop.api.projects import ProjectCatalog, default_projects_dir
from research_loop.api.workers import WorkerManager
from research_loop.config.models import LIVING_FILES
from research_loop.escalations import (
    HUMAN_APPROVAL_MESSAGE,
    EscalationQueue,
    is_sensitive_action,
)
from research_loop.experiments.ledger import ExperimentLedger
from research_loop.security import SecurityError, validate_project_id

PROTOCOL_VERSION = "2024-11-05"
DEFAULT_DAEMON = "http://127.0.0.1:8765"

SAFE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_projects",
        "description": "List local research projects and their telemetry status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_project_status",
        "description": "Get cycle, stage, tokens, error rate, blockers, and run status for one project.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "get_project_results",
        "description": (
            "Read beliefs, tensions, analogies, dead_ends, discoveries, report, and search history."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "create_project",
        "description": "Create a research project. Does not start the loop.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "topic": {"type": "string"},
                "goal": {"type": "string"},
                "constraints": {"type": "array", "items": {"type": "string"}},
                "seed_questions": {"type": "array", "items": {"type": "string"}},
                "max_cycles": {"type": "integer"},
            },
            "required": ["name", "topic", "goal"],
        },
    },
    {
        "name": "start_project",
        "description": "Start a project's background research worker.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "stop_project",
        "description": "Request a graceful stop of a running project.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "continue_project",
        "description": "Resume a stopped or paused project.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "request_escalation",
        "description": (
            "Queue a sensitive action for human approval. Never executes deletes, "
            "state wipes, API-key changes, constraint edits, or shell commands."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "reason": {"type": "string"},
                "project_id": {"type": "string"},
            },
            "required": ["action", "reason"],
        },
    },
    {
        "name": "list_experiments",
        "description": "Read-only list of experiment runs, summary counts, and the current Pareto frontier.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "get_experiment_frontier",
        "description": "Read-only Pareto frontier of measured experiment runs for one project.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
        },
    },
]


class McpServer:
    def __init__(
        self,
        *,
        projects_dir: str | None = None,
        daemon_url: str = DEFAULT_DAEMON,
        catalog: ProjectCatalog | None = None,
        workers: WorkerManager | None = None,
        escalations: EscalationQueue | None = None,
        prefer_daemon: bool = True,
    ) -> None:
        self.projects_dir = projects_dir or str(default_projects_dir())
        self.daemon_url = daemon_url.rstrip("/")
        self.catalog = catalog or ProjectCatalog(self.projects_dir)
        self.workers = workers or WorkerManager(self.catalog)
        self.escalations = escalations or EscalationQueue(projects_dir=self.catalog.root)
        self.prefer_daemon = prefer_daemon

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return _error(None, -32600, "invalid request")
        method = str(message.get("method") or "")
        msg_id = message.get("id")
        if method.startswith("notifications/") or msg_id is None and method:
            return None
        try:
            if method == "initialize":
                return _result(
                    msg_id,
                    {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {"tools": {}, "resources": {}},
                        "serverInfo": {"name": "research-loop", "version": __version__},
                    },
                )
            if method == "ping":
                return _result(msg_id, {})
            if method == "tools/list":
                return _result(msg_id, {"tools": SAFE_TOOLS})
            if method == "tools/call":
                params = message.get("params") or {}
                return _result(msg_id, self._call_tool(params))
            if method == "resources/list":
                return _result(msg_id, {"resources": self._list_resources()})
            if method == "resources/read":
                params = message.get("params") or {}
                return _result(msg_id, self._read_resource(str(params.get("uri") or "")))
            return _error(msg_id, -32601, f"method not found: {method}")
        except SecurityError as exc:
            return _error(msg_id, -32000, str(exc))
        except FileNotFoundError as exc:
            return _error(msg_id, -32004, str(exc))
        except Exception as exc:  # noqa: BLE001
            return _error(msg_id, -32000, str(exc))

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        if is_sensitive_action(name) or name not in {tool["name"] for tool in SAFE_TOOLS}:
            queued = self.escalations.refuse_and_queue(
                action=name or "unknown",
                reason=f"MCP client attempted unavailable or sensitive tool {name!r}",
                caller="mcp",
                project_id=_optional_project_id(arguments.get("project_id")),
                payload=arguments,
            )
            return _tool_text(queued, is_error=True)
        handler = getattr(self, f"_tool_{name}")
        payload = handler(arguments)
        return _tool_text(payload)

    def _tool_list_projects(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        remote = self._daemon("GET", "/api/v1/projects")
        if remote is not None:
            return remote
        return {"projects": self.catalog.list_projects()}

    def _tool_get_project_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        project_id = validate_project_id(str(arguments.get("project_id") or ""))
        remote = self._daemon("GET", f"/api/v1/projects/{project_id}")
        if remote is not None:
            return {key: remote.get(key) for key in remote if key != "living"}
        return self.catalog.summary(project_id)

    def _tool_get_project_results(self, arguments: dict[str, Any]) -> dict[str, Any]:
        project_id = validate_project_id(str(arguments.get("project_id") or ""))
        remote = self._daemon("GET", f"/api/v1/projects/{project_id}")
        detail = remote if remote is not None else self.catalog.detail(project_id)
        living = detail.get("living") or {}
        return {
            "id": detail.get("id"),
            "status": detail.get("status"),
            "beliefs": living.get("beliefs", ""),
            "tensions": living.get("tensions", ""),
            "analogies": living.get("analogies", ""),
            "dead_ends": living.get("dead_ends", ""),
            "discoveries": living.get("discoveries", ""),
            "report": living.get("report", ""),
            "searches": detail.get("searches") or [],
        }

    def _tool_create_project(self, arguments: dict[str, Any]) -> dict[str, Any]:
        remote = self._daemon("POST", "/api/v1/projects", arguments)
        if remote is not None:
            return remote
        return self.catalog.create(
            name=str(arguments.get("name") or ""),
            topic=str(arguments.get("topic") or ""),
            goal=str(arguments.get("goal") or ""),
            constraints=list(arguments.get("constraints") or []),
            seed_questions=list(arguments.get("seed_questions") or []),
            max_cycles=arguments.get("max_cycles"),
        )

    def _tool_start_project(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._project_action(arguments, "start")

    def _tool_stop_project(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._project_action(arguments, "stop")

    def _tool_continue_project(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._project_action(arguments, "continue")

    def _tool_list_experiments(self, arguments: dict[str, Any]) -> dict[str, Any]:
        project_id = validate_project_id(str(arguments.get("project_id") or ""))
        remote = self._daemon("GET", f"/api/v1/projects/{project_id}/experiments")
        if remote is not None:
            return remote
        workspace = self.catalog.project_dir(project_id)
        if not workspace.is_dir():
            raise FileNotFoundError(f"project {project_id!r} not found")
        return ExperimentLedger(workspace).summary()

    def _tool_get_experiment_frontier(self, arguments: dict[str, Any]) -> dict[str, Any]:
        payload = self._tool_list_experiments(arguments)
        return {
            "frontier": payload.get("frontier") or [],
            "summary": payload.get("summary") or {},
        }

    def _tool_request_escalation(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action = str(arguments.get("action") or "")
        reason = str(arguments.get("reason") or "")
        project_id = _optional_project_id(arguments.get("project_id"))
        remote = self._daemon(
            "POST",
            "/api/v1/escalations",
            {
                "action": action,
                "reason": reason,
                "project_id": project_id,
                "caller": "mcp",
            },
        )
        if remote is not None:
            remote.setdefault("message", HUMAN_APPROVAL_MESSAGE)
            remote.setdefault("executed", False)
            return remote
        return self.escalations.refuse_and_queue(
            action=action,
            reason=reason,
            caller="mcp",
            project_id=project_id,
            payload=arguments,
        )

    def _project_action(self, arguments: dict[str, Any], action: str) -> dict[str, Any]:
        project_id = validate_project_id(str(arguments.get("project_id") or ""))
        remote = self._daemon("POST", f"/api/v1/projects/{project_id}/{action}")
        if remote is not None:
            return remote
        if action == "start":
            return self.workers.start(project_id)
        if action == "stop":
            return self.workers.stop(project_id)
        return self.workers.continue_(project_id)

    def _list_resources(self) -> list[dict[str, Any]]:
        resources: list[dict[str, Any]] = []
        for project in self.catalog.list_projects():
            project_id = project["id"]
            for name in (*LIVING_FILES, "report"):
                resources.append(
                    {
                        "uri": f"research-loop://projects/{project_id}/{name}",
                        "name": f"{project_id}/{name}",
                        "mimeType": "text/markdown",
                    }
                )
        return resources

    def _read_resource(self, uri: str) -> dict[str, Any]:
        prefix = "research-loop://projects/"
        if not uri.startswith(prefix):
            raise SecurityError("unsupported resource URI")
        rest = uri[len(prefix) :]
        parts = [part for part in rest.split("/") if part]
        if len(parts) != 2:
            raise SecurityError("resource URI must be research-loop://projects/{id}/{name}")
        project_id = validate_project_id(parts[0])
        name = parts[1]
        detail = self.catalog.detail(project_id)
        living = detail.get("living") or {}
        if name not in living:
            raise FileNotFoundError(f"unknown resource {name!r}")
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "text/markdown",
                    "text": living.get(name) or "",
                }
            ]
        }

    def _daemon(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if not self.prefer_daemon:
            return None
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(
            self.daemon_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urlopen(request, timeout=2) as response:
                raw = response.read().decode("utf-8")
                payload = json.loads(raw) if raw else {}
                return payload if isinstance(payload, dict) else {"result": payload}
        except HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                payload = {"error": str(exc)}
            if isinstance(payload, dict):
                raise RuntimeError(str(payload.get("error") or exc)) from exc
            raise
        except (URLError, TimeoutError, OSError, json.JSONDecodeError):
            return None


def serve_mcp(
    *,
    projects_dir: str | None = None,
    daemon_url: str = DEFAULT_DAEMON,
    stdin: Any = None,
    stdout: Any = None,
) -> int:
    server = McpServer(projects_dir=projects_dir, daemon_url=daemon_url)
    inbound = stdin or sys.stdin
    outbound = stdout or sys.stdout
    while True:
        message = _read_message(inbound)
        if message is None:
            return 0
        reply = server.handle(message)
        if reply is not None:
            _write_message(outbound, reply)


def _tool_text(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "isError": is_error,
        "structuredContent": payload,
    }


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _optional_project_id(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return validate_project_id(str(value))


def _read_message(stream: Any) -> dict[str, Any] | None:
    header = stream.readline()
    if header == "":
        return None
    if header.lower().startswith("content-length:"):
        length = int(header.split(":", 1)[1].strip())
        while True:
            line = stream.readline()
            if line in {"", "\n", "\r\n"}:
                break
        raw = stream.read(length)
        return json.loads(raw)
    text = header.strip()
    if not text:
        return _read_message(stream)
    return json.loads(text)


def _write_message(stream: Any, payload: dict[str, Any]) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    stream.flush()
