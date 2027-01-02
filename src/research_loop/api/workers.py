"""Background worker threads for start / stop / continue of research projects."""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from research_loop.api.projects import ProjectCatalog
from research_loop.config import load_config
from research_loop.config.models import LIVING_FILES, AppConfig
from research_loop.loop.budget import TokenBudgetExceeded
from research_loop.loop.engine import CognitiveLoop
from research_loop.router.errors import NoKeysConfiguredError, RouterStoppedError
from research_loop.router.router import KeyPoolRouter
from research_loop.search.router import SearchRouter, build_search_router
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore

LoopFactory = Callable[..., CognitiveLoop]

NO_KEYS_MESSAGE = "Add a Gemini or OpenAI API key before starting a run."


def llm_keys_configured(config: AppConfig) -> bool:
    """Return True when at least one LLM provider has a usable API key."""
    return any(provider.api_keys for provider in config.providers)


class WorkerManager:
    """Own one background thread per running project."""

    def __init__(
        self,
        catalog: ProjectCatalog,
        *,
        loop_factory: LoopFactory | None = None,
    ) -> None:
        self.catalog = catalog
        self.loop_factory = loop_factory
        self._lock = threading.Lock()
        self._workers: dict[str, _Worker] = {}

    def start(self, project_id: str) -> dict[str, Any]:
        return self._launch(project_id, resume=False)

    def continue_(self, project_id: str) -> dict[str, Any]:
        return self._launch(project_id, resume=True)

    def stop(self, project_id: str, *, timeout: float = 2.0) -> dict[str, Any]:
        worker = None
        with self._lock:
            worker = self._workers.get(project_id)
        if worker is None:
            telemetry = TelemetryStore(self.catalog.project_dir(project_id))
            current = telemetry.load()
            if current.status == "running":
                telemetry.mark_stopped(paused=True, blocker="stopped by operator")
            return self.catalog.summary(project_id)
        worker.stop_event.set()
        worker.thread.join(timeout=timeout)
        if worker.thread.is_alive():
            TelemetryStore(self.catalog.project_dir(project_id)).add_blocker(
                "stop requested; worker still shutting down"
            )
        with self._lock:
            current = self._workers.get(project_id)
            if current is worker and not worker.thread.is_alive():
                self._workers.pop(project_id, None)
        return self.catalog.summary(project_id)

    def stop_all(self, *, timeout: float = 8.0) -> None:
        with self._lock:
            ids = list(self._workers)
        for project_id in ids:
            try:
                self.stop(project_id, timeout=timeout)
            except Exception:
                continue

    def is_running(self, project_id: str) -> bool:
        with self._lock:
            worker = self._workers.get(project_id)
            return bool(worker and worker.thread.is_alive())

    def _launch(self, project_id: str, *, resume: bool) -> dict[str, Any]:
        workspace = self.catalog.project_dir(project_id)
        if not workspace.is_dir():
            raise FileNotFoundError(f"project {project_id!r} not found")
        if self.loop_factory is None:
            config_path = workspace / "config.yaml"
            config = load_config(config_path if config_path.is_file() else None)
            if not llm_keys_configured(config):
                raise ValueError(NO_KEYS_MESSAGE)
        with self._lock:
            existing = self._workers.get(project_id)
            if existing and existing.thread.is_alive():
                raise RuntimeError(f"project {project_id!r} is already running")
            stop_event = threading.Event()
            worker = _Worker(project_id=project_id, stop_event=stop_event)
            thread = threading.Thread(
                target=self._run_worker,
                args=(project_id, stop_event, resume),
                name=f"research-loop-{project_id}",
                daemon=True,
            )
            worker.thread = thread
            self._workers[project_id] = worker
            checkpoint = StateStore(workspace).load_checkpoint()
            TelemetryStore(workspace).mark_running(
                cycle=checkpoint.cycle_number
                + (0 if checkpoint.current_stage != "idle" else 1),
                stage=checkpoint.current_stage if checkpoint.current_stage != "idle" else "target",
            )
            thread.start()
        return self.catalog.summary(project_id)

    def _run_worker(self, project_id: str, stop_event: threading.Event, resume: bool) -> None:
        workspace = self.catalog.project_dir(project_id)
        meta = self.catalog.load_meta(project_id)
        store = StateStore(workspace)
        telemetry = TelemetryStore(workspace)
        router: KeyPoolRouter | None = None
        search: SearchRouter | None = None
        try:
            loop = self._build_loop(workspace, store, telemetry, stop_event)
            router = getattr(loop, "_router", None)
            search = loop.search if isinstance(loop.search, SearchRouter) else None
            max_cycles = meta.get("max_cycles")
            checkpoint = store.load_checkpoint()
            if max_cycles is None:
                loop.run_daemon()
            else:
                remaining = max(0, int(max_cycles) - int(checkpoint.cycle_number))
                if remaining == 0 and not resume:
                    telemetry.mark_completed()
                elif remaining == 0 and resume and checkpoint.current_stage != "idle":
                    loop.run_cycle()
                    telemetry.mark_completed()
                else:
                    loop.run_cycles(remaining if remaining else 1)
        except TokenBudgetExceeded as exc:
            telemetry.mark_stopped(paused=True, blocker=str(exc))
        except RouterStoppedError:
            paused = store.load_checkpoint().current_stage != "idle"
            telemetry.mark_stopped(paused=paused, blocker="stopped by operator")
        except NoKeysConfiguredError as exc:
            telemetry.mark_error(str(exc), blocker="no API keys configured")
        except Exception as exc:
            telemetry.mark_error(str(exc))
        finally:
            if search is not None:
                try:
                    search.close()
                except Exception:
                    pass
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
            with self._lock:
                current = self._workers.get(project_id)
                if current is not None and current.stop_event is stop_event:
                    self._workers.pop(project_id, None)

    def _build_loop(
        self,
        workspace: Path,
        store: StateStore,
        telemetry: TelemetryStore,
        stop_event: threading.Event,
    ) -> CognitiveLoop:
        config_path = workspace / "config.yaml"
        config = load_config(config_path if config_path.is_file() else None)
        telemetry.secrets = config.all_secrets()
        caps = {name: config.state.cap_for(name) for name in LIVING_FILES}
        store.caps = caps
        if self.loop_factory is not None:
            kwargs: dict[str, Any] = {
                "store": store,
                "config": config,
                "stop_event": stop_event,
            }
            try:
                signature = inspect.signature(self.loop_factory)
                params = signature.parameters
                accepts_var_kw = any(
                    item.kind == inspect.Parameter.VAR_KEYWORD for item in params.values()
                )
                if "telemetry" in params or accepts_var_kw:
                    kwargs["telemetry"] = telemetry
            except (TypeError, ValueError):
                kwargs["telemetry"] = telemetry
            loop = self.loop_factory(**kwargs)
            return loop
        persist_path = workspace / "router_state.json" if config.loop.persist_router_state else None
        config.loop.max_fetched_page_chars = config.search.max_fetched_page_chars
        router = KeyPoolRouter(
            config,
            stop_event=stop_event,
            persist_path=persist_path,
            telemetry=telemetry,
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
            telemetry=telemetry,
            secrets=config.all_secrets(),
        )
        loop._router = router  # type: ignore[attr-defined]
        return loop


class _Worker:
    def __init__(self, project_id: str, stop_event: threading.Event) -> None:
        self.project_id = project_id
        self.stop_event = stop_event
        self.thread: threading.Thread | None = None
