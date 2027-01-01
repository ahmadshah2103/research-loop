"""Atomic checkpoints, markdown round-trip, caps, and archive overflow."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from research_loop.config.models import FileCap, default_state_caps
from research_loop.state import Checkpoint, StateStore, parse_document, render_document
from research_loop.state.atomic import atomic_write_text
from research_loop.state.markdown import Entry


def test_initialize_creates_workspace_files(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    ws = tmp_path / "ws"
    assert (ws / "state.json").is_file()
    for name in ("beliefs", "tensions", "analogies", "dead_ends", "discoveries"):
        assert (ws / f"{name}.md").is_file()
        assert (ws / "archive" / f"{name}.md").is_file()
    checkpoint = store.load_checkpoint()
    assert checkpoint.cycle_number == 0
    assert checkpoint.current_stage == "idle"
    assert checkpoint.dry_cycles == 0


def test_checkpoint_round_trip_and_resume(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    store.update_checkpoint(
        cycle_number=4,
        current_stage="falsify",
        dry_cycles=2,
        active_tension_id="ten_abc",
        metadata={"note": "mid-cycle"},
    )
    checkpoint = store.load_checkpoint()
    checkpoint.bump_daily(calls=3, cycles=1, day="2027-01-01")
    store.save_checkpoint(checkpoint)

    resumed = StateStore(tmp_path / "ws")
    loaded = resumed.load_checkpoint()
    assert loaded.cycle_number == 4
    assert loaded.current_stage == "falsify"
    assert loaded.dry_cycles == 2
    assert loaded.active_tension_id == "ten_abc"
    assert loaded.daily_counts["2027-01-01"] == {"calls": 3, "cycles": 1}
    assert loaded.metadata["note"] == "mid-cycle"
    assert loaded.last_updated


def test_atomic_write_leaves_prior_file_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.json"
    atomic_write_text(target, '{"ok": true}\n')

    def boom(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        raise OSError("simulated crash before replace")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="simulated crash"):
        atomic_write_text(target, '{"ok": false}\n')
    assert target.read_text(encoding="utf-8") == '{"ok": true}\n'
    leftovers = list(tmp_path.glob("*.tmp")) + list(tmp_path.glob(".*.tmp"))
    assert leftovers == []


def test_successful_write_leaves_no_tmp_files(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    store.update_checkpoint(cycle_number=1, current_stage="explore")
    store.add_entry("beliefs", "Water boils at 100C at 1 atm.", entry_id="bel_001")
    leftovers = list((tmp_path / "ws").rglob("*.tmp"))
    assert leftovers == []


def test_markdown_round_trip() -> None:
    entries = [
        Entry(
            id="bel_001",
            timestamp="2027-01-01T00:00:00Z",
            content="Rayleigh scattering explains the blue sky.\n",
            metadata={
                "confidence": 0.82,
                "status": "active",
                "sources": ["https://example.test/sky"],
            },
        ),
        Entry(
            id="bel_002",
            timestamp="2027-01-01T01:00:00Z",
            content="A second belief.",
            metadata={"status": "tentative"},
        ),
    ]
    rendered = render_document("beliefs", entries)
    parsed = parse_document(rendered)
    assert [e.id for e in parsed] == ["bel_001", "bel_002"]
    assert parsed[0].metadata["confidence"] == 0.82
    assert parsed[0].metadata["sources"] == ["https://example.test/sky"]
    again = parse_document(render_document("beliefs", parsed))
    assert [e.id for e in again] == ["bel_001", "bel_002"]
    assert again[0].content.strip() == parsed[0].content.strip()
    assert again[0].metadata == parsed[0].metadata


def test_store_entry_round_trip_and_update(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    store.add_entry(
        "tensions",
        "Claim A contradicts claim B.",
        entry_id="ten_001",
        timestamp="2027-01-01T00:00:00Z",
        metadata={"status": "open", "source": "https://example.test/a"},
    )
    entries = store.read_entries("tensions")
    assert len(entries) == 1
    assert entries[0].id == "ten_001"
    store.update_entry(
        "tensions",
        "ten_001",
        content="Claim A was reconciled with B.",
        metadata={"status": "resolved"},
        timestamp="2027-01-01T02:00:00Z",
    )
    updated = store.read_entries("tensions")[0]
    assert updated.content.strip() == "Claim A was reconciled with B."
    assert updated.metadata["status"] == "resolved"
    # Fresh store reads the same living file.
    again = StateStore(tmp_path / "ws").read_entries("tensions")[0]
    assert again.id == "ten_001"
    assert again.metadata["status"] == "resolved"


def test_max_items_cap_archives_oldest(tmp_path: Path) -> None:
    caps = {"beliefs": FileCap(max_items=2, max_bytes=50_000)}
    store = StateStore(tmp_path / "ws", caps=caps)
    store.add_entry("beliefs", "one", entry_id="b1", timestamp="2027-01-01T00:00:00Z")
    store.add_entry("beliefs", "two", entry_id="b2", timestamp="2027-01-01T00:01:00Z")
    store.add_entry("beliefs", "three", entry_id="b3", timestamp="2027-01-01T00:02:00Z")
    living = store.read_entries("beliefs")
    archived = store.read_archive("beliefs")
    assert [e.id for e in living] == ["b2", "b3"]
    assert [e.id for e in archived] == ["b1"]
    assert "one" in archived[0].content


def test_max_bytes_cap_archives_until_under_limit(tmp_path: Path) -> None:
    caps = {"discoveries": FileCap(max_items=50, max_bytes=700)}
    store = StateStore(tmp_path / "ws", caps=caps)
    store.add_entry(
        "discoveries",
        "A" * 200,
        entry_id="d1",
        timestamp="2027-01-01T00:00:00Z",
    )
    store.add_entry(
        "discoveries",
        "B" * 200,
        entry_id="d2",
        timestamp="2027-01-01T00:01:00Z",
    )
    store.add_entry(
        "discoveries",
        "C" * 200,
        entry_id="d3",
        timestamp="2027-01-01T00:02:00Z",
    )
    living_text = (tmp_path / "ws" / "discoveries.md").read_text(encoding="utf-8")
    assert len(living_text.encode("utf-8")) <= 700
    living_ids = [e.id for e in store.read_entries("discoveries")]
    archived_ids = [e.id for e in store.read_archive("discoveries")]
    assert living_ids
    assert archived_ids
    assert set(living_ids).isdisjoint(archived_ids)
    assert set(living_ids + archived_ids) == {"d1", "d2", "d3"}
    # Newest entry is retained in living state.
    assert living_ids[-1] == "d3"


def test_smart_eviction_prefers_resolved_then_unpinned_and_keeps_pinned(
    tmp_path: Path,
) -> None:
    caps = {"beliefs": FileCap(max_items=3, max_bytes=50_000)}
    store = StateStore(tmp_path / "ws", caps=caps)
    store.add_entry(
        "beliefs",
        "Foundational pinned belief.",
        entry_id="b_pinned",
        timestamp="2027-01-01T00:00:00Z",
        metadata={"pinned": True, "status": "active"},
    )
    store.add_entry(
        "beliefs",
        "Old resolved belief.",
        entry_id="b_resolved",
        timestamp="2027-01-01T00:01:00Z",
        metadata={"status": "resolved"},
    )
    store.add_entry(
        "beliefs",
        "Active unpinned belief.",
        entry_id="b_active",
        timestamp="2027-01-01T00:02:00Z",
        metadata={"status": "active"},
    )
    store.add_entry(
        "beliefs",
        "Newest belief.",
        entry_id="b_new",
        timestamp="2027-01-01T00:03:00Z",
        metadata={"status": "active"},
    )
    living_ids = [e.id for e in store.read_entries("beliefs")]
    archived_ids = [e.id for e in store.read_archive("beliefs")]
    assert living_ids == ["b_pinned", "b_active", "b_new"]
    assert archived_ids == ["b_resolved"]

    store.add_entry(
        "beliefs",
        "Another newest belief.",
        entry_id="b_newer",
        timestamp="2027-01-01T00:04:00Z",
        metadata={"status": "active"},
    )
    # Next overflow should drop the remaining unpinned active entry, not the pinned one.
    living_ids = [e.id for e in store.read_entries("beliefs")]
    archived_ids = [e.id for e in store.read_archive("beliefs")]
    assert "b_pinned" in living_ids
    assert "b_active" not in living_ids
    assert "b_active" in archived_ids
    assert living_ids[-1] == "b_newer"


def test_smart_eviction_falls_back_to_oldest_pinned_when_all_pinned(
    tmp_path: Path,
) -> None:
    caps = {"tensions": FileCap(max_items=2, max_bytes=50_000)}
    store = StateStore(tmp_path / "ws", caps=caps)
    store.add_entry(
        "tensions",
        "Pinned one",
        entry_id="p1",
        metadata={"pinned": True, "status": "open"},
    )
    store.add_entry(
        "tensions",
        "Pinned two",
        entry_id="p2",
        metadata={"pinned": True, "status": "resolved"},
    )
    store.add_entry(
        "tensions",
        "Pinned three",
        entry_id="p3",
        metadata={"pinned": True, "status": "open"},
    )
    living_ids = [e.id for e in store.read_entries("tensions")]
    archived_ids = [e.id for e in store.read_archive("tensions")]
    assert living_ids == ["p2", "p3"]
    assert archived_ids == ["p1"]


def test_default_store_caps_match_compact_defaults(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    expected = default_state_caps()
    for name, cap in expected.items():
        assert store.caps[name].max_items == cap.max_items
        assert store.caps[name].max_bytes == cap.max_bytes
        assert 15 <= store.caps[name].max_items <= 20
        if name in {"analogies", "dead_ends"}:
            assert store.caps[name].max_bytes >= 16_384
        else:
            assert 4_096 <= store.caps[name].max_bytes <= 8_192


def test_checkpoint_invalid_stage_rejected() -> None:
    with pytest.raises(ValueError, match="current_stage"):
        Checkpoint(current_stage="wander")


def test_state_json_is_valid_json(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    store.update_checkpoint(current_stage="compress", dry_cycles=1)
    data = json.loads((tmp_path / "ws" / "state.json").read_text(encoding="utf-8"))
    assert data["current_stage"] == "compress"
    assert "daily_counts" in data
    assert "last_updated" in data
