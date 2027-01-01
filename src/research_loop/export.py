"""Paper-ready export bundles for a research workspace."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from research_loop import __version__
from research_loop.dossier import generate_dossier
from research_loop.loop.grounding import collect_living_urls, filter_url_list
from research_loop.search.urls import canonicalize_url, extract_http_urls, is_http_url
from research_loop.state.markdown import Entry
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TELEMETRY_FILENAME, TelemetryStore

_ARXIV_ID_RE = re.compile(
    r"arxiv\.org/(?:abs|pdf|html)/([0-9]+\.[0-9]+)(?:v\d+)?",
    re.IGNORECASE,
)
_BIB_SAFE_RE = re.compile(r"[^A-Za-z0-9]+")


def resolve_workspace(project: str | Path) -> Path:
    """Accept a workspace path or a project id under the default catalog."""
    raw = Path(project)
    if raw.exists():
        return raw
    from research_loop.api.projects import ProjectCatalog

    catalog = ProjectCatalog()
    try:
        path = catalog.project_dir(str(project))
    except Exception as exc:
        raise FileNotFoundError(f"workspace or project {project!r} not found") from exc
    if path.is_dir():
        return path
    raise FileNotFoundError(f"workspace or project {project!r} not found")


def export_paper_bundle(
    workspace: str | Path,
    output_dir: str | Path,
) -> Path:
    """Write a self-contained paper-ready bundle and return the output directory."""
    store = StateStore(workspace)
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)

    generate_dossier(store, output=store.workspace / "dossier.md")
    telemetry = TelemetryStore(store.workspace).load().to_dict()
    sources = _collect_sources(store, telemetry)
    citations = _citation_map(sources)

    (target / "synthesis.md").write_text(
        _render_synthesis(store, citations),
        encoding="utf-8",
    )
    (target / "references.bib").write_text(_render_bibtex(sources), encoding="utf-8")
    (target / "dead_ends.md").write_text(_render_dead_ends_table(store, citations), encoding="utf-8")
    (target / "gaps.md").write_text(_render_gaps(store, citations), encoding="utf-8")
    (target / "telemetry.json").write_text(
        json.dumps(telemetry, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (target / "README.md").write_text(_render_bundle_readme(store, target), encoding="utf-8")
    dossier_src = store.workspace / "dossier.md"
    if dossier_src.is_file():
        (target / "dossier.md").write_text(dossier_src.read_text(encoding="utf-8"), encoding="utf-8")
    meta = {
        "format": "paper",
        "research_loop_version": __version__,
        "workspace": str(store.workspace),
        "cycle_number": store.load_checkpoint().cycle_number,
        "source_count": len(sources),
        "telemetry_file": TELEMETRY_FILENAME,
    }
    (target / "export.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def _collect_sources(store: StateStore, telemetry: dict[str, Any]) -> list[dict[str, str]]:
    found: dict[str, dict[str, str]] = {}

    def _add(url: str, title: str = "") -> None:
        if not is_http_url(url):
            return
        try:
            canon = canonicalize_url(url)
        except Exception:
            canon = url.strip()
        row = found.get(canon) or {"url": canon, "title": "", "arxiv_id": _arxiv_id(canon)}
        if title and not row["title"]:
            row["title"] = title.strip()
        found[canon] = row

    allowed = collect_living_urls(store)
    for name in ("beliefs", "tensions", "analogies", "dead_ends", "discoveries"):
        for entry in store.read_entries(name) + store.read_archive(name):
            for url in _entry_urls(entry, allowed):
                _add(url, title=_first_line(entry.content))
    for item in telemetry.get("searches") or []:
        if isinstance(item, dict):
            _add(str(item.get("url") or ""), title=str(item.get("title") or ""))
    checkpoint = store.load_checkpoint()
    for url in checkpoint.metadata.get("grounded_urls") or []:
        _add(str(url))
    return [found[key] for key in found]


def _citation_map(sources: list[dict[str, str]]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for index, source in enumerate(sources, start=1):
        key = _bib_key(source, index)
        while key in used:
            key = f"{key}{index}"
        used.add(key)
        mapping[source["url"]] = key
        source["bib_key"] = key
    return mapping


def _render_synthesis(store: StateStore, citations: dict[str, str]) -> str:
    checkpoint = store.load_checkpoint()
    brief = ""
    brief_path = store.workspace / "brief.md"
    if brief_path.is_file():
        brief = brief_path.read_text(encoding="utf-8").strip()
    lines = [
        "# Literature synthesis",
        "",
        "Paper-ready summary generated by research-loop. Citations use BibTeX keys from `references.bib`.",
        "",
        "## Research brief",
        "",
        brief or "_(no brief.md)_",
        "",
        "## Run snapshot",
        "",
        f"- Cycle: {checkpoint.cycle_number}",
        f"- Stage: {checkpoint.current_stage}",
        f"- Last verdict: {checkpoint.metadata.get('last_verdict') or 'n/a'}",
        f"- Last target: {checkpoint.metadata.get('last_target') or 'n/a'}",
        "",
        "## Living beliefs",
        "",
    ]
    lines.extend(_render_cited_entries(store.read_entries("beliefs"), citations) or ["_(none)_", ""])
    lines.extend(["## Discoveries and surviving claims", ""])
    lines.extend(_render_cited_entries(store.read_entries("discoveries"), citations) or ["_(none)_", ""])
    lines.extend(["## Structural analogies", ""])
    lines.extend(_render_cited_entries(store.read_entries("analogies"), citations) or ["_(none)_", ""])
    lines.extend(["## Open tensions", ""])
    open_tensions = [
        entry
        for entry in store.read_entries("tensions")
        if str(entry.metadata.get("status") or "open").lower() in {"", "open", "active", "unverified"}
    ]
    lines.extend(_render_cited_entries(open_tensions, citations) or ["_(none)_", ""])
    lines.extend(["## Prior-art notes", ""])
    last = checkpoint.metadata.get("last_prior_art")
    if isinstance(last, dict):
        lines.append(
            f"- {last.get('classification')}: {last.get('mechanism') or last.get('closest_prior_work') or ''}"
        )
        for url in last.get("closest_prior_urls") or []:
            key = citations.get(_canon(str(url)))
            if key:
                lines.append(f"  - [@{key}]")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])
    return "\n".join(lines).rstrip() + "\n"


def _render_dead_ends_table(store: StateStore, citations: dict[str, str]) -> str:
    entries = store.read_entries("dead_ends") + store.read_archive("dead_ends")
    lines = [
        "# Falsified hypotheses and dead ends",
        "",
        "| ID | Hypothesis | What killed it | Citations |",
        "| --- | --- | --- | --- |",
    ]
    if not entries:
        lines.append("| — | _(none)_ | — | — |")
        lines.append("")
        return "\n".join(lines)
    for entry in entries:
        statement = _escape_table(_first_line(entry.content) or entry.id)
        killed = _escape_table(
            str(entry.metadata.get("what_killed_it") or _extract_killed(entry.content) or "unspecified")
        )
        cites = ", ".join(
            f"@{citations[url]}" for url in _entry_urls(entry, set(citations)) if url in citations
        ) or "—"
        lines.append(f"| `{entry.id}` | {statement} | {killed} | {cites} |")
    lines.append("")
    return "\n".join(lines)


def _render_gaps(store: StateStore, citations: dict[str, str]) -> str:
    lines = [
        "# Open gaps and discoveries",
        "",
        "## Open tensions",
        "",
    ]
    open_tensions = [
        entry
        for entry in store.read_entries("tensions")
        if str(entry.metadata.get("status") or "open").lower() in {"", "open", "active", "unverified"}
    ]
    lines.extend(_render_cited_entries(open_tensions, citations) or ["_(none)_", ""])
    lines.extend(["## Discoveries", ""])
    lines.extend(_render_cited_entries(store.read_entries("discoveries"), citations) or ["_(none)_", ""])
    checkpoint = store.load_checkpoint()
    last = checkpoint.metadata.get("last_prior_art")
    lines.extend(["## Prior-art gap classification", ""])
    if isinstance(last, dict):
        lines.append(f"- Classification: {last.get('classification') or 'unclassified'}")
        if last.get("delta"):
            lines.append(f"- Remaining delta: {last.get('delta')}")
        if last.get("rationale"):
            lines.append(f"- Rationale: {last.get('rationale')}")
        lines.append("")
    else:
        lines.extend(["_(none)_", ""])
    return "\n".join(lines).rstrip() + "\n"


def _render_bibtex(sources: list[dict[str, str]]) -> str:
    if not sources:
        return "% No verified http(s) sources were recorded in this workspace.\n"
    blocks: list[str] = []
    for source in sources:
        key = source.get("bib_key") or _bib_key(source, 1)
        title = _bib_escape(source.get("title") or source["url"])
        url = source["url"]
        arxiv_id = source.get("arxiv_id") or ""
        if arxiv_id:
            blocks.append(
                "\n".join(
                    [
                        f"@article{{{key},",
                        f"  title = {{{title}}},",
                        f"  journal = {{arXiv preprint arXiv:{arxiv_id}}},",
                        f"  eprint = {{{arxiv_id}}},",
                        "  archivePrefix = {arXiv},",
                        f"  url = {{{url}}},",
                        "}",
                    ]
                )
            )
        else:
            blocks.append(
                "\n".join(
                    [
                        f"@misc{{{key},",
                        f"  title = {{{title}}},",
                        f"  howpublished = {{\\url{{{url}}}}},",
                        f"  url = {{{url}}},",
                        "}",
                    ]
                )
            )
    return "\n\n".join(blocks) + "\n"


def _render_bundle_readme(store: StateStore, target: Path) -> str:
    checkpoint = store.load_checkpoint()
    return (
        "# Paper-ready export\n\n"
        f"Generated by research-loop {__version__} from `{store.workspace}` "
        f"after cycle {checkpoint.cycle_number}.\n\n"
        "- `synthesis.md` — literature synthesis with BibTeX citation keys\n"
        "- `references.bib` — BibTeX for verified arXiv/URL sources\n"
        "- `dead_ends.md` — falsified hypotheses and dead-ends table\n"
        "- `gaps.md` — open gaps, tensions, and discoveries\n"
        "- `telemetry.json` — full run telemetry metadata\n"
        "- `dossier.md` — auditable living-state dossier\n"
        "- `export.json` — bundle metadata\n"
    )


def _render_cited_entries(entries: list[Entry], citations: dict[str, str]) -> list[str]:
    if not entries:
        return []
    lines: list[str] = []
    for entry in entries:
        cites = " ".join(
            f"[@{citations[url]}]" for url in _entry_urls(entry, set(citations)) if url in citations
        )
        body = entry.content.strip().replace("\n", " ")
        suffix = f" {cites}" if cites else ""
        lines.append(f"- `{entry.id}` {body}{suffix}")
    lines.append("")
    return lines


def _entry_urls(entry: Entry, allowed: set[str]) -> list[str]:
    blobs = [entry.content]
    sources = entry.metadata.get("sources") or []
    if isinstance(sources, list):
        blobs.extend(str(item) for item in sources)
    elif sources:
        blobs.append(str(sources))
    urls: list[str] = []
    seen: set[str] = set()
    for blob in blobs:
        extracted = extract_http_urls(blob)
        kept, _ = filter_url_list(extracted or ([blob] if str(blob).startswith("http") else []), allowed or set(extracted))
        for url in kept:
            canon = _canon(url)
            if canon not in seen:
                seen.add(canon)
                urls.append(canon)
    return urls


def _arxiv_id(url: str) -> str:
    match = _ARXIV_ID_RE.search(url or "")
    return match.group(1) if match else ""


def _bib_key(source: dict[str, str], index: int) -> str:
    arxiv_id = source.get("arxiv_id") or ""
    if arxiv_id:
        return "arxiv" + arxiv_id.replace(".", "")
    host = ""
    try:
        from urllib.parse import urlparse

        host = (urlparse(source["url"]).hostname or "src").replace(".", "")
    except Exception:
        host = "src"
    slug = _BIB_SAFE_RE.sub("", host)[:18] or "src"
    return f"{slug}{index}"


def _bib_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _canon(url: str) -> str:
    try:
        return canonicalize_url(url)
    except Exception:
        return url.strip()


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _extract_killed(content: str) -> str:
    for line in (content or "").splitlines():
        if line.lower().startswith("what killed it"):
            return line.split(":", 1)[-1].strip()
    return ""


def _escape_table(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")
