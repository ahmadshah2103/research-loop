#!/usr/bin/env python3
"""Build a standalone research-loop serve binary named for Tauri externalBin."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIDECAR_STEM = "research-loop-server"
ENTRY = ROOT / "scripts" / "sidecar_entry.py"
BINARIES_DIR = ROOT / "desktop" / "src-tauri" / "binaries"


def host_target_triple() -> str:
    """Return the Rust/Tauri target triple for this machine."""
    for command in (["rustc", "--print", "host-tuple"], ["rustc", "-Vv"]):
        try:
            output = subprocess.check_output(command, text=True, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.CalledProcessError):
            continue
        if command[-1] == "host-tuple":
            triple = output.strip()
            if triple:
                return triple
        for line in output.splitlines():
            if line.startswith("host:"):
                triple = line.split(":", 1)[1].strip()
                if triple:
                    return triple
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "linux" and machine in {"x86_64", "amd64"}:
        return "x86_64-unknown-linux-gnu"
    if system == "linux" and machine in {"aarch64", "arm64"}:
        return "aarch64-unknown-linux-gnu"
    if system == "windows":
        return "x86_64-pc-windows-msvc"
    if system == "darwin" and machine in {"arm64", "aarch64"}:
        return "aarch64-apple-darwin"
    if system == "darwin":
        return "x86_64-apple-darwin"
    raise RuntimeError(f"Could not determine a target triple for {system}/{machine}")


def sidecar_filename(triple: str) -> str:
    suffix = ".exe" if "windows" in triple else ""
    return f"{SIDECAR_STEM}-{triple}{suffix}"


def build_sidecar(*, triple: str | None = None, skip_pyinstaller: bool = False) -> Path:
    target = triple or host_target_triple()
    BINARIES_DIR.mkdir(parents=True, exist_ok=True)
    destination = BINARIES_DIR / sidecar_filename(target)
    if skip_pyinstaller:
        return destination

    work = ROOT / "build" / "sidecar"
    dist = ROOT / "dist" / "sidecar"
    work.mkdir(parents=True, exist_ok=True)
    dist.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    src = str(ROOT / "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        SIDECAR_STEM,
        "--distpath",
        str(dist),
        "--workpath",
        str(work),
        "--specpath",
        str(work),
        "--paths",
        src,
        "--collect-submodules",
        "research_loop",
        "--collect-all",
        "httpx",
        "--collect-all",
        "yaml",
        "--hidden-import",
        "research_loop",
        "--hidden-import",
        "research_loop.cli",
        str(ENTRY),
    ]
    subprocess.check_call(command, cwd=ROOT, env=env)

    built = dist / (SIDECAR_STEM + (".exe" if os.name == "nt" else ""))
    if not built.is_file():
        raise FileNotFoundError(f"PyInstaller did not produce {built}")
    shutil.copy2(built, destination)
    destination.chmod(destination.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    if sys.platform == "darwin":
        # Apple Silicon refuses to run an unsigned sidecar inside a downloaded .app.
        subprocess.check_call(["codesign", "--force", "--sign", "-", str(destination)])
    print(destination)
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=None, help="Rust target triple for the sidecar filename")
    parser.add_argument(
        "--print-name",
        action="store_true",
        help="Print the destination filename and exit without building",
    )
    args = parser.parse_args(argv)
    triple = args.target or host_target_triple()
    if args.print_name:
        print(sidecar_filename(triple))
        return 0
    build_sidecar(triple=triple)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
