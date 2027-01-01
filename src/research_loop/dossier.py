"""Auditable research dossier generation."""

from __future__ import annotations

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
        "",
        "## Belief shifts",
        "",
        "### Living beliefs",
        "",
    ]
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
            lines.append(f"- `{entry.id}` {content}")
            lines.append(f"  - where_it_breaks: {breaks or '(missing)'}")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])
    lines.extend(["## Falsified dead ends", ""])
    if dead_ends:
        for entry in dead_ends:
            killed = entry.metadata.get("what_killed_it") or _extract_killed(entry.content)
            raw_sources = entry.metadata.get("sources") or extract_http_urls(entry.content)
            sources, _ = filter_url_list([str(s) for s in raw_sources], allowed)
            content, _ = strip_ungrounded_urls(entry.content.strip(), allowed)
            lines.append(f"- `{entry.id}` {content}")
            lines.append(f"  - what killed it: {killed or '(unspecified)'}")
            if sources:
                lines.append(f"  - sources: {', '.join(sources)}")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])
    lines.extend(["## Open tensions", ""])
    open_tensions = [
        entry
        for entry in tensions
        if str(entry.metadata.get("status") or "open").lower() in {"", "open", "active"}
    ]
    lines.extend(_render_entries(open_tensions, allowed) or ["_(none)_", ""])
    lines.extend(["## Concrete experiment proposals", ""])
    proposals = _experiment_proposals(discoveries, open_tensions)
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
        lines.append(f"- `{entry.id}`{suffix} {content}")
    lines.append("")
    return lines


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


def _experiment_proposals(discoveries: list[Entry], tensions: list[Entry]) -> list[str]:
    proposals: list[str] = []
    for entry in discoveries:
        proposals.append(
            f"Test the surviving claim `{entry.id}` with a measurement that could falsify it: "
            f"{entry.content.strip().splitlines()[0][:180]}"
        )
    for entry in tensions:
        proposals.append(
            f"Design a discriminating observation for open tension `{entry.id}`: "
            f"{entry.content.strip().splitlines()[0][:180]}"
        )
    return proposals[:12]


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
