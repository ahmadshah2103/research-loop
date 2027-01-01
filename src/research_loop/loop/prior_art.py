"""Mandatory prior-art / literature-review gate between Falsify and Compress."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from research_loop.loop.grounding import filter_url_list, strip_ungrounded_urls
from research_loop.loop.jsonutil import JSONParseError
from research_loop.loop.queries import extract_keyword_query
from research_loop.loop.schemas import FalsifyOutput, TargetOutput
from research_loop.search.urls import canonicalize_url, extract_http_urls, is_http_url

PRIOR_ART_CLASSES = ("already_exists", "incremental_variant", "genuinely_open_gap")

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*")
_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "into",
    "onto",
    "over",
    "under",
    "when",
    "than",
    "then",
    "also",
    "using",
    "used",
    "use",
    "via",
    "are",
    "was",
    "were",
    "been",
    "being",
    "have",
    "has",
    "had",
    "not",
    "but",
    "its",
    "their",
    "our",
    "can",
    "may",
    "will",
    "would",
    "should",
    "could",
    "about",
    "after",
    "before",
    "between",
    "through",
    "during",
    "without",
    "within",
    "across",
    "based",
    "such",
    "more",
    "most",
    "some",
    "any",
    "all",
    "each",
    "other",
    "mechanism",
    "proposed",
    "hypothesis",
    "predicts",
    "prediction",
    "research",
    "study",
    "paper",
    "result",
    "results",
}

# Core mechanism tokens mapped onto standard literature synonyms.
_SYNONYMS: dict[str, str] = {
    "sprt": "sequential probability ratio test",
    "wald": "sequential probability ratio test",
    "wald-sprt": "sequential probability ratio test",
    "waldsprt": "sequential probability ratio test",
    "hnsw": "hierarchical navigable small world",
    "ann": "approximate nearest neighbor",
    "anns": "approximate nearest neighbor search",
    "ivf": "inverted file index",
    "diskann": "diskann graph search",
    "pq": "product quantization",
    "lsh": "locality sensitive hashing",
    "early-termination": "adaptive early termination",
    "earlytermination": "adaptive early termination",
    "filtered": "predicate filtered search",
    "prefilter": "pre filter scan",
    "pre-filter": "pre filter scan",
    "postfilter": "post filter scan",
    "post-filter": "post filter scan",
    "selectivity": "predicate selectivity cliff",
    "inhibition": "lateral inhibition sparse coding",
    "sparse": "sparse coding reconstruction",
}


@dataclass
class PriorArtVerdict:
    classification: str
    mechanism: str
    closest_prior_work: str = ""
    closest_prior_urls: list[str] = field(default_factory=list)
    delta: str = ""
    checked_queries: list[str] = field(default_factory=list)
    rationale: str = ""
    search_results: list[dict[str, Any]] = field(default_factory=list)
    skipped: bool = False

    @property
    def novelty_blocked(self) -> bool:
        return (not self.skipped) and self.classification == "already_exists"

    @property
    def allows_experiment_proposal(self) -> bool:
        if self.skipped:
            return True
        return self.classification in {"incremental_variant", "genuinely_open_gap"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "classification": self.classification,
            "mechanism": self.mechanism,
            "closest_prior_work": self.closest_prior_work,
            "closest_prior_urls": list(self.closest_prior_urls),
            "delta": self.delta,
            "checked_queries": list(self.checked_queries),
            "rationale": self.rationale,
            "search_results": list(self.search_results),
            "skipped": self.skipped,
        }

    @classmethod
    def skipped_verdict(cls, mechanism: str = "") -> PriorArtVerdict:
        return cls(
            classification="genuinely_open_gap",
            mechanism=mechanism,
            rationale="Prior-art gate disabled for this run.",
            skipped=True,
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PriorArtVerdict:
        if not isinstance(data, dict):
            raise JSONParseError("prior-art verdict must be an object")
        classification = str(data.get("classification") or "").strip().lower()
        classification = classification.replace("-", "_").replace(" ", "_")
        aliases = {
            "alreadyexists": "already_exists",
            "exists": "already_exists",
            "incremental": "incremental_variant",
            "variant": "incremental_variant",
            "open_gap": "genuinely_open_gap",
            "open": "genuinely_open_gap",
            "novel": "genuinely_open_gap",
        }
        classification = aliases.get(classification, classification)
        if classification not in PRIOR_ART_CLASSES:
            raise JSONParseError(
                f"classification must be one of {PRIOR_ART_CLASSES}, got {data.get('classification')!r}"
            )
        mechanism = str(data.get("mechanism") or "").strip()
        urls = _only_http_urls(
            data.get("closest_prior_urls")
            or data.get("prior_art_urls")
            or data.get("sources")
            or data.get("citations")
            or []
        )
        queries = [
            str(item).strip()
            for item in (data.get("checked_queries") or data.get("queries") or [])
            if str(item).strip()
        ]
        return cls(
            classification=classification,
            mechanism=mechanism,
            closest_prior_work=str(
                data.get("closest_prior_work") or data.get("prior_work") or ""
            ).strip(),
            closest_prior_urls=urls,
            delta=str(data.get("delta") or data.get("remaining_difference") or "").strip(),
            checked_queries=queries,
            rationale=str(data.get("rationale") or data.get("reasoning") or "").strip(),
            search_results=list(data.get("search_results") or []),
            skipped=bool(data.get("skipped")),
        )


def should_run_prior_art(
    falsify: FalsifyOutput,
    *,
    enabled: bool,
    has_experiment_proposal: bool = True,
) -> bool:
    """Run the gate for surviving/narrowed mechanisms, repairs, or experiment proposals."""
    if not enabled:
        return False
    if falsify.verdict in {"survives", "narrowed"}:
        return True
    if (falsify.repaired_mechanism or "").strip():
        return True
    return bool(has_experiment_proposal)


def proposed_mechanism(target: TargetOutput, falsify: FalsifyOutput) -> str:
    if (falsify.repaired_mechanism or "").strip():
        return falsify.repaired_mechanism.strip()
    if (falsify.narrowed_statement or "").strip():
        return falsify.narrowed_statement.strip()
    if (target.statement or "").strip():
        return target.statement.strip()
    return target.falsifiable_prediction or "proposed mechanism"


def generate_prior_art_queries(mechanism: str, *, limit: int = 2) -> list[str]:
    """Build 1-2 concise synonym-rich keyword queries for the proposed mechanism."""
    cap = max(1, min(2, int(limit) if limit else 2))
    tokens = _TOKEN_RE.findall(mechanism or "")
    core = extract_keyword_query(mechanism, max_words=6)
    synonym_bits: list[str] = []
    seen_syn: set[str] = set()
    lowered_tokens = [tok.lower() for tok in tokens]
    joined = " ".join(lowered_tokens)
    if "early" in lowered_tokens and "termination" in lowered_tokens:
        synonym_bits.append("adaptive early termination")
        seen_syn.add("adaptive early termination")
    if "filtered" in lowered_tokens and "hnsw" in lowered_tokens:
        synonym_bits.append("filtered HNSW")
        seen_syn.add("filtered HNSW")
    for tok in lowered_tokens:
        mapped = _SYNONYMS.get(tok)
        if mapped and mapped not in seen_syn:
            synonym_bits.append(mapped)
            seen_syn.add(mapped)
    if "wald" in joined and "sprt" in joined and "sequential probability ratio test" not in seen_syn:
        synonym_bits.insert(0, "sequential probability ratio test")

    queries: list[str] = []
    if synonym_bits:
        synonym_query = _join_prior_art_query(synonym_bits[0], core)
        if synonym_query:
            queries.append(synonym_query)
    if core:
        core_query = _clip_query(core)
        if core_query and core_query not in queries:
            queries.append(core_query)
    if len(queries) < cap:
        fallback = _clip_query(extract_keyword_query(mechanism, max_words=8) or "prior art literature review")
        if fallback and fallback not in queries:
            queries.append(fallback)
    # Guarantee 3-8 words so existing keyword-query assertions stay valid.
    cleaned = [_ensure_query_width(item) for item in queries if item]
    unique: list[str] = []
    for item in cleaned:
        if item not in unique:
            unique.append(item)
        if len(unique) >= cap:
            break
    if not unique:
        unique = ["prior art literature review mechanism"]
    return unique[:cap]


def ground_prior_art_verdict(
    verdict: PriorArtVerdict,
    allowed: set[str],
) -> tuple[PriorArtVerdict, list[str]]:
    """Strip hallucinated prior-art URLs that never appeared in retrieved hits."""
    dropped: list[str] = []
    kept, drop_urls = filter_url_list(list(verdict.closest_prior_urls), allowed)
    dropped.extend(drop_urls)
    work, drop_work = strip_ungrounded_urls(verdict.closest_prior_work, allowed)
    dropped.extend(drop_work)
    delta, drop_delta = strip_ungrounded_urls(verdict.delta, allowed)
    dropped.extend(drop_delta)
    rationale, drop_rationale = strip_ungrounded_urls(verdict.rationale, allowed)
    dropped.extend(drop_rationale)
    mechanism, drop_mech = strip_ungrounded_urls(verdict.mechanism, allowed)
    dropped.extend(drop_mech)
    verdict.closest_prior_urls = kept
    verdict.closest_prior_work = work
    verdict.delta = delta
    verdict.rationale = rationale
    verdict.mechanism = mechanism or verdict.mechanism
    if (
        verdict.classification in {"already_exists", "incremental_variant"}
        and not kept
        and verdict.closest_prior_work
    ):
        # Named work without a grounded URL cannot support a literature citation.
        # Keep the classification so novelty stays blocked / delta stays explicit,
        # but citations remain empty after grounding.
        pass
    return verdict, dropped


def collect_same_cycle_evidence(
    *,
    search_results: list[dict[str, Any]] | None = None,
    fetched_pages: list[dict[str, Any]] | None = None,
    extra_results: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Flatten papers and pages already retrieved earlier in the current cycle."""
    evidence: list[dict[str, Any]] = []
    index: dict[str, int] = {}

    def _canonical(url: str) -> str:
        try:
            return canonicalize_url(url)
        except Exception:
            return url

    def _richness(row: dict[str, Any]) -> int:
        return (2 * len(str(row.get("text") or ""))) + len(str(row.get("snippet") or ""))

    def _add(item: dict[str, Any], *, query: str = "") -> None:
        url = str(item.get("url") or "").strip()
        if not url:
            return
        key = _canonical(url)
        row = {
            "query": query,
            "title": str(item.get("title") or ""),
            "url": url,
            "snippet": str(item.get("snippet") or item.get("text") or "")[:2000],
            "text": str(item.get("text") or ""),
            "source": str(item.get("source") or "same_cycle"),
        }
        if key in index:
            existing = evidence[index[key]]
            if _richness(row) > _richness(existing):
                upgraded = dict(existing)
                upgraded.update({k: v for k, v in row.items() if v})
                if not upgraded.get("query"):
                    upgraded["query"] = existing.get("query") or query
                if len(str(row.get("text") or "")) > len(str(existing.get("text") or "")):
                    upgraded["text"] = str(row.get("text") or "")
                    upgraded["snippet"] = str(
                        row.get("snippet") or row.get("text") or existing.get("snippet") or ""
                    )[:2000]
                    upgraded["source"] = str(row.get("source") or existing.get("source") or "fetched")
                evidence[index[key]] = upgraded
            return
        index[key] = len(evidence)
        evidence.append(row)

    for block in search_results or []:
        if not isinstance(block, dict):
            continue
        query = str(block.get("query") or "")
        rows = block.get("results") if "results" in block else [block]
        for item in rows or []:
            if isinstance(item, dict):
                _add(item, query=query)
    for page in fetched_pages or []:
        if isinstance(page, dict):
            _add(page)
    for item in extra_results or []:
        if isinstance(item, dict):
            if "results" in item:
                query = str(item.get("query") or "")
                for row in item.get("results") or []:
                    if isinstance(row, dict):
                        _add(row, query=query)
            else:
                _add(item)
    return evidence


def covering_same_cycle_evidence(
    mechanism: str,
    evidence: list[dict[str, Any]],
    *,
    min_overlap: int = 3,
    min_ratio: float = 0.6,
) -> list[dict[str, Any]]:
    """Return same-cycle papers whose title/snippet/text already cover *mechanism*."""
    mech_tokens = _coverage_tokens(mechanism)
    if len(mech_tokens) < min_overlap:
        return []
    covering: list[dict[str, Any]] = []
    needed = max(min_overlap, int(round(min_ratio * len(mech_tokens))))
    for item in evidence:
        # Match the paper itself. Do not use the search query: every hit from a
        # related query would otherwise look like prior art for the mechanism.
        blob = " ".join(str(item.get(field) or "") for field in ("title", "snippet", "text"))
        overlap = mech_tokens & _coverage_tokens(blob)
        title_overlap = mech_tokens & _coverage_tokens(str(item.get("title") or ""))
        if len(overlap) >= needed and len(title_overlap) >= min(2, needed):
            covering.append(item)
    return covering


def apply_same_cycle_coverage(
    verdict: PriorArtVerdict,
    *,
    mechanism: str,
    same_cycle_evidence: list[dict[str, Any]],
) -> PriorArtVerdict:
    """Never mark a mechanism novel when same-cycle evidence already covers it."""
    covering = covering_same_cycle_evidence(mechanism, same_cycle_evidence)
    if not covering:
        return verdict
    if verdict.classification != "genuinely_open_gap":
        if not verdict.closest_prior_urls:
            top = covering[0]
            if top.get("url"):
                verdict.closest_prior_urls = [str(top["url"])]
            if not verdict.closest_prior_work:
                verdict.closest_prior_work = str(top.get("title") or "same-cycle evidence")
        return verdict
    top = covering[0]
    verdict.classification = "already_exists"
    verdict.closest_prior_work = str(top.get("title") or "same-cycle evidence")
    urls = [str(item.get("url")) for item in covering if item.get("url")]
    verdict.closest_prior_urls = urls[:4]
    verdict.delta = ""
    extra = (
        "Same-cycle evidence already retrieved earlier in this cycle covers the "
        f"proposed mechanism: {verdict.closest_prior_work}."
    )
    verdict.rationale = f"{verdict.rationale} {extra}".strip() if verdict.rationale else extra
    return verdict


def same_cycle_evidence_as_hits(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Wrap same-cycle papers in the prior-art search-results shape for grounding."""
    if not evidence:
        return []
    return [
        {
            "query": "same-cycle evidence",
            "results": [
                {
                    "title": item.get("title") or "",
                    "url": item.get("url") or "",
                    "snippet": item.get("snippet") or item.get("text") or "",
                    "source": item.get("source") or "same_cycle",
                }
                for item in evidence
                if item.get("url")
            ],
            "same_cycle": True,
        }
    ]


def fallback_prior_art_verdict(
    *,
    mechanism: str,
    queries: list[str],
    search_results: list[dict[str, Any]],
) -> PriorArtVerdict:
    """Conservative fallback when the classifier JSON cannot be parsed."""
    hits = _flatten_hits(search_results)
    if hits:
        top = hits[0]
        return PriorArtVerdict(
            classification="incremental_variant",
            mechanism=mechanism,
            closest_prior_work=str(top.get("title") or "retrieved prior work"),
            closest_prior_urls=[str(top.get("url"))] if top.get("url") else [],
            delta="Classifier fallback: remaining difference was not stated by the LLM.",
            checked_queries=list(queries),
            rationale="Prior-art classifier output was invalid; closest retrieved hit recorded.",
            search_results=list(search_results),
        )
    return PriorArtVerdict(
        classification="genuinely_open_gap",
        mechanism=mechanism,
        checked_queries=list(queries),
        rationale=(
            "Prior-art classifier output was invalid and no retrieved hits were available. "
            f"Checked queries: {', '.join(queries) or 'none'}."
        ),
        search_results=list(search_results),
    )


def _flatten_hits(search_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for block in search_results:
        if not isinstance(block, dict):
            continue
        rows = block.get("results") if "results" in block else [block]
        for item in rows or []:
            if isinstance(item, dict) and item.get("url"):
                hits.append(item)
    return hits


def _significant_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall(text or ""):
        token = raw.lower().replace("_", "-")
        if len(token) < 3 or token in _STOPWORDS:
            continue
        tokens.add(token)
        mapped = _SYNONYMS.get(token)
        if mapped:
            tokens.update(
                part
                for part in mapped.replace("-", " ").split()
                if len(part) >= 3 and part not in _STOPWORDS
            )
    return tokens


def _coverage_tokens(text: str) -> set[str]:
    """Tokenize for same-cycle coverage without synonym expansion."""
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall(text or ""):
        token = raw.lower().replace("_", "-")
        if len(token) < 3 or token in _STOPWORDS:
            continue
        tokens.add(token)
    return tokens


def _join_prior_art_query(primary: str, core: str) -> str:
    """Join a synonym phrase with leftover core keywords without duplicating tokens."""
    head = [part for part in (primary or "").split() if part]
    seen = {part.lower() for part in head}
    extra = [part for part in (core or "").split() if part and part.lower() not in seen]
    return _clip_query(" ".join(head + extra))


def _clip_query(text: str, *, max_words: int = 8) -> str:
    words = [part for part in (text or "").split() if part]
    return " ".join(words[:max_words]).strip()


def _ensure_query_width(query: str) -> str:
    words = [part for part in query.split() if part]
    if len(words) < 3:
        words.extend(["prior", "art", "literature"][: 3 - len(words)])
    return " ".join(words[:8])


def _only_http_urls(values: Any) -> list[str]:
    urls: list[str] = []
    if isinstance(values, str):
        values = extract_http_urls(values) or [values]
    if not isinstance(values, list):
        return urls
    for item in values:
        text = str(item).strip()
        if is_http_url(text) and text not in urls:
            urls.append(text)
            continue
        for found in extract_http_urls(text):
            if found not in urls:
                urls.append(found)
    return urls
