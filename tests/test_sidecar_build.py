"""Sidecar naming helpers stay aligned with Tauri externalBin triples."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_sidecar.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("build_sidecar", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sidecar_filename_includes_target_triple() -> None:
    module = _load_script()
    assert module.sidecar_filename("x86_64-unknown-linux-gnu") == (
        "research-loop-server-x86_64-unknown-linux-gnu"
    )
    assert module.sidecar_filename("x86_64-pc-windows-msvc") == (
        "research-loop-server-x86_64-pc-windows-msvc.exe"
    )
    assert module.SIDECAR_STEM == "research-loop-server"
    assert module.ENTRY.is_file()
