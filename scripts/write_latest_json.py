#!/usr/bin/env python3
"""Write a Tauri v2 latest.json manifest from signed GitHub Release artifacts."""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

PLATFORM_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("linux-x86_64", (".AppImage",)),
    ("windows-x86_64", ("-setup.exe",)),
    ("darwin-aarch64", ("aarch64.app.tar.gz", "_aarch64.app.tar.gz")),
    ("darwin-x86_64", ("x64.app.tar.gz", "_x64.app.tar.gz", "x86_64.app.tar.gz")),
)


def _matches(name: str, suffixes: tuple[str, ...]) -> bool:
    return any(name.endswith(suffix) for suffix in suffixes)


def find_platform_artifact(files: list[Path], suffixes: tuple[str, ...]) -> Path | None:
    matches = [path for path in files if _matches(path.name, suffixes) and not path.name.endswith(".sig")]
    if not matches:
        return None
    matches.sort(key=lambda path: (0 if "_" in path.name else 1, path.name))
    return matches[0]


def artifact_url(repo: str, tag: str, filename: str) -> str:
    return f"https://github.com/{repo}/releases/download/{tag}/{quote(filename)}"


def build_manifest(
    files_dir: Path,
    *,
    version: str,
    repo: str,
    tag: str,
    notes: str = "",
    pub_date: str | None = None,
) -> dict[str, object]:
    files = [path for path in files_dir.iterdir() if path.is_file()]
    platforms: dict[str, dict[str, str]] = {}
    for platform, suffixes in PLATFORM_PATTERNS:
        artifact = find_platform_artifact(files, suffixes)
        if artifact is None:
            continue
        signature_path = Path(str(artifact) + ".sig")
        if not signature_path.is_file():
            raise SystemExit(f"Missing updater signature for {artifact.name}")
        signature = signature_path.read_text(encoding="utf-8").strip()
        if not signature:
            raise SystemExit(f"Empty updater signature for {artifact.name}")
        platforms[platform] = {
            "signature": signature,
            "url": artifact_url(repo, tag, artifact.name),
        }
    if not platforms:
        raise SystemExit("No signed updater artifacts were found for latest.json")
    return {
        "version": version.lstrip("v"),
        "notes": notes.strip(),
        "pub_date": pub_date or datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "platforms": platforms,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "ahmadshah2103/research-loop"))
    parser.add_argument("--tag", required=True)
    parser.add_argument("--notes", default="")
    parser.add_argument("--notes-file", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    notes = args.notes
    if args.notes_file and args.notes_file.is_file():
        notes = args.notes_file.read_text(encoding="utf-8")
    manifest = build_manifest(
        args.files,
        version=args.version,
        repo=args.repo,
        tag=args.tag,
        notes=notes,
    )
    output = args.output or (args.files / "latest.json")
    output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
