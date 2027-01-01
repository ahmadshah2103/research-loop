"""Crash-safe research state store."""

from research_loop.state.atomic import atomic_write_bytes, atomic_write_text
from research_loop.state.checkpoint import VALID_STAGES, Checkpoint
from research_loop.state.markdown import Entry, parse_document, render_document
from research_loop.state.models import FrontierHistory, FrontierThread
from research_loop.state.snapshots import list_snapshots, write_cycle_snapshot
from research_loop.state.store import StateStore
from research_loop.state.telemetry import Telemetry, TelemetryStore

# Spec alias used by Milestone 2 docs and the cognitive loop.
ResearchStateStore = StateStore

__all__ = [
    "VALID_STAGES",
    "Checkpoint",
    "Entry",
    "FrontierHistory",
    "FrontierThread",
    "ResearchStateStore",
    "StateStore",
    "Telemetry",
    "TelemetryStore",
    "atomic_write_bytes",
    "list_snapshots",
    "write_cycle_snapshot",
    "atomic_write_text",
    "parse_document",
    "render_document",
]
