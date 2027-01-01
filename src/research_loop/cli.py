"""Command-line interface: init, run, status, digest."""

from __future__ import annotations

import argparse
import shutil
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from research_loop.config import ConfigError, load_config
from research_loop.config.models import LIVING_FILES, AppConfig, SearchConfig
from research_loop.dossier import generate_dossier
from research_loop.loop.engine import CognitiveLoop
from research_loop.router.errors import RouterStoppedError
from research_loop.router.router import KeyPoolRouter
from research_loop.search.router import SearchRouter, build_search_router
from research_loop.state.atomic import atomic_write_text
from research_loop.state.store import StateStore

# Tests may inject a CognitiveLoop factory so `run` never needs live keys or network.
LOOP_FACTORY: Callable[..., CognitiveLoop] | None = None

STARTER_CONFIG = """# Starter config written by `research-loop init`.
# LLM keys can also come from GEMINI_API_KEYS / OPENAI_API_KEYS.
# Search works out of the box via arXiv + open web; set CONTEXT_DEV_API_KEY to enable Context.dev.

providers:
  - name: gemini
    type: gemini
    model: gemini-3.5-flash-lite
    api_keys:
      - ${GEMINI_API_KEYS}
    rpm: 15
    rpd: 1500
    rpd_reset: pacific_midnight

search:
  adapters: [context_dev, arxiv, open_web]
  mode: merge
  max_queries_per_cycle: 3
  max_results_per_query: 8
  fetch_top_pages: 2
  timeout_seconds: 20
  max_fetch_bytes: 500000
  arxiv_min_interval_seconds: 3.0

loop:
  dry_cycle_threshold: 3
  max_json_retries: 2
  explore_queries: 2
  falsify_queries: 1
  persist_router_state: true
  prior_art_enabled: true
  prior_art_queries: 2
  max_consecutive_same_frontier: 2
  temperatures:
    target: 0.3
    explore: 0.7
    falsify: 0.1
    prior_art: 0.1
    compress: 0.1
    repair: 0.0

state:
  caps:
    beliefs: { max_items: 20, max_bytes: 6144 }
    tensions: { max_items: 16, max_bytes: 5120 }
    analogies: { max_items: 16, max_bytes: 4096 }
    dead_ends: { max_items: 16, max_bytes: 5120 }
    discoveries: { max_items: 20, max_bytes: 6144 }

router:
  default_cooldown_seconds: 60
  transient_cooldown_seconds: 5
  max_transient_retries: 3
  transient_backoff_base_seconds: 5
  transient_backoff_cap_seconds: 60
  transient_failover_cooldown_seconds: 60
"""


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            return cmd_init(args)
        if args.command == "run":
            return cmd_run(args)
        if args.command == "status":
            return cmd_status(args)
        if args.command == "digest":
            return cmd_digest(args)
        parser.print_help()
        return 2
    except (ConfigError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def cmd_init(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    brief_path = workspace / "brief.md"
    if args.brief:
        source = Path(args.brief)
        brief_path.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    elif not brief_path.exists():
        topic = args.topic or "Untitled research topic"
        brief_path.write_text(
            f"# Research brief\n\nTopic: {topic}\n\n"
            "Follow surprise and prediction error. Prefer falsifiable hypotheses "
            "over open-ended topic scraping.\n",
            encoding="utf-8",
        )
    config_path = workspace / "config.yaml"
    if not config_path.exists():
        example = Path("config.example.yaml")
        if example.is_file():
            shutil.copyfile(example, config_path)
        else:
            atomic_write_text(config_path, STARTER_CONFIG)
    store = StateStore(workspace)
    store.update_checkpoint(metadata={"topic": args.topic or "", "brief": str(brief_path)})
    print(f"Initialized workspace at {workspace}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace)
    store = StateStore(workspace)
    checkpoint = store.load_checkpoint()
    print(f"workspace: {workspace}")
    print(f"cycle: {checkpoint.cycle_number}")
    print(f"stage: {checkpoint.current_stage}")
    print(f"dry_cycles: {checkpoint.dry_cycles}")
    print(f"active_tension: {checkpoint.active_tension_id or 'none'}")
    print("living_state:")
    for name, cap in store.caps.items():
        path = store.living_path(name)
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        entries = store.read_entries(name)
        nbytes = len(text.encode("utf-8"))
        print(
            f"  {name}: {len(entries)}/{cap.max_items} items, "
            f"{nbytes}/{cap.max_bytes} bytes"
        )
    print("daily_counts:")
    if checkpoint.daily_counts:
        for day, counts in sorted(checkpoint.daily_counts.items()):
            print(f"  {day}: calls={counts.get('calls', 0)} cycles={counts.get('cycles', 0)}")
    else:
        print("  (none)")
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace)
    store = StateStore(workspace)
    output = Path(args.output) if args.output else workspace / "dossier.md"
    path = generate_dossier(store, output=output)
    print(f"Wrote dossier to {path}")
    return 0


def cmd_run(
    args: argparse.Namespace,
    *,
    loop_factory: Callable[..., CognitiveLoop] | None = None,
) -> int:
    workspace = Path(args.workspace)
    if not workspace.exists():
        raise FileNotFoundError(f"Workspace {workspace} does not exist; run init first")
    config = _load_run_config(workspace, args.config)
    # Honor the CLI workspace path even if config.yaml names a different directory.
    caps = {name: config.state.cap_for(name) for name in LIVING_FILES}
    store = StateStore(workspace, caps=caps)
    stop_event = threading.Event()
    _install_signal_handlers(stop_event)

    persist_path = workspace / "router_state.json" if config.loop.persist_router_state else None
    router: KeyPoolRouter | None = None
    search: SearchRouter | None = None
    try:
        factory = loop_factory or LOOP_FACTORY
        if factory is not None:
            loop = factory(
                store=store,
                config=config,
                stop_event=stop_event,
            )
        else:
            router = KeyPoolRouter(
                config,
                stop_event=stop_event,
                persist_path=persist_path,
            )
            search = build_search_router(config.search)
            loop = CognitiveLoop(
                store,
                router,
                search,
                loop_config=config.loop,
                fetch_top_pages=config.search.fetch_top_pages,
                persist_router=(router.save_state if persist_path is not None else None),
                stop_event=stop_event,
            )
        if args.daemon:
            try:
                loop.run_daemon()
            except RouterStoppedError:
                print("Stopped daemon cleanly.")
                return 0
        else:
            cycles = args.cycles if args.cycles is not None else 1
            try:
                loop.run_cycles(cycles)
            except RouterStoppedError:
                print("Stopped run cleanly.")
                return 0
        checkpoint = store.load_checkpoint()
        print(
            f"Completed. cycle={checkpoint.cycle_number} "
            f"stage={checkpoint.current_stage} dry_cycles={checkpoint.dry_cycles}"
        )
        return 0
    finally:
        if search is not None:
            search.close()
        if router is not None:
            if persist_path is not None:
                try:
                    router.save_state(persist_path)
                except Exception:
                    pass
            router.close()


def _load_run_config(workspace: Path, config_path: str | None) -> AppConfig:
    candidates = []
    if config_path:
        candidates.append(Path(config_path))
    candidates.append(workspace / "config.yaml")
    for path in candidates:
        if path.is_file():
            return load_config(path)
    config = load_config()
    if not config.search.adapters:
        config.search = SearchConfig()
    return config


def _install_signal_handlers(stop_event: threading.Event) -> None:
    def _handle(signum: int, _frame: Any) -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle)
        except (ValueError, OSError):
            # Not on the main thread (tests).
            pass


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="research-loop", description="Autonomous research loop")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="Create a research workspace")
    init.add_argument("workspace")
    init.add_argument("--topic", default="")
    init.add_argument("--brief", default=None)

    run = sub.add_parser("run", help="Run one or more cognitive cycles")
    run.add_argument("workspace")
    run.add_argument("--cycles", type=int, default=None)
    run.add_argument("--daemon", action="store_true")
    run.add_argument("--config", default=None)

    status = sub.add_parser("status", help="Print a concise workspace status")
    status.add_argument("workspace")

    digest = sub.add_parser("digest", help="Generate an auditable dossier.md")
    digest.add_argument("workspace")
    digest.add_argument("--output", default=None)
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
