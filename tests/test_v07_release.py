"""v0.7 release hardening: onboarding, doctor, export, compression, blockers, caps."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from research_loop.cli import main
from research_loop.config import load_config
from research_loop.config.keystore import save_provider_keys
from research_loop.config.loader import interpolate_env
from research_loop.doctor import run_doctor
from research_loop.export import export_paper_bundle
from research_loop.loop.compress import compact_living_snapshot, living_snapshot
from research_loop.loop.engine import CognitiveLoop
from research_loop.search.router import SearchRouter
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore, is_transient_blocker
from tests.fakes import FakeLLM, FakeSearchAdapter

GROUNDED = "https://arxiv.org/abs/1702.08734"


def test_singular_env_keys_are_accepted_without_config() -> None:
    gemini = load_config(environ={"GEMINI_API_KEY": "g-singular-aaaa1111"})
    assert gemini.providers[0].api_keys == ["g-singular-aaaa1111"]
    openai = load_config(environ={"OPENAI_API_KEY": "oa-singular-bbbb2222"})
    assert openai.providers[0].type == "openai_compatible"
    assert openai.providers[0].api_keys == ["oa-singular-bbbb2222"]
    both = load_config(
        environ={
            "GEMINI_API_KEYS": "plural-cccc3333",
            "GEMINI_API_KEY": "singular-dddd4444",
        }
    )
    assert both.providers[0].api_keys == ["plural-cccc3333"]


def test_yaml_interpolation_falls_back_to_singular_key(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        """
providers:
  - name: gemini
    type: gemini
    api_keys:
      - ${GEMINI_API_KEYS}
""",
        encoding="utf-8",
    )
    config = load_config(path, environ={"GEMINI_API_KEY": "from-singular-eeee5555"})
    assert config.providers[0].api_keys == ["from-singular-eeee5555"]
    assert interpolate_env("${OPENAI_API_KEYS}", {"OPENAI_API_KEY": "oa-ffff6666"}) == "oa-ffff6666"


def test_recovered_transient_blockers_clear_after_clean_cycle(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    telemetry = TelemetryStore(store.workspace)
    telemetry.add_blocker("HTTP 503 transient error on gemini; retrying or cooling down")
    telemetry.add_blocker("HTTP 429 cooldown on gemini (rpm): retry in 12s")
    telemetry.add_blocker("no API keys configured")
    telemetry.record_provider_attempt(
        error="HTTP 503 unavailable",
        failed=True,
        blocker="HTTP 503 transient error on gemini; retrying or cooling down",
    )
    before = telemetry.load()
    assert before.failed_requests >= 1
    assert before.error_rate > 0
    loop = CognitiveLoop(
        store,
        FakeLLM(),
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
        telemetry=telemetry,
    )
    loop.run_cycle()
    saved = telemetry.load()
    assert saved.failed_requests == before.failed_requests
    assert saved.total_requests > before.total_requests
    assert saved.error_rate == round(saved.failed_requests / saved.total_requests, 4)
    assert saved.error_rate > 0
    assert all(not is_transient_blocker(item) for item in saved.blockers)
    assert "no API keys configured" in saved.blockers
    assert saved.last_error is None or not is_transient_blocker(saved.last_error)


def test_compress_prompt_is_compact_but_keeps_living_records(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    long_page = "Fetched paper body. " * 2000
    store.add_entry(
        "beliefs",
        "Cycle-1 belief about filtered ANN selectivity cliffs.",
        entry_id="bel_c1",
        metadata={"status": "active", "sources": [GROUNDED]},
    )
    store.add_entry(
        "analogies",
        "cache eviction → filtered ANN: scarce slots\nwhere_it_breaks: eviction is not a predicate",
        entry_id="ana_c1",
        metadata={"status": "active", "where_it_breaks": "eviction is not a predicate"},
    )
    store.add_entry(
        "tensions",
        "Open tension: recall vs filter selectivity.",
        entry_id="ten_c1",
        metadata={"status": "open"},
    )
    store.add_entry(
        "dead_ends",
        "Falsified: unfiltered HNSW is enough.\nWhat killed it: selectivity cliff.",
        entry_id="ded_c1",
        metadata={"status": "resolved"},
    )
    llm = FakeLLM()
    loop = CognitiveLoop(
        store,
        llm,
        SearchRouter([FakeSearchAdapter()], max_queries_per_cycle=3),
        fetch_top_pages=0,
    )
    loop.run_cycle()
    prompt = next(call["prompt"] for call in llm.calls if call["stage"] == "compress")
    payload = json.loads(prompt)
    assert "cycle_delta" in payload
    living = payload["living_state"]
    assert any(row["id"] == "bel_c1" for row in living["beliefs"])
    assert any(row["id"] == "ana_c1" for row in living["analogies"])
    assert any(row["id"] == "ten_c1" for row in living["tensions"])
    assert any(row["id"] == "ded_c1" for row in living["dead_ends"])
    compact_chars = len(prompt)
    legacy = json.dumps(
        {
            "living_state": living_snapshot(store, full=True),
            "fetched_pages": [{"text": long_page}, {"text": long_page}],
        },
        indent=2,
    )
    assert compact_chars < len(legacy)
    snapshot = compact_living_snapshot(store)
    assert snapshot["beliefs"]


def test_cycle_one_analogies_survive_default_caps(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "ws")
    store.add_entry(
        "analogies",
        "CYCLE1_ANALOGY immune → sparse: scarce detectors\nwhere_it_breaks: clonal expansion",
        entry_id="ana_cycle1",
        metadata={"status": "active", "where_it_breaks": "clonal expansion"},
    )
    store.add_entry(
        "dead_ends",
        "CYCLE1_DEADEND Falsified: always-on inhibition.\nWhat killed it: ablation.",
        entry_id="ded_cycle1",
        metadata={"status": "resolved", "what_killed_it": "ablation"},
    )
    for index in range(12):
        store.add_entry(
            "analogies",
            f"domain-{index} → sparse coding: mapping {index} " + ("detail " * 80),
            entry_id=f"ana_later_{index}",
            metadata={"status": "active", "where_it_breaks": f"break {index}"},
        )
        store.add_entry(
            "dead_ends",
            f"Falsified later hypothesis {index}.\nWhat killed it: counterexample {index}. "
            + ("evidence " * 80),
            entry_id=f"ded_later_{index}",
            metadata={"status": "resolved", "what_killed_it": f"counterexample {index}"},
        )
    living_analogies = [entry.id for entry in store.read_entries("analogies")]
    living_dead = [entry.id for entry in store.read_entries("dead_ends")]
    assert "ana_cycle1" in living_analogies
    assert "ded_cycle1" in living_dead
    text = (store.workspace / "analogies.md").read_text(encoding="utf-8")
    assert "CYCLE1_ANALOGY" in text


def test_doctor_masks_keys_and_reports_actionable_status(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    secrets = tmp_path / "secrets.json"
    monkeypatch.setenv("RESEARCH_LOOP_SECRETS_PATH", str(secrets))
    monkeypatch.setenv("RESEARCH_LOOP_CONFIG_DIR", str(tmp_path / "cfg"))
    raw = "gemini-secret-key-zzzz9999"
    save_provider_keys("gemini", [raw], path=secrets)
    os.chmod(secrets, 0o600)
    report = run_doctor(
        workspace=tmp_path / "ws",
        port=58765,
        environ={"GEMINI_API_KEY": raw, "RESEARCH_LOOP_SECRETS_PATH": str(secrets)},
    )
    dumped = json.dumps(report.to_dict())
    assert raw not in dumped
    names = {item.name: item for item in report.checks}
    assert names["api_keys"].status == "ok"
    assert "zzzz" in names["api_keys"].detail or "..." in names["api_keys"].detail
    assert names["search"].status == "ok"
    assert names["secrets_permissions"].status == "ok"
    assert names["workspace"].status == "ok"
    assert names["port"].status == "ok"
    assert report.ok

    os.chmod(secrets, 0o644)
    bad = run_doctor(
        workspace=tmp_path / "ws",
        port=58765,
        environ={"GEMINI_API_KEY": raw},
    )
    perm = next(item for item in bad.checks if item.name == "secrets_permissions")
    assert perm.status == "fail"
    assert "0o600" in perm.detail or "600" in perm.action
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o644


def test_cli_doctor_and_paper_export(tmp_path: Path, monkeypatch, capsys) -> None:
    workspace = tmp_path / "lab"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "cli-doctor-key-aaaa1111")
    monkeypatch.setenv("RESEARCH_LOOP_SECRETS_PATH", str(tmp_path / "missing-secrets.json"))
    monkeypatch.setenv("RESEARCH_LOOP_CONFIG_DIR", str(tmp_path / "cfg"))
    assert main(["init", str(workspace), "--topic", "sparse coding"]) == 0
    store = StateStore(workspace)
    store.add_entry(
        "beliefs",
        "Inhibition reduces reconstruction error.",
        entry_id="bel_exp",
        metadata={"status": "active", "sources": [GROUNDED]},
    )
    store.add_entry(
        "discoveries",
        "Surviving hypothesis: sparse codes need inhibition.",
        entry_id="dis_exp",
        metadata={"status": "active", "sources": [GROUNDED]},
    )
    store.add_entry(
        "dead_ends",
        "Falsified: dense codes dominate.\nWhat killed it: ablation.\nSources: " + GROUNDED,
        entry_id="ded_exp",
        metadata={
            "status": "resolved",
            "what_killed_it": "ablation",
            "sources": [GROUNDED],
        },
    )
    store.add_entry(
        "tensions",
        "Open gap: does inhibition help undercomplete codes?",
        entry_id="ten_exp",
        metadata={"status": "open", "sources": [GROUNDED]},
    )
    TelemetryStore(workspace).record_search_block(
        1,
        {
            "query": "sparse coding inhibition",
            "results": [
                {
                    "source": "arxiv",
                    "url": GROUNDED,
                    "title": "HNSW paper",
                }
            ],
        },
    )
    assert main(["doctor", "--workspace", str(workspace), "--port", "58766"]) == 0
    doctor_out = capsys.readouterr().out
    assert "cli-doctor-key-aaaa1111" not in doctor_out
    assert "research-loop doctor" in doctor_out

    out = tmp_path / "paper"
    assert main(["export", str(workspace), "--format", "paper", "--output", str(out)]) == 0
    for name in (
        "synthesis.md",
        "references.bib",
        "dead_ends.md",
        "gaps.md",
        "telemetry.json",
        "export.json",
        "README.md",
    ):
        assert (out / name).is_file(), name
    synthesis = (out / "synthesis.md").read_text(encoding="utf-8")
    bib = (out / "references.bib").read_text(encoding="utf-8")
    dead = (out / "dead_ends.md").read_text(encoding="utf-8")
    gaps = (out / "gaps.md").read_text(encoding="utf-8")
    telemetry = json.loads((out / "telemetry.json").read_text(encoding="utf-8"))
    assert "Literature synthesis" in synthesis
    assert "arxiv170208734" in bib or "arXiv" in bib
    assert GROUNDED in bib
    assert "Falsified" in dead or "dense codes" in dead
    assert "Open gap" in gaps or "undercomplete" in gaps
    assert "tokens_burned" in telemetry
    bundle = export_paper_bundle(workspace, tmp_path / "paper2")
    assert (bundle / "references.bib").is_file()


def test_health_version_is_070(tmp_path: Path) -> None:
    import threading
    from http.client import HTTPConnection

    from research_loop.api.server import build_api_server

    server = build_api_server(host="127.0.0.1", port=0, projects_dir=str(tmp_path / "projects"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.request("GET", "/api/v1/health")
        response = conn.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        conn.close()
        assert payload["version"] == "0.10.0"
        assert payload["status"] == "ok"
        assert payload["python_version"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
