"""Milestone 3 packaging, brief, and offline marker files exist."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_filtered_ann_brief_covers_required_topics() -> None:
    brief = (ROOT / "examples" / "filtered-ann" / "brief.md").read_text(encoding="utf-8")
    required = [
        "Approximate Nearest Neighbor",
        "selectivity",
        "HNSW",
        "IVF",
        "DiskANN",
        "post-filter",
        "pre-filter",
        "ACORN",
        "Filtered-DiskANN",
        "CAPS",
        "HQANN",
        "pgvector",
        "Qdrant",
        "Milvus",
        "HoneyBee",
        "ltree",
        "CoBAC",
        "revocation",
        "Experimental hypotheses",
    ]
    missing = [item for item in required if item not in brief]
    assert missing == []
    config = (ROOT / "examples" / "filtered-ann" / "config.example.yaml").read_text(encoding="utf-8")
    assert "GEMINI_API_KEYS" in config


def test_packaging_and_deploy_files_exist() -> None:
    for relative in (
        "Dockerfile",
        ".dockerignore",
        "docker-compose.yml",
        "deploy/launchd/com.research-loop.daemon.plist",
        "scripts/smoke_live_search.py",
        "tests/test_live_search_smoke.py",
    ):
        assert (ROOT / relative).is_file(), relative
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python:3.12-slim" in dockerfile
    assert "USER research" in dockerfile
    assert 'ENTRYPOINT ["research-loop"]' in dockerfile
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "unless-stopped" in compose
    assert "GEMINI_API_KEYS" in compose
    assert "./workspace:/workspace" in compose
    plist = (ROOT / "deploy/launchd/com.research-loop.daemon.plist").read_text(encoding="utf-8")
    assert "KeepAlive" in plist
    assert "RunAtLoad" in plist
    assert "REPLACE_WITH_WORKSPACE" in plist


def test_default_pytest_excludes_live_marker() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "not live" in text
    assert "live:" in text
