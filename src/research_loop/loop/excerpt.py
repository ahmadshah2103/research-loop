"""Smart excerpts of fetched documents for LLM prompts."""

from __future__ import annotations

import re

DEFAULT_MAX_FETCHED_PAGE_CHARS = 10_000

_HEADING_RE = re.compile(
    r"^(?:"
    r"abstract|summary|introduction|background|related work|methods?|"
    r"materials and methods|results?|discussion|conclusions?|references|"
    r"appendix|acknowledg(?:e)?ments?|table\s+\d+|figure\s+\d+"
    r")\b",
    re.IGNORECASE,
)
_TABLE_LINE_RE = re.compile(r"\|.+\||\t.+\t")
_ABSTRACT_RE = re.compile(r"\babstract\b[:\s]", re.IGNORECASE)


def excerpt_document(text: str, *, max_chars: int = DEFAULT_MAX_FETCHED_PAGE_CHARS) -> str:
    """Trim *text* to *max_chars*, keeping abstract, section leads, and tables.

    Full fetched pages can exceed 100K characters. Prompts keep a structured
    excerpt so a 24/7 loop does not stuff raw HTML-derived bodies into every
    stage. Grounding still uses the original page text stored on the cycle.
    """
    raw = text or ""
    cap = max(1, int(max_chars))
    if len(raw) <= cap:
        return raw

    lines = raw.splitlines() or [raw]
    abstract = _extract_abstract(raw)
    tables = _extract_tables(lines)
    sections = _extract_section_leads(lines)

    parts: list[str] = []
    remaining = cap

    def _add(chunk: str, *, budget: int | None = None) -> None:
        nonlocal remaining
        piece = (chunk or "").strip()
        if not piece or remaining <= 0:
            return
        limit = remaining if budget is None else min(remaining, budget)
        if limit <= 0:
            return
        if len(piece) > limit:
            piece = piece[: max(0, limit - 1)].rstrip() + "…"
        if piece and piece not in parts:
            parts.append(piece)
            remaining -= len(piece) + 1

    table_budget = min(remaining, max(400, cap // 5))
    section_budget = min(remaining, max(800, cap // 3))
    abstract_budget = min(remaining, max(600, cap // 4))

    _add(abstract or raw[:abstract_budget], budget=abstract_budget)
    table_used_before = remaining
    for table in tables:
        if table_used_before - remaining >= table_budget:
            break
        _add(table, budget=min(remaining, table_budget))
    section_used_before = remaining
    for section in sections:
        if section_used_before - remaining >= section_budget:
            break
        _add(section, budget=min(remaining, 900))
    if remaining > 80:
        _add(raw, budget=remaining)

    excerpt = "\n\n".join(parts).strip()
    if len(excerpt) > cap:
        excerpt = excerpt[: cap - 1].rstrip() + "…"
    elif excerpt != raw and not excerpt.endswith("…"):
        excerpt = excerpt.rstrip() + "\n…"
    return excerpt[:cap]


def excerpt_fetched_pages(
    pages: list[dict],
    *,
    max_chars: int = DEFAULT_MAX_FETCHED_PAGE_CHARS,
) -> list[dict]:
    """Return prompt-safe copies of fetched pages with excerpted ``text``."""
    excerpted: list[dict] = []
    for page in pages or []:
        if not isinstance(page, dict):
            continue
        row = dict(page)
        original = str(row.get("text") or "")
        trimmed = excerpt_document(original, max_chars=max_chars)
        row["text"] = trimmed
        if trimmed != original:
            row["truncated"] = True
            row["excerpt_chars"] = len(trimmed)
            row["original_chars"] = len(original)
        excerpted.append(row)
    return excerpted


def _extract_abstract(text: str) -> str:
    match = _ABSTRACT_RE.search(text or "")
    if not match:
        return (text or "")[:1200]
    return (text or "")[match.start() : match.start() + 1200]


def _extract_tables(lines: list[str]) -> list[str]:
    tables: list[str] = []
    current: list[str] = []
    for line in lines:
        stripped = line.strip()
        if _TABLE_LINE_RE.search(line) or stripped.lower().startswith("table "):
            current.append(line)
            continue
        if current:
            tables.append("\n".join(current))
            current = []
    if current:
        tables.append("\n".join(current))
    return tables


def _extract_section_leads(lines: list[str]) -> list[str]:
    sections: list[str] = []
    current: list[str] = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if _HEADING_RE.match(stripped):
            if current:
                sections.append("\n".join(current[:10]))
            current = [stripped]
            in_section = True
            continue
        if in_section:
            current.append(line)
            if len(current) >= 10:
                sections.append("\n".join(current))
                current = []
                in_section = False
    if current:
        sections.append("\n".join(current[:10]))
    return sections
