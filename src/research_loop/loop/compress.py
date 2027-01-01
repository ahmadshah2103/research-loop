"""Stage 4: compress living state, track dry cycles, archive overflow via the store."""

from __future__ import annotations

from typing import Any

from research_loop.loop.grounding import (
    filter_url_list,
    record_dropped,
    strip_ungrounded_urls,
)
from research_loop.loop.schemas import ExploreOutput, FalsifyOutput, TargetOutput
from research_loop.state.markdown import new_entry_id
from research_loop.state.store import StateStore


class CompressResult:
    def __init__(
        self,
        *,
        belief_shift: bool,
        tension_resolved: bool,
        dry_cycles: int,
    ) -> None:
        self.belief_shift = belief_shift
        self.tension_resolved = tension_resolved
        self.dry_cycles = dry_cycles
        self.dropped_urls: list[str] = []


def compress_cycle(
    store: StateStore,
    *,
    target: TargetOutput,
    explore: ExploreOutput,
    falsify: FalsifyOutput,
    dry_cycles: int,
    allowed_urls: set[str] | None = None,
) -> CompressResult:
    belief_shift = False
    tension_resolved = False
    allowed = set(allowed_urls or [])
    dropped: list[str] = []
    falsify = _ground_falsify_output(falsify, allowed, dropped)
    explore = _ground_explore_output(explore, allowed, dropped)

    if falsify.verdict == "falsified":
        _record_dead_end(store, target, falsify, allowed, dropped)
        tension_resolved = _resolve_tension(store, target, falsify) or True
        # Falsification is a genuine resolution of the targeted claim.
        tension_resolved = True
    elif falsify.verdict == "narrowed":
        belief_shift = _apply_narrowing(store, target, falsify, allowed, dropped)
        if target.tension_id:
            _update_tension_statement(store, target, falsify)
        if not belief_shift:
            belief_shift = True
    else:
        belief_shift = _apply_survival(store, target, explore, falsify, allowed, dropped)
        if target.tension_id and _should_resolve_surviving_tension(explore, falsify):
            tension_resolved = _resolve_tension(store, target, falsify)

    _record_analogies(store, explore, falsify, allowed, dropped)
    _record_prediction_errors(store, explore, target, allowed, dropped)
    record_dropped(dropped, where="compress")

    if belief_shift or tension_resolved:
        next_dry = 0
    else:
        next_dry = dry_cycles + 1
    result = CompressResult(
        belief_shift=belief_shift,
        tension_resolved=tension_resolved,
        dry_cycles=next_dry,
    )
    result.dropped_urls = _unique(dropped)
    return result


def _record_dead_end(
    store: StateStore,
    target: TargetOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> None:
    killed = falsify.what_killed_it or falsify.reasoning
    sources = ", ".join(falsify.sources) if falsify.sources else "no grounded URL recorded"
    content = (
        f"Falsified: {target.statement}\n"
        f"What killed it: {killed}\n"
        f"Reasoning: {falsify.reasoning}\n"
        f"Sources: {sources}"
    )
    content, drop = strip_ungrounded_urls(content, allowed)
    dropped.extend(drop)
    store.add_entry(
        "dead_ends",
        content,
        entry_id=new_entry_id("ded"),
        metadata={
            "status": "resolved",
            "what_killed_it": killed,
            "sources": list(falsify.sources),
            "verdict": "falsified",
        },
    )


def _resolve_tension(store: StateStore, target: TargetOutput, falsify: FalsifyOutput) -> bool:
    tension_id = target.tension_id
    if not tension_id:
        return falsify.verdict == "falsified"
    try:
        entries = store.read_entries("tensions")
    except OSError:
        return False
    for entry in entries:
        if entry.id == tension_id:
            metadata = dict(entry.metadata)
            metadata["status"] = "resolved"
            metadata["resolution"] = falsify.verdict
            metadata["sources"] = list(falsify.sources)
            store.update_entry(
                "tensions",
                tension_id,
                content=entry.content.rstrip() + f"\nResolved ({falsify.verdict}): {falsify.reasoning}",
                metadata=metadata,
            )
            return True
    return False


def _apply_narrowing(
    store: StateStore,
    target: TargetOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> bool:
    statement = falsify.narrowed_statement or target.statement
    content, drop = strip_ungrounded_urls(f"Narrowed belief: {statement}", allowed)
    dropped.extend(drop)
    store.add_entry(
        "beliefs",
        content,
        entry_id=new_entry_id("bel"),
        metadata={
            "status": "active",
            "sources": list(falsify.sources),
            "from_verdict": "narrowed",
        },
    )
    _supersede_matching_beliefs(store, target.statement)
    return True


def _apply_survival(
    store: StateStore,
    target: TargetOutput,
    explore: ExploreOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> bool:
    shifted = False
    for belief in explore.candidate_beliefs:
        content, drop = strip_ungrounded_urls(belief, allowed)
        dropped.extend(drop)
        store.add_entry(
            "beliefs",
            content,
            entry_id=new_entry_id("bel"),
            metadata={
                "status": "active",
                "sources": list(falsify.sources),
                "hypothesis": target.statement,
            },
        )
        shifted = True
    if shifted:
        content, drop = strip_ungrounded_urls(
            f"Surviving hypothesis: {target.statement}\n{falsify.reasoning}",
            allowed,
        )
        dropped.extend(drop)
        store.add_entry(
            "discoveries",
            content,
            entry_id=new_entry_id("dis"),
            metadata={
                "status": "active",
                "sources": list(falsify.sources),
                "pinned": False,
            },
        )
    return shifted


def _should_resolve_surviving_tension(explore: ExploreOutput, falsify: FalsifyOutput) -> bool:
    # A surviving claim resolves the tension only when the skeptic found no remaining contradiction.
    return not explore.prediction_errors and not falsify.counterevidence


def _update_tension_statement(
    store: StateStore, target: TargetOutput, falsify: FalsifyOutput
) -> None:
    if not target.tension_id:
        return
    try:
        store.update_entry(
            "tensions",
            target.tension_id,
            content=falsify.narrowed_statement or target.statement,
            metadata={"status": "open", "narrowed": True, "sources": list(falsify.sources)},
        )
    except KeyError:
        store.add_entry(
            "tensions",
            falsify.narrowed_statement or target.statement,
            entry_id=target.tension_id,
            metadata={"status": "open", "narrowed": True},
        )


def _record_analogies(
    store: StateStore,
    explore: ExploreOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> None:
    if falsify.verdict == "falsified":
        return
    status = "active" if falsify.verdict == "survives" else "tentative"
    for analogy in explore.analogies:
        content = (
            f"{analogy.source_domain} → {analogy.target_domain}: {analogy.mapping}\n"
            f"where_it_breaks: {analogy.where_it_breaks}"
        )
        content, drop = strip_ungrounded_urls(content, allowed)
        dropped.extend(drop)
        store.add_entry(
            "analogies",
            content,
            entry_id=new_entry_id("ana"),
            metadata={
                "status": status,
                "where_it_breaks": analogy.where_it_breaks,
                "source_domain": analogy.source_domain,
                "target_domain": analogy.target_domain,
                "sources": list(falsify.sources),
            },
        )


def _record_prediction_errors(
    store: StateStore,
    explore: ExploreOutput,
    target: TargetOutput,
    allowed: set[str],
    dropped: list[str],
) -> None:
    for error in explore.prediction_errors:
        claim = str(error.get("claim") or error.get("contradiction") or "").strip()
        if not claim:
            continue
        sources, drop_src = filter_url_list([str(item) for item in (error.get("sources") or [])], allowed)
        dropped.extend(drop_src)
        content, drop = strip_ungrounded_urls(f"{claim}\nTarget: {target.statement}", allowed)
        dropped.extend(drop)
        store.add_entry(
            "tensions",
            content,
            entry_id=new_entry_id("ten"),
            metadata={"status": "open", "sources": sources},
        )


def _ground_falsify_output(
    falsify: FalsifyOutput, allowed: set[str], dropped: list[str]
) -> FalsifyOutput:
    kept, drop = filter_url_list(list(falsify.sources), allowed)
    dropped.extend(drop)
    falsify.sources = kept
    return falsify


def _ground_explore_output(
    explore: ExploreOutput, allowed: set[str], dropped: list[str]
) -> ExploreOutput:
    grounded_errors = []
    for item in explore.prediction_errors:
        sources, drop = filter_url_list([str(s) for s in (item.get("sources") or [])], allowed)
        dropped.extend(drop)
        row = dict(item)
        row["sources"] = sources
        grounded_errors.append(row)
    explore.prediction_errors = grounded_errors
    return explore


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in values:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _supersede_matching_beliefs(store: StateStore, statement: str) -> None:
    needle = statement.strip().lower()
    if not needle:
        return
    for entry in store.read_entries("beliefs"):
        if needle[:48] in entry.content.lower() and entry.metadata.get("status") != "superseded":
            metadata = dict(entry.metadata)
            metadata["status"] = "superseded"
            store.update_entry("beliefs", entry.id, metadata=metadata)


def living_snapshot(store: StateStore, *, max_chars: int = 1200) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for name in ("beliefs", "tensions", "analogies", "dead_ends", "discoveries"):
        chunks: list[str] = []
        for entry in store.read_entries(name):
            status = entry.metadata.get("status") or ""
            chunks.append(f"- [{entry.id} status={status}] {entry.content.strip()}")
        text = "\n".join(chunks) if chunks else "(empty)"
        snapshot[name] = text[:max_chars]
    return snapshot


def open_tensions(store: StateStore) -> list[Any]:
    return [
        entry
        for entry in store.read_entries("tensions")
        if str(entry.metadata.get("status") or "open").lower() in {"", "open", "active"}
    ]
