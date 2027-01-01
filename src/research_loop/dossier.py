"""Auditable research dossier generation."""

from __future__ import annotations

import re
from pathlib import Path

from research_loop.loop.grounding import (
    canonicalize_observed,
    collect_living_urls,
    filter_url_list,
    strip_ungrounded_urls,
)
from research_loop.search.urls import extract_http_urls
from research_loop.state.markdown import Entry
from research_loop.state.store import StateStore


def generate_dossier(store: StateStore, *, output: str | Path | None = None) -> Path:
    """Write a clean, auditable dossier.md for the workspace."""
    workspace = store.workspace
    target = Path(output) if output is not None else workspace / "dossier.md"
    checkpoint = store.load_checkpoint()
    brief = ""
    brief_path = workspace / "brief.md"
    if brief_path.is_file():
        brief = brief_path.read_text(encoding="utf-8").strip()

    beliefs = store.read_entries("beliefs")
    archived_beliefs = store.read_archive("beliefs")
    analogies = store.read_entries("analogies")
    archived_analogies = store.read_archive("analogies")
    dead_ends = store.read_entries("dead_ends") + store.read_archive("dead_ends")
    tensions = store.read_entries("tensions")
    discoveries = store.read_entries("discoveries")

    allowed = _dossier_allowed_urls(store, checkpoint.metadata.get("grounded_urls"))
    citations = _citation_index(
        beliefs + archived_beliefs + analogies + archived_analogies + dead_ends + tensions + discoveries,
        allowed,
    )

    lines: list[str] = [
        "# Research dossier",
        "",
        "Auditable snapshot of living state, archived belief history, and grounded citations.",
        "",
        "## Research brief",
        "",
        brief or "_(no brief.md)_",
        "",
        "## Run metadata",
        "",
        f"- Cycle number: {checkpoint.cycle_number}",
        f"- Current stage: {checkpoint.current_stage}",
        f"- Dry cycles: {checkpoint.dry_cycles}",
        f"- Active tension: {checkpoint.active_tension_id or 'none'}",
        f"- Last updated: {checkpoint.last_updated}",
        f"- Last verdict: {checkpoint.metadata.get('last_verdict') or 'n/a'}",
        f"- Last target: {checkpoint.metadata.get('last_target') or 'n/a'}",
        f"- Consecutive same frontier: {checkpoint.consecutive_same_frontier}",
        "",
        "## Prior-Art Audit",
        "",
    ]
    lines.extend(_render_prior_art_audit(checkpoint, allowed))
    lines.extend(
        [
            "## Belief shifts",
            "",
            "### Living beliefs",
            "",
        ]
    )
    lines.extend(_render_entries(beliefs, allowed) or ["_(none)_", ""])
    lines.extend(["### Archived / superseded beliefs", ""])
    lines.extend(_render_entries(archived_beliefs, allowed) or ["_(none)_", ""])
    lines.extend(["## Surviving structural analogies", ""])
    surviving = [
        entry
        for entry in analogies + archived_analogies
        if str(entry.metadata.get("status") or "active") != "falsified"
    ]
    if surviving:
        for entry in surviving:
            breaks = entry.metadata.get("where_it_breaks") or _extract_breaks(entry.content)
            content, _ = strip_ungrounded_urls(entry.content.strip(), allowed)
            content = _format_listish(content)
            mapping = _analogy_mapping_text(content)
            lines.append(f"- `{entry.id}` {mapping}")
            lines.append(f"  - where_it_breaks: {breaks or '(missing)'}")
            sources = _entry_sources(entry, allowed)
            if sources:
                lines.append(f"  - sources: {_format_inline_citations(sources)}")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])
    lines.extend(["## Falsified dead ends", ""])
    if dead_ends:
        for entry in dead_ends:
            killed = entry.metadata.get("what_killed_it") or _extract_killed(entry.content)
            sources = _entry_sources(entry, allowed)
            statement = _dead_end_statement(entry.content)
            statement, _ = strip_ungrounded_urls(statement, allowed)
            statement = _format_listish(statement)
            lines.append(f"- `{entry.id}` {statement}")
            lines.append(f"  - what killed it: {killed or '(unspecified)'}")
            repaired = str(entry.metadata.get("repaired_mechanism") or "").strip()
            if repaired:
                lines.append(f"  - repaired mechanism: {repaired}")
            if sources:
                lines.append(f"  - sources: {_format_inline_citations(sources)}")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])
    lines.extend(["## Open tensions", ""])
    open_tensions = [
        entry
        for entry in tensions
        if str(entry.metadata.get("status") or "open").lower()
        in {"", "open", "active", "unverified"}
    ]
    lines.extend(_render_entries(open_tensions, allowed) or ["_(none)_", ""])
    repairs = [
        entry
        for entry in open_tensions
        if entry.metadata.get("repaired_mechanism") or "repair after" in entry.content.lower()
    ]
    last_repair = str(checkpoint.metadata.get("last_repaired_mechanism") or "").strip()
    if repairs or last_repair:
        lines.extend(["## Constructive repairs", ""])
        if last_repair:
            lines.append(f"- Latest repaired mechanism: {last_repair}")
        for entry in repairs:
            mechanism = str(entry.metadata.get("repaired_mechanism") or "").strip()
            content, _ = strip_ungrounded_urls(entry.content.strip(), allowed)
            lines.append(f"- `{entry.id}` {mechanism or content}")
        lines.append("")
    lines.extend(["## Concrete experiment proposals", ""])
    proposals = _experiment_proposals(
        discoveries,
        open_tensions,
        stored=checkpoint.metadata.get("experiment_proposals"),
    )
    if proposals:
        for item in proposals:
            lines.append(f"- {item}")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])
    lines.extend(["## Grounded primary citations", ""])
    if citations:
        for url in citations:
            lines.append(f"- {url}")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return target


def _render_entries(entries: list[Entry], allowed: set[str]) -> list[str]:
    if not entries:
        return []
    lines: list[str] = []
    for entry in entries:
        status = entry.metadata.get("status") or ""
        suffix = f" ({status})" if status else ""
        content, _ = strip_ungrounded_urls(entry.content.strip(), allowed)
        content = _format_listish(content)
        sources = _entry_sources(entry, allowed)
        citation = f" {_format_inline_citations(sources)}" if sources else ""
        lines.append(f"- `{entry.id}`{suffix} {content}{citation}")
    lines.append("")
    return lines


def _entry_sources(entry: Entry, allowed: set[str]) -> list[str]:
    raw_sources = entry.metadata.get("sources") or []
    blobs: list[str] = []
    if isinstance(raw_sources, list):
        blobs.extend(str(item) for item in raw_sources)
    elif raw_sources:
        blobs.append(str(raw_sources))
    blobs.append(entry.content)
    kept: list[str] = []
    seen: set[str] = set()
    for blob in blobs:
        urls, _ = filter_url_list(extract_http_urls(blob) or ([blob] if blob.startswith("http") else []), allowed)
        for url in urls:
            if url not in seen:
                seen.add(url)
                kept.append(url)
    return kept


def _format_inline_citations(urls: list[str]) -> str:
    return " ".join(f"[{url}]({url})" for url in urls)


def _dead_end_statement(content: str) -> str:
    lines = []
    for line in (content or "").splitlines():
        lowered = line.strip().lower()
        if lowered.startswith("what killed it"):
            continue
        if lowered.startswith("sources:"):
            continue
        if lowered.startswith("reasoning:"):
            continue
        lines.append(line)
    text = "\n".join(line for line in lines if line.strip()).strip()
    return text or content


_PY_LIST_RE = re.compile(r"\[(?:\s*['\"][^'\"]+['\"]\s*,?)+\]")


def _format_listish(value: object) -> str:
    if isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip()]
        return "; ".join(items)
    text = str(value or "")

    def _replace(match: object) -> str:
        raw = match.group(0)  # type: ignore[attr-defined]
        inner = raw[1:-1].strip()
        parts = []
        for chunk in inner.split(","):
            item = chunk.strip().strip("'\"")
            if item:
                parts.append(item)
        return "; ".join(parts) if parts else raw

    return _PY_LIST_RE.sub(_replace, text)


def _analogy_mapping_text(content: str) -> str:
    lines = [
        line
        for line in content.splitlines()
        if "where_it_breaks" not in line.lower()
    ]
    text = "\n".join(line for line in lines if line.strip()).strip()
    return text or content


def _citation_index(entries: list[Entry], allowed: set[str]) -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    for entry in entries:
        meta_sources = entry.metadata.get("sources") or []
        blobs = [entry.content]
        if isinstance(meta_sources, list):
            blobs.extend(str(item) for item in meta_sources)
        elif meta_sources:
            blobs.append(str(meta_sources))
        for blob in blobs:
            kept, _ = filter_url_list(extract_http_urls(blob), allowed)
            for url in kept:
                if url not in seen:
                    seen.add(url)
                    urls.append(url)
    return urls


def _dossier_allowed_urls(store: StateStore, grounded: object) -> set[str]:
    recorded: set[str] = set()
    if isinstance(grounded, list):
        for url in grounded:
            canon = canonicalize_observed(str(url))
            if canon:
                recorded.add(canon)
    if recorded:
        return recorded
    # Workspaces that have not completed a grounded cycle still render stored citations.
    return collect_living_urls(store)


def _experiment_proposals(
    discoveries: list[Entry],
    tensions: list[Entry],
    *,
    stored: object = None,
) -> list[str]:
    proposals: list[str] = []
    if isinstance(stored, list):
        for item in stored:
            if isinstance(item, dict):
                setup = str(item.get("setup") or "").strip()
                metric = str(item.get("metric") or "").strip()
                threshold = str(item.get("threshold") or "").strip()
                falsify = str(item.get("falsification_condition") or "").strip()
                if setup and metric and threshold and falsify:
                    sources = item.get("sources") or []
                    cite = ""
                    if isinstance(sources, list) and sources:
                        cite = " Sources: " + ", ".join(str(url) for url in sources)
                    elif sources:
                        cite = " Sources: " + _format_listish(sources)
                    classification = str(item.get("prior_art_classification") or "").strip()
                    klass = f" Prior-art: {classification}." if classification else ""
                    proposals.append(
                        f"Setup: {_format_listish(setup)} Metric: {_format_listish(metric)} "
                        f"Threshold: {_format_listish(threshold)} "
                        f"Falsify if: {_format_listish(falsify)}.{cite}{klass}"
                    )
            elif str(item).strip():
                proposals.append(_format_listish(item))
        if proposals:
            return proposals[:12]
    for entry in discoveries:
        first = entry.content.strip().splitlines()[0][:180]
        proposals.append(
            f"Setup: hold the protocol fixed and intervene on `{entry.id}` ({first}). "
            "Metric: primary outcome on a held-out split. Threshold: >=10% change vs control. "
            "Falsify if: the predicted effect is absent or reversed."
        )
    for entry in tensions:
        first = entry.content.strip().splitlines()[0][:180]
        proposals.append(
            f"Setup: design a discriminating observation for `{entry.id}` ({first}). "
            "Metric: signed prediction error against the open tension. Threshold: a pre-registered "
            "numeric gap that would decide the tension. Falsify if: the observation matches the "
            "currently favored belief instead of the predicted break."
        )
    return proposals[:12]


def _render_prior_art_audit(checkpoint: object, allowed: set[str]) -> list[str]:
    metadata = getattr(checkpoint, "metadata", {}) or {}
    audits = metadata.get("prior_art_audits") or []
    last = metadata.get("last_prior_art")
    rows: list[dict] = []
    if isinstance(audits, list):
        rows.extend(item for item in audits if isinstance(item, dict))
    if isinstance(last, dict) and last not in rows:
        rows.append(last)
    if not rows:
        return ["_(none)_", ""]
    lines: list[str] = []
    for item in rows[-12:]:
        classification = str(item.get("classification") or "unclassified")
        mechanism = str(item.get("mechanism") or "").strip() or "(mechanism unspecified)"
        work = str(item.get("closest_prior_work") or "").strip()
        delta = str(item.get("delta") or "").strip()
        queries = item.get("checked_queries") or []
        urls, _ = filter_url_list(
            [str(url) for url in (item.get("closest_prior_urls") or [])],
            allowed,
        )
        mechanism, _ = strip_ungrounded_urls(mechanism, allowed)
        lines.append(f"- {classification}: {mechanism}")
        if work:
            lines.append(f"  - closest prior work: {work}")
        if delta:
            lines.append(f"  - delta: {delta}")
        if queries:
            rendered = "; ".join(str(query) for query in queries if str(query).strip())
            if rendered:
                lines.append(f"  - checked queries: {rendered}")
        if urls:
            lines.append(f"  - sources: {_format_inline_citations(urls)}")
        rationale = str(item.get("rationale") or "").strip()
        if rationale:
            rationale, _ = strip_ungrounded_urls(rationale, allowed)
            lines.append(f"  - rationale: {rationale}")
    lines.append("")
    history = getattr(checkpoint, "frontier_history", None) or []
    if history:
        lines.append("Recent frontier threads:")
        for thread in history[-6:]:
            if isinstance(thread, dict):
                label = thread.get("label") or thread.get("key") or ""
                lines.append(f"- {label}")
            else:
                lines.append(f"- {thread}")
        lines.append("")
    return lines


def _extract_breaks(content: str) -> str:
    for line in content.splitlines():
        if "where_it_breaks" in line.lower():
            return line.split(":", 1)[-1].strip()
    return ""


def _extract_killed(content: str) -> str:
    for line in content.splitlines():
        if line.lower().startswith("what killed it"):
            return line.split(":", 1)[-1].strip()
    return ""
