"""Mandatory prior-art / literature-review gate between Falsify and Compress."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from research_loop.loop.grounding import filter_url_list, strip_ungrounded_urls
from research_loop.loop.jsonutil import JSONParseError
from research_loop.loop.queries import extract_keyword_query
from research_loop.loop.schemas import FalsifyOutput, TargetOutput
from research_loop.search.urls import extract_http_urls, is_http_url

PRIOR_ART_CLASSES = ("already_exists", "incremental_variant", "genuinely_open_gap")

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*")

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
    parts: list[str] = []
    if falsify.repaired_mechanism:
        parts.append(falsify.repaired_mechanism.strip())
    if falsify.narrowed_statement:
        parts.append(falsify.narrowed_statement.strip())
    if target.statement:
        parts.append(target.statement.strip())
    text = " ".join(part for part in parts if part)
    return text or target.falsifiable_prediction or "proposed mechanism"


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
        synonym_query = _clip_query(" ".join(synonym_bits[:3]))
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
