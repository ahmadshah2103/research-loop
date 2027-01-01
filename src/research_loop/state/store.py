"""Crash-safe research workspace: checkpoint, living markdown, archive caps."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from research_loop.config.models import LIVING_FILES, FileCap, StateConfig, default_state_caps
from research_loop.state.atomic import atomic_write_text
from research_loop.state.checkpoint import Checkpoint
from research_loop.state.markdown import (
    Entry,
    document_size,
    new_entry_id,
    parse_document,
    render_document,
    render_entry,
    render_header,
    utc_now_iso,
)


class StateStore:
    """Manage a research workspace directory with atomic persistence."""

    def __init__(
        self,
        workspace_dir: str | Path,
        *,
        caps: dict[str, FileCap] | None = None,
        config: StateConfig | None = None,
    ) -> None:
        if config is not None:
            self.workspace = Path(config.workspace_dir)
            self.caps = {name: config.cap_for(name) for name in LIVING_FILES}
        else:
            self.workspace = Path(workspace_dir)
            defaults = default_state_caps()
            self.caps = dict(defaults)
            if caps:
                self.caps.update(caps)
        self.archive_dir = self.workspace / "archive"
        self.state_path = self.workspace / "state.json"
        self.initialize()

    def initialize(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self.save_checkpoint(Checkpoint())
        for name in LIVING_FILES:
            living = self.living_path(name)
            if not living.exists():
                atomic_write_text(living, render_header(name))
            archived = self.archive_path(name)
            if not archived.exists():
                atomic_write_text(archived, render_header(name))

    def living_path(self, name: str) -> Path:
        self._check_name(name)
        return self.workspace / f"{name}.md"

    def archive_path(self, name: str) -> Path:
        self._check_name(name)
        return self.archive_dir / f"{name}.md"

    def load_checkpoint(self) -> Checkpoint:
        raw = self.state_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("state.json must contain a JSON object")
        return Checkpoint.from_dict(data)

    def save_checkpoint(self, checkpoint: Checkpoint) -> Checkpoint:
        checkpoint.touch()
        payload = json.dumps(checkpoint.to_dict(), indent=2, sort_keys=True) + "\n"
        atomic_write_text(self.state_path, payload)
        return checkpoint

    def update_checkpoint(self, **fields: Any) -> Checkpoint:
        checkpoint = self.load_checkpoint()
        for key, value in fields.items():
            if key == "metadata" and isinstance(value, dict):
                checkpoint.metadata.update(value)
            elif hasattr(checkpoint, key):
                setattr(checkpoint, key, value)
            else:
                raise AttributeError(f"Unknown checkpoint field: {key}")
        checkpoint.__post_init__()
        return self.save_checkpoint(checkpoint)

    def read_entries(self, name: str) -> list[Entry]:
        text = self.living_path(name).read_text(encoding="utf-8")
        return parse_document(text)

    def read_archive(self, name: str) -> list[Entry]:
        path = self.archive_path(name)
        if not path.exists():
            return []
        return parse_document(path.read_text(encoding="utf-8"))

    def add_entry(
        self,
        name: str,
        content: str,
        *,
        entry_id: str | None = None,
        timestamp: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Entry:
        entries = self.read_entries(name)
        entry = Entry(
            id=entry_id or new_entry_id(name[:3]),
            timestamp=timestamp or utc_now_iso(),
            content=content,
            metadata=dict(metadata or {}),
        )
        entries.append(entry)
        self._write_living_with_caps(name, entries)
        return entry

    def update_entry(
        self,
        name: str,
        entry_id: str,
        *,
        content: str | None = None,
        metadata: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> Entry:
        entries = self.read_entries(name)
        found: Entry | None = None
        for entry in entries:
            if entry.id == entry_id:
                if content is not None:
                    entry.content = content
                if metadata is not None:
                    entry.metadata = dict(metadata)
                entry.timestamp = timestamp or utc_now_iso()
                found = entry
                break
        if found is None:
            raise KeyError(f"No entry {entry_id!r} in {name}.md")
        self._write_living_with_caps(name, entries)
        return found

    def replace_entries(self, name: str, entries: list[Entry]) -> list[Entry]:
        self._write_living_with_caps(name, list(entries))
        return self.read_entries(name)

    def _write_living_with_caps(self, name: str, entries: list[Entry]) -> None:
        cap = self.caps[name]
        overflow: list[Entry] = []
        living = list(entries)

        while len(living) > cap.max_items:
            overflow.append(living.pop(_eviction_index(living)))

        while living and document_size(name, living) > cap.max_bytes:
            if len(living) == 1:
                # A single oversized entry cannot be split; keep it in living
                # state so the newest write is not silently dropped. Callers
                # should keep individual entries within max_bytes.
                break
            overflow.append(living.pop(_eviction_index(living)))

        if overflow:
            self._append_archive(name, overflow)
        atomic_write_text(self.living_path(name), render_document(name, living))

    def _append_archive(self, name: str, overflow: list[Entry]) -> None:
        path = self.archive_path(name)
        existing = path.read_text(encoding="utf-8") if path.exists() else render_header(name)
        archived = parse_document(existing)
        archived.extend(overflow)
        # Archive is append-only history; rewrite atomically as a whole document.
        chunks = [render_header(name)]
        for entry in archived:
            chunks.append(render_entry(entry))
            chunks.append("\n")
        atomic_write_text(path, "".join(chunks))

    def _check_name(self, name: str) -> None:
        if name not in LIVING_FILES:
            raise ValueError(f"Unknown living file {name!r}; expected one of {LIVING_FILES}")


_RESOLVED_STATUSES = {"resolved", "superseded"}


def _is_pinned(entry: Entry) -> bool:
    value = entry.metadata.get("pinned")
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}
    return False


def _entry_status(entry: Entry) -> str:
    return str(entry.metadata.get("status") or "").strip().lower()


def _eviction_index(entries: list[Entry]) -> int:
    """Pick the next overflow victim.

    Order: oldest unpinned resolved/superseded, then oldest other unpinned,
    then oldest pinned if every remaining entry is pinned.
    """
    for index, entry in enumerate(entries):
        if not _is_pinned(entry) and _entry_status(entry) in _RESOLVED_STATUSES:
            return index
    for index, entry in enumerate(entries):
        if not _is_pinned(entry):
            return index
    return 0
