"""Project catalog stored under a local projects directory."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from research_loop.config.models import LIVING_FILES
from research_loop.dossier import generate_dossier
from research_loop.security import SecurityError, safe_join, slugify_project_id, validate_project_id
from research_loop.state.atomic import atomic_write_text
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore

PROJECT_META = "project.json"


def default_projects_dir() -> Path:
    override = os.environ.get("RESEARCH_LOOP_PROJECTS_DIR")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "research-loop" / "projects"
    return Path.home() / ".local" / "share" / "research-loop" / "projects"


def _now_iso() -> str:
    return datetime.now(tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ProjectCatalog:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_projects_dir()
        self.root.mkdir(parents=True, exist_ok=True)

    def project_dir(self, project_id: str) -> Path:
        slug = validate_project_id(project_id)
        return safe_join(self.root, slug)

    def list_projects(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if not self.root.is_dir():
            return rows
        for path in sorted(self.root.iterdir()):
            if not path.is_dir():
                continue
            try:
                slug = validate_project_id(path.name)
            except SecurityError:
                continue
            if not (path / PROJECT_META).is_file() and not (path / "state.json").is_file():
                continue
            rows.append(self.summary(slug))
        return rows

    def create(
        self,
        *,
        name: str,
        topic: str,
        goal: str,
        constraints: list[str] | None = None,
        seed_questions: list[str] | None = None,
        max_cycles: int | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        if not str(name or "").strip():
            raise ValueError("name is required")
        if not str(topic or "").strip():
            raise ValueError("topic is required")
        if not str(goal or "").strip():
            raise ValueError("goal is required")
        slug = validate_project_id(project_id) if project_id else self._unique_slug(name)
        workspace = self.project_dir(slug)
        if workspace.exists() and any(workspace.iterdir()):
            raise FileExistsError(f"project {slug!r} already exists")
        workspace.mkdir(parents=True, exist_ok=True)
        brief = _render_brief(
            topic=topic,
            goal=goal,
            constraints=constraints or [],
            seed_questions=seed_questions or [],
        )
        atomic_write_text(workspace / "brief.md", brief)
        store = StateStore(workspace)
        store.update_checkpoint(metadata={"topic": topic, "brief": str(workspace / "brief.md")})
        TelemetryStore(workspace)
        meta = {
            "id": slug,
            "name": str(name).strip(),
            "topic": str(topic).strip(),
            "goal": str(goal).strip(),
            "constraints": [str(item) for item in (constraints or [])],
            "seed_questions": [str(item) for item in (seed_questions or [])],
            "max_cycles": int(max_cycles) if max_cycles is not None else None,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
        }
        atomic_write_text(workspace / PROJECT_META, json.dumps(meta, indent=2, sort_keys=True) + "\n")
        return self.detail(slug)

    def summary(self, project_id: str) -> dict[str, Any]:
        meta = self._load_meta(project_id)
        store = StateStore(self.project_dir(project_id))
        telemetry = TelemetryStore(store.workspace).load()
        checkpoint = store.load_checkpoint()
        live = telemetry.to_dict()
        return {
            "id": meta["id"],
            "name": meta.get("name") or meta["id"],
            "topic": meta.get("topic") or "",
            "status": live["status"],
            "current_cycle": max(int(checkpoint.cycle_number), int(live["current_cycle"])),
            "current_stage": checkpoint.current_stage,
            "elapsed_seconds": live["elapsed_seconds"],
            "tokens_burned": live["tokens_burned"],
            "prompt_tokens": live["prompt_tokens"],
            "completion_tokens": live["completion_tokens"],
            "total_requests": live["total_requests"],
            "failed_requests": live["failed_requests"],
            "error_rate": live["error_rate"],
            "last_error": live["last_error"],
            "blockers": live["blockers"],
            "updated_at": live["updated_at"] or checkpoint.last_updated,
        }

    def detail(self, project_id: str) -> dict[str, Any]:
        meta = self._load_meta(project_id)
        workspace = self.project_dir(project_id)
        store = StateStore(workspace)
        telemetry = TelemetryStore(workspace).load().to_dict()
        living = {}
        for name in LIVING_FILES:
            path = store.living_path(name)
            living[name] = path.read_text(encoding="utf-8") if path.exists() else ""
        report_path = workspace / "dossier.md"
        generate_dossier(store, output=report_path)
        living["report"] = report_path.read_text(encoding="utf-8") if report_path.exists() else ""
        payload = self.summary(project_id)
        constraints = meta.get("constraints") or []
        if isinstance(constraints, str):
            constraints_text = constraints
        else:
            constraints_text = "; ".join(
                str(item).strip() for item in constraints if str(item).strip()
            )
        payload.update(
            {
                "goal": meta.get("goal") or "",
                "constraints": constraints_text,
                "seed_questions": list(meta.get("seed_questions") or []),
                "max_cycles": meta.get("max_cycles"),
                "created_at": meta.get("created_at"),
                "telemetry": _telemetry_contract(telemetry),
                "searches": telemetry.get("searches") or [],
                "blockers": telemetry.get("blockers") or [],
                "beliefs": _knowledge_payload(store, "beliefs"),
                "tensions": _knowledge_payload(store, "tensions"),
                "analogies": _knowledge_payload(store, "analogies"),
                "dead_ends": _knowledge_payload(store, "dead_ends"),
                "discoveries": _knowledge_payload(store, "discoveries"),
                "report": living.get("report") or "",
                "living": living,
            }
        )
        return payload

    def load_meta(self, project_id: str) -> dict[str, Any]:
        return self._load_meta(project_id)

    def delete_project(self, project_id: str) -> None:
        """Human-only destructive delete. Snapshots are removed with the project tree."""
        import shutil

        workspace = self.project_dir(project_id)
        if not workspace.is_dir():
            raise FileNotFoundError(f"project {project_id!r} not found")
        shutil.rmtree(workspace)

    def reset_state(self, project_id: str) -> dict[str, Any]:
        """Human-only living-state reset. Existing cycle snapshots stay immutable."""
        from research_loop.state.markdown import render_header
        from research_loop.state.telemetry import Telemetry

        workspace = self.project_dir(project_id)
        store = StateStore(workspace)
        for name in LIVING_FILES:
            atomic_write_text(store.living_path(name), render_header(name))
        from research_loop.state.checkpoint import Checkpoint

        store.save_checkpoint(Checkpoint())
        TelemetryStore(workspace).save(Telemetry())
        return self.detail(project_id)

    def _load_meta(self, project_id: str) -> dict[str, Any]:
        workspace = self.project_dir(project_id)
        if not workspace.is_dir():
            raise FileNotFoundError(f"project {project_id!r} not found")
        path = workspace / PROJECT_META
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data["id"] = validate_project_id(str(data.get("id") or project_id))
                return data
        return {
            "id": validate_project_id(project_id),
            "name": project_id,
            "topic": "",
            "goal": "",
            "constraints": [],
            "seed_questions": [],
            "max_cycles": None,
        }

    def _unique_slug(self, name: str) -> str:
        base = slugify_project_id(name)
        slug = base
        index = 2
        while (self.root / slug).exists():
            suffix = f"-{index}"
            slug = validate_project_id((base[: 63 - len(suffix)] + suffix).rstrip("-"))
            index += 1
        return slug


def _render_brief(
    *,
    topic: str,
    goal: str,
    constraints: list[str],
    seed_questions: list[str],
) -> str:
    lines = [
        "# Research brief",
        "",
        f"Topic: {topic}",
        "",
        f"Goal: {goal}",
        "",
    ]
    if constraints:
        lines.append("## Constraints")
        lines.append("")
        for item in constraints:
            lines.append(f"- {item}")
        lines.append("")
    if seed_questions:
        lines.append("## Seed questions")
        lines.append("")
        for item in seed_questions:
            lines.append(f"- {item}")
        lines.append("")
    lines.append(
        "Follow surprise and prediction error. Prefer falsifiable hypotheses "
        "over open-ended topic scraping."
    )
    lines.append("")
    return "\n".join(lines)


_TELEMETRY_CONTRACT_FIELDS = (
    "status",
    "current_cycle",
    "current_stage",
    "elapsed_seconds",
    "tokens_burned",
    "prompt_tokens",
    "completion_tokens",
    "total_requests",
    "failed_requests",
    "error_rate",
    "last_error",
)


def _telemetry_contract(telemetry: dict[str, Any]) -> dict[str, Any]:
    return {key: telemetry.get(key) for key in _TELEMETRY_CONTRACT_FIELDS}


def _knowledge_payload(store: StateStore, name: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in store.read_entries(name):
        body = entry.content.strip()
        title = ""
        for line in body.splitlines():
            if line.strip():
                title = line.strip()[:140]
                break
        urls: list[str] = []
        sources = entry.metadata.get("sources") or []
        if isinstance(sources, str):
            sources = [sources]
        if isinstance(sources, list):
            urls.extend(str(item) for item in sources if str(item).startswith("http"))
        meta = {
            str(key): value if isinstance(value, str) else str(value)
            for key, value in entry.metadata.items()
            if isinstance(value, (str, int, float, bool))
        }
        rows.append(
            {
                "id": entry.id,
                "title": title or entry.id,
                "body": body,
                "timestamp": entry.timestamp,
                "urls": urls,
                "meta": meta,
            }
        )
    return rows
