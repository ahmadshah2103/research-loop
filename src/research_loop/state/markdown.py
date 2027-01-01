"""Deterministic living-state markdown entry format."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import yaml

ENTRY_START = "<!-- research-loop-entry"
ENTRY_END = "<!-- /research-loop-entry -->"
_ENTRY_RE = re.compile(
    r"<!-- research-loop-entry\n(.*?)\n-->\n(.*?)<!-- /research-loop-entry -->",
    re.DOTALL,
)

FILE_TITLES = {
    "beliefs": "Beliefs",
    "tensions": "Tensions",
    "analogies": "Analogies",
    "dead_ends": "Dead Ends",
    "discoveries": "Discoveries",
}


@dataclass
class Entry:
    id: str
    timestamp: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.content = self.content.replace("\r\n", "\n")
        if self.metadata is None:
            self.metadata = {}


def new_entry_id(prefix: str = "e") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def utc_now_iso(now: datetime | None = None) -> str:
    dt = now or datetime.now(tz=UTC)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def render_header(kind: str) -> str:
    title = FILE_TITLES.get(kind, kind.replace("_", " ").title())
    return (
        f"# {title}\n\n"
        "Living research state. Overflow entries are moved to `archive/`.\n\n"
    )


def render_entry(entry: Entry) -> str:
    meta_doc: dict[str, Any] = {
        "id": entry.id,
        "timestamp": entry.timestamp,
    }
    if entry.metadata:
        meta_doc["metadata"] = _canonicalize(entry.metadata)
    dumped = yaml.safe_dump(
        meta_doc,
        sort_keys=True,
        default_flow_style=False,
        allow_unicode=True,
    ).rstrip()
    body = entry.content.rstrip() + "\n"
    return f"{ENTRY_START}\n{dumped}\n-->\n{body}{ENTRY_END}\n"


def render_document(kind: str, entries: list[Entry]) -> str:
    parts = [render_header(kind)]
    for entry in entries:
        parts.append(render_entry(entry))
        parts.append("\n")
    return "".join(parts)


def parse_document(text: str) -> list[Entry]:
    entries: list[Entry] = []
    for match in _ENTRY_RE.finditer(text or ""):
        raw_meta = match.group(1)
        content = match.group(2)
        loaded = yaml.safe_load(raw_meta) or {}
        if not isinstance(loaded, dict) or "id" not in loaded:
            raise ValueError("Markdown entry is missing a parseable id")
        metadata = loaded.get("metadata") or {}
        if not isinstance(metadata, dict):
            raise ValueError(f"Entry {loaded['id']} metadata must be a mapping")
        entries.append(
            Entry(
                id=str(loaded["id"]),
                timestamp=str(loaded.get("timestamp") or ""),
                content=content.rstrip() + ("\n" if content.strip() else ""),
                metadata=metadata,
            )
        )
    return entries


def document_size(kind: str, entries: list[Entry]) -> int:
    return len(render_document(kind, entries).encode("utf-8"))


def _canonicalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _canonicalize(value[k]) for k in sorted(value, key=str)}
    if isinstance(value, list):
        return [_canonicalize(v) for v in value]
    return value
