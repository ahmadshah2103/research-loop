"""Human-escalation queue for sensitive or destructive actions."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from research_loop.api.projects import default_projects_dir
from research_loop.config.secrets import redact_secrets
from research_loop.security import SecurityError, validate_project_id
from research_loop.state.atomic import atomic_write_text

SENSITIVE_ACTIONS = {
    "delete_project",
    "wipe_state",
    "reset_state",
    "overwrite_files",
    "run_shell",
    "read_api_keys",
    "write_api_keys",
    "modify_api_keys",
    "edit_constraints",
    "edit_active_constraints",
}
VALID_DECISIONS = {"approve", "deny"}
VALID_STATUSES = {"pending", "approved", "denied"}
_LOCK = threading.Lock()

HUMAN_APPROVAL_MESSAGE = (
    "Human approval is required in the Research Loop desktop app or CLI "
    "(`research-loop escalations`) before this action can run. "
    "The request was queued as a pending escalation and was not executed."
)


def default_escalations_path(projects_dir: str | Path | None = None) -> Path:
    root = Path(projects_dir) if projects_dir is not None else default_projects_dir()
    return root.parent / "escalations.json" if root.name == "projects" else root / "escalations.json"


def _now_iso() -> str:
    return datetime.now(tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class EscalationQueue:
    def __init__(self, path: str | Path | None = None, *, projects_dir: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_escalations_path(projects_dir)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({"escalations": []})

    def list(self, *, status: str | None = None) -> list[dict[str, Any]]:
        rows = self._read()
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return rows

    def get(self, escalation_id: str) -> dict[str, Any]:
        for row in self._read():
            if row.get("id") == escalation_id:
                return row
        raise FileNotFoundError(f"escalation {escalation_id!r} not found")

    def enqueue(
        self,
        *,
        action: str,
        reason: str,
        caller: str = "mcp",
        project_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        action_name = str(action or "").strip().lower().replace("-", "_").replace(" ", "_")
        if not action_name:
            raise ValueError("action is required")
        if project_id:
            project_id = validate_project_id(project_id)
        record = {
            "id": f"esc_{uuid.uuid4().hex[:12]}",
            "status": "pending",
            "action": action_name,
            "reason": redact_secrets(str(reason or "").strip() or "sensitive action requested"),
            "caller": str(caller or "unknown"),
            "project_id": project_id,
            "payload": _safe_payload(payload or {}),
            "created_at": _now_iso(),
            "resolved_at": None,
            "decision": None,
        }
        with _LOCK:
            rows = self._read()
            rows.append(record)
            self._write({"escalations": rows})
        return record

    def resolve(self, escalation_id: str, decision: str) -> dict[str, Any]:
        choice = str(decision or "").strip().lower()
        if choice not in VALID_DECISIONS:
            raise ValueError('decision must be "approve" or "deny"')
        with _LOCK:
            rows = self._read()
            found: dict[str, Any] | None = None
            for row in rows:
                if row.get("id") == escalation_id:
                    found = row
                    break
            if found is None:
                raise FileNotFoundError(f"escalation {escalation_id!r} not found")
            if found.get("status") != "pending":
                raise ValueError(f"escalation {escalation_id!r} is already {found.get('status')}")
            found["status"] = "approved" if choice == "approve" else "denied"
            found["decision"] = choice
            found["resolved_at"] = _now_iso()
            self._write({"escalations": rows})
            return dict(found)

    def refuse_and_queue(
        self,
        *,
        action: str,
        reason: str,
        caller: str = "mcp",
        project_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        record = self.enqueue(
            action=action,
            reason=reason,
            caller=caller,
            project_id=project_id,
            payload=payload,
        )
        return {
            "executed": False,
            "queued": True,
            "escalation": record,
            "message": HUMAN_APPROVAL_MESSAGE,
        }

    def _read(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        rows = raw.get("escalations") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return []
        return [dict(item) for item in rows if isinstance(item, dict)]

    def _write(self, payload: dict[str, Any]) -> None:
        atomic_write_text(self.path, json.dumps(payload, indent=2, sort_keys=True) + "\n")


def is_sensitive_action(action: str | None) -> bool:
    name = str(action or "").strip().lower().replace("-", "_").replace(" ", "_")
    if name in SENSITIVE_ACTIONS:
        return True
    return any(token in name for token in ("delete", "wipe", "destroy", "shell", "api_key", "secret"))


def _safe_payload(payload: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in payload.items():
        lowered = str(key).lower()
        if any(token in lowered for token in ("key", "secret", "token", "password")):
            cleaned[str(key)] = "[redacted]"
            continue
        if isinstance(value, dict):
            cleaned[str(key)] = _safe_payload(value)
        else:
            cleaned[str(key)] = value
    return cleaned


def require_safe_mcp_tool(name: str) -> str:
    tool = str(name or "").strip()
    if is_sensitive_action(tool):
        raise SecurityError(f"MCP tool {tool!r} is not available")
    return tool
