"""Stage 4: compress living state, track dry cycles, archive overflow via the store."""

from __future__ import annotations

import re
from typing import Any

from research_loop.loop.grounding import (
    filter_url_list,
    record_dropped,
    strip_ungrounded_urls,
)
from research_loop.loop.schemas import (
    Analogy,
    CompressAnalogy,
    CompressBelief,
    CompressDeadEnd,
    CompressDiscovery,
    CompressOutput,
    CompressTension,
    ExperimentProposal,
    ExploreOutput,
    FalsifyOutput,
    TargetOutput,
)
from research_loop.search.urls import extract_http_urls
from research_loop.state.markdown import new_entry_id
from research_loop.state.store import StateStore

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_FLUID_TOKENS = {
    "water",
    "fluid",
    "fluids",
    "liquid",
    "hydraulic",
    "hydro",
    "hydrodynamic",
    "flow",
    "flows",
}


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
        self.experiment_proposals: list[dict[str, Any]] = []
        self.used_llm: bool = False


def compress_cycle(
    store: StateStore,
    *,
    target: TargetOutput,
    explore: ExploreOutput,
    falsify: FalsifyOutput,
    dry_cycles: int,
    allowed_urls: set[str] | None = None,
    compressed: CompressOutput | None = None,
) -> CompressResult:
    allowed = set(allowed_urls or [])
    dropped: list[str] = []
    falsify = _ground_falsify_output(falsify, allowed, dropped)
    explore = _ground_explore_output(explore, allowed, dropped)
    plan = compressed if compressed is not None else deterministic_compress_plan(
        store, target=target, explore=explore, falsify=falsify
    )
    applied = apply_compress_plan(
        store,
        plan=plan,
        target=target,
        explore=explore,
        falsify=falsify,
        allowed=allowed,
        dropped=dropped,
    )
    record_dropped(dropped, where="compress")

    cited_counterexample = applied.cited_counterexample
    genuine = applied.belief_shift or applied.tension_resolved or cited_counterexample
    if falsify.verdict == "falsified" and (falsify.sources or falsify.what_killed_it):
        genuine = True
        applied.tension_resolved = True
    next_dry = 0 if genuine else dry_cycles + 1
    result = CompressResult(
        belief_shift=applied.belief_shift,
        tension_resolved=applied.tension_resolved,
        dry_cycles=next_dry,
    )
    result.dropped_urls = _unique(dropped)
    result.experiment_proposals = [item.to_dict() for item in applied.experiment_proposals]
    result.used_llm = compressed is not None
    return result


def deterministic_compress_plan(
    store: StateStore,
    *,
    target: TargetOutput,
    explore: ExploreOutput,
    falsify: FalsifyOutput,
) -> CompressOutput:
    sources = list(falsify.sources)
    beliefs: list[CompressBelief] = []
    discoveries: list[CompressDiscovery] = []
    dead_ends: list[CompressDeadEnd] = []
    tensions: list[CompressTension] = []
    analogies: list[CompressAnalogy] = []

    if falsify.verdict == "falsified":
        killed = falsify.what_killed_it or falsify.reasoning
        dead_ends.append(
            CompressDeadEnd(
                statement=f"Falsified: {target.statement}",
                what_killed_it=killed,
                sources=sources,
            )
        )
    elif falsify.verdict == "narrowed":
        statement = falsify.narrowed_statement or target.statement
        beliefs.append(
            CompressBelief(
                statement=f"Narrowed belief: {statement}",
                sources=sources,
                action="sharpen",
            )
        )
    else:
        for belief in explore.candidate_beliefs:
            beliefs.append(CompressBelief(statement=belief, sources=sources, action="add"))
        if explore.candidate_beliefs:
            discoveries.append(
                CompressDiscovery(
                    statement=f"Surviving hypothesis: {target.statement}\n{falsify.reasoning}",
                    sources=sources,
                )
            )

    existing_domains = _existing_analogy_domains(store)
    for analogy in explore.analogies:
        if _near_duplicate_domain(analogy.source_domain, existing_domains):
            continue
        analogies.append(_analogy_from_explore(analogy, sources))
        existing_domains.append(analogy.source_domain)

    for error in explore.prediction_errors:
        claim = str(error.get("claim") or error.get("contradiction") or "").strip()
        if not claim:
            continue
        contradiction = str(error.get("contradiction") or "").strip()
        statement = claim if not contradiction else f"{claim}\nContradicting evidence: {contradiction}"
        tensions.append(
            CompressTension(
                statement=f"{statement}\nTarget: {target.statement}",
                sources=[str(item) for item in (error.get("sources") or [])],
                status="open",
                contradicting_evidence=contradiction,
            )
        )

    proposals = _fallback_proposals(target, falsify, sources)
    return CompressOutput(
        beliefs=beliefs,
        tensions=tensions,
        analogies=analogies,
        discoveries=discoveries,
        dead_ends=dead_ends,
        experiment_proposals=proposals,
        belief_shift=bool(beliefs),
        tension_resolved=falsify.verdict == "falsified",
    )


class _Applied:
    def __init__(self) -> None:
        self.belief_shift = False
        self.tension_resolved = False
        self.cited_counterexample = False
        self.experiment_proposals: list[ExperimentProposal] = []


def apply_compress_plan(
    store: StateStore,
    *,
    plan: CompressOutput,
    target: TargetOutput,
    explore: ExploreOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> _Applied:
    applied = _Applied()
    surviving = falsify.verdict in {"survives", "narrowed"}

    if falsify.verdict == "falsified":
        _write_dead_ends(store, plan, target, falsify, allowed, dropped)
        applied.cited_counterexample = bool(falsify.sources) or bool(falsify.what_killed_it)
        applied.tension_resolved = _resolve_tension(store, target, falsify) or True

    if surviving:
        wrote_belief = _write_beliefs(store, plan, target, falsify, allowed, dropped)
        wrote_discovery = _write_discoveries(store, plan, falsify, allowed, dropped)
        applied.belief_shift = wrote_belief
        if falsify.verdict == "narrowed" and wrote_belief:
            _supersede_matching_beliefs(store, target.statement)
        if (
            falsify.verdict == "survives"
            and target.tension_id
            and _should_resolve_surviving_tension(explore, falsify)
            and wrote_belief
        ):
            applied.tension_resolved = _resolve_tension(store, target, falsify)
        if falsify.verdict == "narrowed" and target.tension_id and wrote_belief:
            _update_tension_statement(store, target, falsify)
        _ = wrote_discovery

    _write_tensions(store, plan, target, allowed, dropped)
    if falsify.verdict != "falsified":
        _write_analogies(store, plan, falsify, allowed, dropped)

    grounded_proposals: list[ExperimentProposal] = []
    for proposal in plan.experiment_proposals:
        sources, drop = filter_url_list(list(proposal.sources), allowed)
        dropped.extend(drop)
        grounded_proposals.append(
            ExperimentProposal(
                setup=proposal.setup,
                metric=proposal.metric,
                threshold=proposal.threshold,
                falsification_condition=proposal.falsification_condition,
                sources=sources,
            )
        )
    applied.experiment_proposals = grounded_proposals or _fallback_proposals(
        target, falsify, list(falsify.sources)
    )
    return applied


def _write_beliefs(
    store: StateStore,
    plan: CompressOutput,
    target: TargetOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> bool:
    wrote = False
    candidates = list(plan.beliefs)
    if not candidates and falsify.verdict == "narrowed":
        statement = falsify.narrowed_statement or target.statement
        candidates = [
            CompressBelief(
                statement=f"Narrowed belief: {statement}",
                sources=list(falsify.sources),
                action="sharpen",
            )
        ]
    for belief in candidates:
        content, drop = strip_ungrounded_urls(belief.statement, allowed)
        dropped.extend(drop)
        sources = _claim_sources(content, belief.sources or falsify.sources, allowed, dropped)
        if not sources:
            _write_unverified_tension(
                store,
                content or belief.statement,
                kind="belief",
                allowed=allowed,
                dropped=dropped,
            )
            continue
        store.add_entry(
            "beliefs",
            content,
            entry_id=new_entry_id("bel"),
            metadata={
                "status": "active",
                "sources": sources,
                "from_verdict": falsify.verdict,
                "action": belief.action,
            },
        )
        wrote = True
    return wrote


def _write_discoveries(
    store: StateStore,
    plan: CompressOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> bool:
    if falsify.verdict != "survives":
        return False
    wrote = False
    for discovery in plan.discoveries:
        content, drop = strip_ungrounded_urls(discovery.statement, allowed)
        dropped.extend(drop)
        sources = _claim_sources(content, discovery.sources or falsify.sources, allowed, dropped)
        if not sources:
            _write_unverified_tension(
                store,
                content or discovery.statement,
                kind="discovery",
                allowed=allowed,
                dropped=dropped,
            )
            continue
        store.add_entry(
            "discoveries",
            content,
            entry_id=new_entry_id("dis"),
            metadata={"status": "active", "sources": sources, "pinned": False},
        )
        wrote = True
    return wrote


def _write_dead_ends(
    store: StateStore,
    plan: CompressOutput,
    target: TargetOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> None:
    items = list(plan.dead_ends)
    if not items:
        items = [
            CompressDeadEnd(
                statement=f"Falsified: {target.statement}",
                what_killed_it=falsify.what_killed_it or falsify.reasoning,
                sources=list(falsify.sources),
            )
        ]
    for item in items:
        sources_text = ", ".join(item.sources or falsify.sources) or "no grounded URL recorded"
        content = (
            f"{item.statement}\n"
            f"What killed it: {item.what_killed_it}\n"
            f"Reasoning: {falsify.reasoning}\n"
            f"Sources: {sources_text}"
        )
        content, drop = strip_ungrounded_urls(content, allowed)
        dropped.extend(drop)
        sources = _claim_sources(content, item.sources or falsify.sources, allowed, dropped)
        store.add_entry(
            "dead_ends",
            content,
            entry_id=new_entry_id("ded"),
            metadata={
                "status": "resolved",
                "what_killed_it": item.what_killed_it,
                "sources": sources,
                "verdict": "falsified",
            },
        )


def _write_tensions(
    store: StateStore,
    plan: CompressOutput,
    target: TargetOutput,
    allowed: set[str],
    dropped: list[str],
) -> None:
    for tension in plan.tensions:
        sources, drop_src = filter_url_list(list(tension.sources), allowed)
        dropped.extend(drop_src)
        body = tension.statement
        if tension.contradicting_evidence and tension.contradicting_evidence not in body:
            body = f"{body}\nContradicting evidence: {tension.contradicting_evidence}"
        content, drop = strip_ungrounded_urls(body, allowed)
        dropped.extend(drop)
        status = tension.status if tension.status in {"open", "resolved", "unverified"} else "open"
        store.add_entry(
            "tensions",
            content,
            entry_id=new_entry_id("ten"),
            metadata={
                "status": status,
                "sources": sources,
                "contradicting_evidence": tension.contradicting_evidence,
                "target": target.statement,
            },
        )


def _write_analogies(
    store: StateStore,
    plan: CompressOutput,
    falsify: FalsifyOutput,
    allowed: set[str],
    dropped: list[str],
) -> None:
    status = "active" if falsify.verdict == "survives" else "tentative"
    existing = _existing_analogy_domains(store)
    analogies = list(plan.analogies)
    for analogy in analogies:
        if _near_duplicate_domain(analogy.source_domain, existing):
            continue
        content = (
            f"{analogy.source_domain} → {analogy.target_domain}: {analogy.mapping}\n"
            f"where_it_breaks: {analogy.where_it_breaks}"
        )
        content, drop = strip_ungrounded_urls(content, allowed)
        dropped.extend(drop)
        sources = _claim_sources(content, analogy.sources or falsify.sources, allowed, dropped)
        store.add_entry(
            "analogies",
            content,
            entry_id=new_entry_id("ana"),
            metadata={
                "status": status,
                "where_it_breaks": analogy.where_it_breaks,
                "source_domain": analogy.source_domain,
                "target_domain": analogy.target_domain,
                "sources": sources,
            },
        )
        existing.append(analogy.source_domain)


def _write_unverified_tension(
    store: StateStore,
    statement: str,
    *,
    kind: str,
    allowed: set[str],
    dropped: list[str],
) -> None:
    content, drop = strip_ungrounded_urls(statement, allowed)
    dropped.extend(drop)
    note = (
        f"Unverified {kind}: lacked grounded citations after URL filtering.\n"
        f"{content or statement}"
    )
    store.add_entry(
        "tensions",
        note,
        entry_id=new_entry_id("ten"),
        metadata={
            "status": "unverified",
            "unverified_kind": kind,
            "sources": [],
            "note": "status: unverified — lacked grounded citations",
        },
    )


def _claim_sources(
    content: str,
    sources: list[str],
    allowed: set[str],
    dropped: list[str],
) -> list[str]:
    raw = list(sources) + extract_http_urls(content)
    kept, drop = filter_url_list(raw, allowed)
    dropped.extend(drop)
    return kept


def _resolve_tension(store: StateStore, target: TargetOutput, falsify: FalsifyOutput) -> bool:
    tension_id = target.tension_id
    if not tension_id:
        return False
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
        return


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


def _analogy_from_explore(analogy: Analogy, sources: list[str]) -> CompressAnalogy:
    return CompressAnalogy(
        source_domain=analogy.source_domain,
        target_domain=analogy.target_domain,
        mapping=analogy.mapping,
        where_it_breaks=analogy.where_it_breaks,
        sources=list(sources),
    )


def _existing_analogy_domains(store: StateStore) -> list[str]:
    domains: list[str] = []
    for entry in store.read_entries("analogies"):
        domain = str(entry.metadata.get("source_domain") or "").strip()
        if domain:
            domains.append(domain)
            continue
        first = entry.content.strip().split("→", 1)[0].strip()
        if first:
            domains.append(first)
    return domains


def _tokens(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall((text or "").lower()) if len(tok) > 2}


def _near_duplicate_domain(domain: str, existing: list[str]) -> bool:
    needle = (domain or "").strip().lower()
    if not needle:
        return False
    needle_tokens = _tokens(domain)
    needle_fluid = bool(needle_tokens & _FLUID_TOKENS) or any(
        alias in needle for alias in ("water", "fluid")
    )
    for other in existing:
        hay = (other or "").strip().lower()
        if not hay:
            continue
        if needle == hay or needle in hay or hay in needle:
            return True
        other_tokens = _tokens(other)
        if needle_tokens and other_tokens:
            overlap = len(needle_tokens & other_tokens) / max(1, min(len(needle_tokens), len(other_tokens)))
            if overlap >= 0.6:
                return True
        other_fluid = bool(other_tokens & _FLUID_TOKENS) or any(
            alias in hay for alias in ("water", "fluid")
        )
        if needle_fluid and other_fluid:
            return True
    return False


def _fallback_proposals(
    target: TargetOutput, falsify: FalsifyOutput, sources: list[str]
) -> list[ExperimentProposal]:
    prediction = target.falsifiable_prediction or target.statement
    return [
        ExperimentProposal(
            setup=(
                f"Hold the protocol fixed and intervene on the targeted mechanism for: "
                f"{target.statement}"
            ),
            metric="Primary outcome named in the falsifiable prediction, measured on a held-out split",
            threshold="A pre-registered change of at least 10% versus the control condition",
            falsification_condition=(
                f"The predicted effect is absent or reversed: {prediction}"
            ),
            sources=list(sources),
        )
    ]


def merge_llm_plan_with_stage_defaults(
    plan: CompressOutput,
    fallback: CompressOutput,
) -> CompressOutput:
    """Keep LLM sharpening, but fill any omitted lists from the deterministic plan."""
    return CompressOutput(
        beliefs=plan.beliefs or fallback.beliefs,
        tensions=_merge_tensions(plan.tensions, fallback.tensions),
        analogies=plan.analogies or fallback.analogies,
        discoveries=plan.discoveries or fallback.discoveries,
        dead_ends=plan.dead_ends or fallback.dead_ends,
        experiment_proposals=plan.experiment_proposals or fallback.experiment_proposals,
        belief_shift=plan.belief_shift or fallback.belief_shift,
        tension_resolved=plan.tension_resolved or fallback.tension_resolved,
    )


def _merge_tensions(
    primary: list[CompressTension], fallback: list[CompressTension]
) -> list[CompressTension]:
    if not primary:
        return list(fallback)
    merged = list(primary)
    seen = {item.statement.strip().lower() for item in primary}
    for item in fallback:
        key = item.statement.strip().lower()
        if key not in seen:
            merged.append(item)
            seen.add(key)
    return merged
