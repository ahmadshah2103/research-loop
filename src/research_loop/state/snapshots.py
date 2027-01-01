"""Append-only per-cycle snapshots of living research state."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from research_loop.config.models import LIVING_FILES
from research_loop.state.atomic import atomic_write_text

SNAPSHOT_ROOT = "snapshots"


def snapshot_dir(workspace: Path, cycle: int) -> Path:
    return Path(workspace) / SNAPSHOT_ROOT / f"cycle_{int(cycle):04d}"


def write_cycle_snapshot(workspace: str | Path, cycle: int) -> Path | None:
    """Copy living state into snapshots/cycle_XXXX/. Never overwrite an existing snapshot."""
    root = Path(workspace)
    target = snapshot_dir(root, cycle)
    if target.exists():
        return target
    target.mkdir(parents=True, exist_ok=False)
    names = ["state.json", "telemetry.json", "brief.md", "project.json", "dossier.md"]
    names.extend(f"{name}.md" for name in LIVING_FILES)
    copied: list[str] = []
    for name in names:
        source = root / name
        if not source.is_file():
            continue
        shutil.copy2(source, target / name)
        copied.append(name)
    stages = root / "stages"
    if stages.is_dir():
        shutil.copytree(stages, target / "stages")
        copied.append("stages")
    manifest = {
        "cycle": int(cycle),
        "files": copied,
        "immutable": True,
    }
    atomic_write_text(target / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return target


def list_snapshots(workspace: str | Path) -> list[Path]:
    root = Path(workspace) / SNAPSHOT_ROOT
    if not root.is_dir():
        return []
    return sorted(path for path in root.iterdir() if path.is_dir() and path.name.startswith("cycle_"))
