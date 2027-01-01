"""ThreadingHTTPServer control plane bound to loopback by default."""

from __future__ import annotations

import json
import logging
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlparse

from research_loop import __version__
from research_loop.api.cors import (
    MUTATING_METHODS,
    cors_headers,
    cors_origin_allowed,
    mutating_request_allowed,
)
from research_loop.api.projects import ProjectCatalog
from research_loop.api.workers import LoopFactory, WorkerManager
from research_loop.config.keystore import public_key_status, save_provider_keys
from research_loop.config.secrets import redact_secrets
from research_loop.doctor import run_doctor
from research_loop.escalations import EscalationQueue
from research_loop.experiments.ledger import ExperimentLedger
from research_loop.experiments.models import ExperimentSpec
from research_loop.experiments.runner import run_experiment
from research_loop.keys import validate_provider_keys
from research_loop.security import SecurityError, assert_bind_host, validate_project_id

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 1_000_000


class ResearchLoopAPIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        catalog: ProjectCatalog,
        workers: WorkerManager,
        escalations: EscalationQueue | None = None,
    ) -> None:
        super().__init__(address, ResearchLoopAPIHandler)
        self.catalog = catalog
        self.workers = workers
        self.escalations = escalations or EscalationQueue(projects_dir=catalog.root)


class ResearchLoopAPIHandler(BaseHTTPRequestHandler):
    server: ResearchLoopAPIServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        logger.info("%s - %s", self.address_string(), redact_secrets(format % args))

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204, b"", content_type="text/plain")

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        try:
            if method in MUTATING_METHODS and not mutating_request_allowed(
                host=self.headers.get("Host"),
                origin=self.headers.get("Origin"),
            ):
                self._json(403, {"error": "mutating requests require a loopback Host and allowed Origin"})
                return
            path = urlparse(self.path).path
            if path != "/" and path.endswith("/"):
                path = path.rstrip("/")
            if method == "GET" and path in {"/health", "/api/v1/health"}:
                self._json(
                    200,
                    {
                        "status": "ok",
                        "version": __version__,
                        "python_version": sys.version.split()[0],
                    },
                )
                return
            if method == "GET" and path in {"/doctor", "/api/v1/doctor"}:
                host, port = self.server.server_address[:2]
                report = run_doctor(host=str(host), port=int(port))
                self._json(200, report.to_dict())
                return
            if path == "/api/v1/keys" and method == "GET":
                self._json(200, {"providers": public_key_status()})
                return
            if path == "/api/v1/keys" and method == "PUT":
                body = self._read_json()
                provider = str(body.get("provider") or "")
                keys = body.get("api_keys")
                if not isinstance(keys, list):
                    raise ValueError("api_keys must be a list of strings")
                save_provider_keys(provider, [str(item) for item in keys])
                self._json(200, {"providers": public_key_status()})
                return
            if path in {"/api/v1/keys/validate", "/keys/validate"} and method == "POST":
                body = self._read_json()
                provider = str(body.get("provider") or "")
                keys = body.get("api_keys")
                if not isinstance(keys, list):
                    raise ValueError("api_keys must be a list of strings")
                result = validate_provider_keys(provider, [str(item) for item in keys])
                self._json(200 if result.get("ok") else 400, result)
                return
            if path == "/api/v1/escalations" and method == "GET":
                self._json(200, {"escalations": self.server.escalations.list()})
                return
            if path == "/api/v1/escalations" and method == "POST":
                body = self._read_json()
                queued = self.server.escalations.refuse_and_queue(
                    action=str(body.get("action") or ""),
                    reason=str(body.get("reason") or ""),
                    caller=str(body.get("caller") or "api"),
                    project_id=(str(body["project_id"]) if body.get("project_id") else None),
                    payload=body,
                )
                self._json(202, queued)
                return
            escalation_id, escalation_action = _parse_escalation_path(path)
            if escalation_id is not None:
                if method == "POST" and escalation_action == "resolve":
                    body = self._read_json()
                    resolved = self.server.escalations.resolve(
                        escalation_id, str(body.get("decision") or "")
                    )
                    if resolved.get("decision") == "approve":
                        _apply_approved_escalation(self.server, resolved)
                    self._json(200, resolved)
                    return
                self._json(404, {"error": "not found"})
                return
            if path == "/api/v1/projects" and method == "GET":
                self._json(200, {"projects": self.server.catalog.list_projects()})
                return
            if path == "/api/v1/projects" and method == "POST":
                body = self._read_json()
                created = self.server.catalog.create(
                    name=str(body.get("name") or ""),
                    topic=str(body.get("topic") or ""),
                    goal=str(body.get("goal") or ""),
                    constraints=_string_list(body.get("constraints")),
                    seed_questions=_string_list(body.get("seed_questions")),
                    max_cycles=_optional_int(body.get("max_cycles")),
                    project_id=(str(body["id"]) if body.get("id") else None),
                )
                self._json(201, created)
                return
            project_id, action = _parse_project_path(path)
            if project_id is None:
                self._json(404, {"error": "not found"})
                return
            if method == "GET" and action is None:
                self._json(200, self.server.catalog.detail(project_id))
                return
            if method == "POST" and action == "start":
                self._json(200, self.server.workers.start(project_id))
                return
            if method == "POST" and action == "stop":
                self._json(200, self.server.workers.stop(project_id))
                return
            if method == "POST" and action == "continue":
                self._json(200, self.server.workers.continue_(project_id))
                return
            if method == "GET" and action == "experiments":
                workspace = self.server.catalog.project_dir(project_id)
                if not workspace.is_dir():
                    raise FileNotFoundError(f"project {project_id!r} not found")
                self._json(200, ExperimentLedger(workspace).summary())
                return
            if method == "POST" and action == "experiments/run":
                workspace = self.server.catalog.project_dir(project_id)
                if not workspace.is_dir():
                    raise FileNotFoundError(f"project {project_id!r} not found")
                body = self._read_json()
                spec_payload = body.get("spec") if isinstance(body.get("spec"), dict) else body
                spec = ExperimentSpec.from_dict(spec_payload)
                run = run_experiment(
                    workspace,
                    spec,
                    escalations=self.server.escalations,
                    caller="api",
                    project_id=project_id,
                )
                self._json(200, {"run": run.to_dict(), **ExperimentLedger(workspace).summary()})
                return
            self._json(404, {"error": "not found"})
        except SecurityError as exc:
            self._json(400, {"error": str(exc)})
        except FileNotFoundError as exc:
            self._json(404, {"error": str(exc)})
        except FileExistsError as exc:
            self._json(409, {"error": str(exc)})
        except RuntimeError as exc:
            self._json(409, {"error": str(exc)})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            logger.exception("API request failed")
            self._json(500, {"error": redact_secrets(str(exc))})

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("request body is too large")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("request body must be JSON") from exc
        if not isinstance(data, dict):
            raise ValueError("request body must be a JSON object")
        return data

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, content_type="application/json; charset=utf-8")

    def _send(self, status: int, body: bytes, *, content_type: str) -> None:
        origin = self.headers.get("Origin")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in cors_headers(origin).items():
            if key == "Access-Control-Allow-Origin" and not cors_origin_allowed(origin):
                continue
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)


def _parse_escalation_path(path: str) -> tuple[str | None, str | None]:
    prefix = "/api/v1/escalations/"
    if not path.startswith(prefix):
        return None, None
    rest = unquote(path[len(prefix) :])
    parts = [part for part in rest.split("/") if part]
    if not parts:
        return None, None
    if any(part in {".", ".."} for part in parts):
        raise SecurityError("invalid escalation id")
    escalation_id = parts[0]
    if not escalation_id.replace("_", "").isalnum():
        raise SecurityError("invalid escalation id")
    if len(parts) == 1:
        return escalation_id, None
    if len(parts) == 2:
        return escalation_id, parts[1]
    raise SecurityError("unknown escalation action")


def _apply_approved_escalation(server: ResearchLoopAPIServer, record: dict[str, Any]) -> None:
    action = str(record.get("action") or "")
    project_id = record.get("project_id")
    if action == "delete_project" and project_id:
        server.workers.stop(str(project_id))
        server.catalog.delete_project(str(project_id))
        return
    if action in {"reset_state", "wipe_state"} and project_id:
        server.workers.stop(str(project_id))
        server.catalog.reset_state(str(project_id))
        return
    # API-key changes, constraint edits, shell, and file overwrites stay manual.


def _parse_project_path(path: str) -> tuple[str | None, str | None]:
    prefix = None
    for candidate in ("/api/v1/projects/", "/api/projects/"):
        if path.startswith(candidate):
            prefix = candidate
            break
    if prefix is None:
        return None, None
    rest = unquote(path[len(prefix) :])
    if not rest:
        return None, None
    parts = [part for part in rest.split("/") if part != ""]
    if not parts:
        return None, None
    if any(part in {".", ".."} for part in parts):
        raise SecurityError("project_id must be a simple slug")
    project_id = validate_project_id(parts[0])
    if len(parts) == 1:
        return project_id, None
    if len(parts) == 2 and parts[1] in {"start", "stop", "continue", "experiments"}:
        return project_id, parts[1]
    if len(parts) == 3 and parts[1] == "experiments" and parts[2] == "run":
        return project_id, "experiments/run"
    raise SecurityError("unknown project action")


def _string_list(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    raise ValueError("expected a list of strings")


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    number = int(value)
    if number < 1:
        raise ValueError("max_cycles must be >= 1")
    return number


def build_api_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    projects_dir: str | None = None,
    allow_non_loopback: bool = False,
    loop_factory: LoopFactory | None = None,
) -> ResearchLoopAPIServer:
    bind_host = assert_bind_host(host, allow_non_loopback=allow_non_loopback)
    catalog = ProjectCatalog(projects_dir)
    workers = WorkerManager(catalog, loop_factory=loop_factory)
    escalations = EscalationQueue(projects_dir=catalog.root)
    server = ResearchLoopAPIServer((bind_host, int(port)), catalog, workers, escalations)
    server.timeout = 0.5
    return server


def serve_api(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    projects_dir: str | None = None,
    allow_non_loopback: bool = False,
    loop_factory: LoopFactory | None = None,
    stop_event: Any = None,
) -> ResearchLoopAPIServer:
    server = build_api_server(
        host=host,
        port=port,
        projects_dir=projects_dir,
        allow_non_loopback=allow_non_loopback,
        loop_factory=loop_factory,
    )
    try:
        while stop_event is None or not stop_event.is_set():
            server.handle_request()
    finally:
        server.workers.stop_all()
        server.server_close()
    return server
