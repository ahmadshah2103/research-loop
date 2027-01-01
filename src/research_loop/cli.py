"""Command-line interface: init, run, status, digest, serve, doctor, export."""

from __future__ import annotations

import argparse
import shutil
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from research_loop.api.projects import ProjectCatalog, default_projects_dir
from research_loop.api.server import serve_api
from research_loop.config import ConfigError, load_config
from research_loop.config.models import LIVING_FILES, AppConfig, SearchConfig
from research_loop.config.secrets import redact_secrets
from research_loop.doctor import format_report, run_doctor
from research_loop.dossier import generate_dossier
from research_loop.escalations import EscalationQueue
from research_loop.experiments.ledger import ExperimentLedger
from research_loop.experiments.models import load_spec_file
from research_loop.experiments.runner import run_experiment
from research_loop.export import export_paper_bundle, resolve_workspace
from research_loop.loop.engine import CognitiveLoop
from research_loop.mcp.server import serve_mcp
from research_loop.router.errors import RouterStoppedError
from research_loop.router.router import KeyPoolRouter
from research_loop.search.router import SearchRouter, build_search_router
from research_loop.security import SecurityError
from research_loop.state.atomic import atomic_write_text
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore

# Tests may inject a CognitiveLoop factory so `run` never needs live keys or network.
LOOP_FACTORY: Callable[..., CognitiveLoop] | None = None

STARTER_CONFIG = """# Starter config written by `research-loop init`.
# LLM keys can also come from GEMINI_API_KEYS / GEMINI_API_KEY / OPENAI_API_KEYS / OPENAI_API_KEY.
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
  max_fetched_page_chars: 10000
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
  max_fetched_page_chars: 10000
  max_tokens_per_cycle: 100000
  max_tokens_per_run: 0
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
    analogies: { max_items: 16, max_bytes: 16384 }
    dead_ends: { max_items: 16, max_bytes: 16384 }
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
        if args.command == "serve":
            return cmd_serve(args)
        if args.command == "mcp":
            return cmd_mcp(args)
        if args.command == "escalations":
            return cmd_escalations(args)
        if args.command == "doctor":
            return cmd_doctor(args)
        if args.command == "export":
            return cmd_export(args)
        if args.command == "experiment":
            return cmd_experiment(args)
        parser.print_help()
        return 2
    except (ConfigError, FileNotFoundError, ValueError, SecurityError) as exc:
        print(f"error: {redact_secrets(str(exc))}", file=sys.stderr)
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
    telemetry = TelemetryStore(workspace).load()
    print(f"status: {telemetry.status}")
    print(f"elapsed_seconds: {telemetry.live_elapsed_seconds()}")
    print(f"tokens_burned: {telemetry.tokens_burned}")
    print(f"error_rate: {telemetry.error_rate}")
    if telemetry.last_error:
        print(f"last_error: {telemetry.last_error}")
    if telemetry.blockers:
        print("blockers:")
        for item in telemetry.blockers:
            print(f"  - {item}")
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
            telemetry = TelemetryStore(workspace, secrets=config.all_secrets())
            router = KeyPoolRouter(
                config,
                stop_event=stop_event,
                persist_path=persist_path,
                telemetry=telemetry,
            )
            search = build_search_router(config.search)
            config.loop.max_fetched_page_chars = config.search.max_fetched_page_chars
            loop = CognitiveLoop(
                store,
                router,
                search,
                loop_config=config.loop,
                fetch_top_pages=config.search.fetch_top_pages,
                persist_router=(router.save_state if persist_path is not None else None),
                stop_event=stop_event,
                telemetry=telemetry,
                secrets=config.all_secrets(),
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


def cmd_mcp(args: argparse.Namespace) -> int:
    return serve_mcp(projects_dir=args.projects_dir, daemon_url=args.daemon_url)


def cmd_escalations(args: argparse.Namespace) -> int:
    projects_dir = Path(args.projects_dir) if args.projects_dir else default_projects_dir()
    queue = EscalationQueue(projects_dir=projects_dir)
    catalog = ProjectCatalog(projects_dir)
    if args.resolve:
        if not args.decision:
            raise ValueError("resolving an escalation requires --decision approve|deny")
        resolved = queue.resolve(args.resolve, args.decision)
        if resolved.get("decision") == "approve":
            action = str(resolved.get("action") or "")
            project_id = resolved.get("project_id")
            if action == "delete_project" and project_id:
                catalog.delete_project(str(project_id))
            elif action in {"reset_state", "wipe_state"} and project_id:
                catalog.reset_state(str(project_id))
        print(json_dumps(resolved))
        return 0
    rows = queue.list(status=args.status)
    if not rows:
        print("No escalations.")
        return 0
    for row in rows:
        print(
            f"{row.get('id')}  {row.get('status')}  {row.get('action')}  "
            f"project={row.get('project_id') or '-'}  {row.get('reason')}"
        )
    return 0


def json_dumps(payload: dict) -> str:
    import json

    return json.dumps(payload, indent=2, sort_keys=True)


def cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor(
        workspace=args.workspace,
        host=args.host,
        port=args.port,
    )
    text = format_report(report)
    print(text, end="")
    return 0 if report.ok else 1


def cmd_export(args: argparse.Namespace) -> int:
    if args.format != "paper":
        raise ValueError("only --format paper is supported")
    workspace = resolve_workspace(args.project)
    output = Path(args.output) if args.output else workspace / "paper-export"
    path = export_paper_bundle(workspace, output)
    print(f"Wrote paper-ready bundle to {path}")
    return 0


def cmd_experiment(args: argparse.Namespace) -> int:
    workspace = resolve_workspace(args.project)
    if args.experiment_command == "run":
        spec = load_spec_file(args.spec)
        run = run_experiment(workspace, spec, caller="cli")
        print(json_dumps(run.to_dict()))
        return 0 if run.status not in {"error", "timeout"} else 1
    ledger = ExperimentLedger(workspace)
    payload = ledger.summary()
    if args.experiment_command == "list":
        print(json_dumps({"runs": payload["runs"], "summary": payload["summary"]}))
        return 0
    if args.experiment_command == "frontier":
        print(json_dumps({"frontier": payload["frontier"], "summary": payload["summary"]}))
        return 0
    raise ValueError("unknown experiment command")


def cmd_serve(args: argparse.Namespace) -> int:
    stop_event = threading.Event()
    _install_signal_handlers(stop_event)
    print(
        f"Serving research-loop API on http://{args.host}:{args.port} "
        f"(projects: {args.projects_dir or 'default'})",
        flush=True,
    )
    try:
        serve_api(
            host=args.host,
            port=args.port,
            projects_dir=args.projects_dir,
            allow_non_loopback=args.allow_non_loopback,
            loop_factory=LOOP_FACTORY,
            stop_event=stop_event,
        )
    except KeyboardInterrupt:
        stop_event.set()
    print("Stopped API server cleanly.", flush=True)
    return 0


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

    serve = sub.add_parser("serve", help="Run the localhost control and telemetry API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--projects-dir", default=None)
    serve.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="Permit binding to a non-loopback address (off by default)",
    )

    mcp = sub.add_parser("mcp", help="Run the stdio MCP server for local agents")
    mcp.add_argument("--projects-dir", default=None)
    mcp.add_argument("--daemon-url", default="http://127.0.0.1:8765")

    escalations = sub.add_parser("escalations", help="List or resolve human-approval escalations")
    escalations.add_argument("--projects-dir", default=None)
    escalations.add_argument("--status", default=None)
    escalations.add_argument("--resolve", default=None, help="Escalation id to resolve")
    escalations.add_argument("--decision", choices=("approve", "deny"), default=None)

    doctor = sub.add_parser("doctor", help="Run a fast preflight diagnostic")
    doctor.add_argument("--workspace", default=None, help="Workspace directory to test for write access")
    doctor.add_argument("--host", default="127.0.0.1")
    doctor.add_argument("--port", type=int, default=8765)

    export = sub.add_parser("export", help="Export a paper-ready research bundle")
    export.add_argument("project", help="Workspace path or project id")
    export.add_argument("--format", default="paper", choices=("paper",))
    export.add_argument("--output", default=None)

    experiment = sub.add_parser("experiment", help="Run or inspect sandboxed experiments")
    experiment_sub = experiment.add_subparsers(dest="experiment_command", required=True)
    experiment_run = experiment_sub.add_parser("run", help="Run one experiment spec")
    experiment_run.add_argument("project", help="Workspace path or project id")
    experiment_run.add_argument("--spec", required=True, help="Path to spec.json or spec.yaml")
    experiment_list = experiment_sub.add_parser("list", help="List recorded experiment runs")
    experiment_list.add_argument("project", help="Workspace path or project id")
    experiment_frontier = experiment_sub.add_parser("frontier", help="Show the Pareto frontier")
    experiment_frontier.add_argument("project", help="Workspace path or project id")
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
