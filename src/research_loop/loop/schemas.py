"""Structured stage outputs and analogy schema enforcement."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from research_loop.loop.jsonutil import JSONParseError, require_fields
from research_loop.loop.queries import fallback_falsification_query, fallback_search_queries
from research_loop.search.urls import extract_http_urls, is_http_url

VALID_VERDICTS = ("survives", "narrowed", "falsified")


class AnalogySchemaError(JSONParseError):
    """Raised when a structural analogy is missing where_it_breaks."""


@dataclass
class TargetOutput:
    statement: str
    falsifiable_prediction: str
    rationale: str
    target_kind: str = "hypothesis"
    tension_id: str | None = None
    is_pivot: bool = False
    pivot_reason: str | None = None
    search_queries: list[str] = field(default_factory=list)
    falsification_query: str = ""
    frontier_tag: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "statement": self.statement,
            "falsifiable_prediction": self.falsifiable_prediction,
            "rationale": self.rationale,
            "target_kind": self.target_kind,
            "tension_id": self.tension_id,
            "is_pivot": self.is_pivot,
            "pivot_reason": self.pivot_reason,
            "search_queries": list(self.search_queries),
            "falsification_query": self.falsification_query,
            "frontier_tag": self.frontier_tag,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TargetOutput:
        require_fields(data, ("statement", "falsifiable_prediction"))
        statement = str(data["statement"]).strip()
        prediction = str(data["falsifiable_prediction"]).strip()
        queries = [
            str(item).strip()
            for item in (data.get("search_queries") or [])
            if str(item).strip()
        ]
        if len(queries) < 2:
            for item in fallback_search_queries(statement, prediction):
                if item not in queries:
                    queries.append(item)
        falsification = str(data.get("falsification_query") or "").strip()
        if not falsification:
            falsification = fallback_falsification_query(statement, prediction)
        return cls(
            statement=statement,
            falsifiable_prediction=prediction,
            rationale=str(data.get("rationale") or "").strip(),
            target_kind=str(data.get("target_kind") or "hypothesis"),
            tension_id=(str(data["tension_id"]) if data.get("tension_id") else None),
            is_pivot=bool(data.get("is_pivot")),
            pivot_reason=(str(data["pivot_reason"]) if data.get("pivot_reason") else None),
            search_queries=queries[:3],
            falsification_query=falsification,
            frontier_tag=(str(data["frontier_tag"]).strip() if data.get("frontier_tag") else None),
        )


@dataclass
class Analogy:
    source_domain: str
    target_domain: str
    mapping: str
    where_it_breaks: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_domain": self.source_domain,
            "target_domain": self.target_domain,
            "mapping": self.mapping,
            "where_it_breaks": self.where_it_breaks,
        }


@dataclass
class ExploreOutput:
    queries: list[str] = field(default_factory=list)
    prediction_errors: list[dict[str, Any]] = field(default_factory=list)
    analogies: list[Analogy] = field(default_factory=list)
    candidate_beliefs: list[str] = field(default_factory=list)
    candidate_belief_quotes: list[str] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    search_results: list[dict[str, Any]] = field(default_factory=list)
    fetched_pages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "queries": list(self.queries),
            "prediction_errors": list(self.prediction_errors),
            "analogies": [item.to_dict() for item in self.analogies],
            "candidate_beliefs": list(self.candidate_beliefs),
            "candidate_belief_quotes": list(self.candidate_belief_quotes),
            "evidence": list(self.evidence),
            "search_results": list(self.search_results),
            "fetched_pages": list(self.fetched_pages),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExploreOutput:
        analogies = parse_analogies(data.get("analogies") or [])
        errors = _ground_items(data.get("prediction_errors") or [], url_keys=("sources", "urls"))
        evidence = _ground_items(data.get("evidence") or [], url_keys=("url", "sources"))
        candidate_beliefs, candidate_quotes = _parse_candidate_beliefs(
            data.get("candidate_beliefs") or []
        )
        extra_quotes = [
            str(item).strip()
            for item in (data.get("candidate_belief_quotes") or [])
            if str(item).strip() or item == ""
        ]
        if extra_quotes and not any(candidate_quotes):
            candidate_quotes = extra_quotes[: len(candidate_beliefs)]
            while len(candidate_quotes) < len(candidate_beliefs):
                candidate_quotes.append("")
        return cls(
            queries=[str(q).strip() for q in (data.get("queries") or []) if str(q).strip()],
            prediction_errors=errors,
            analogies=analogies,
            candidate_beliefs=candidate_beliefs,
            candidate_belief_quotes=candidate_quotes,
            evidence=evidence,
            search_results=list(data.get("search_results") or []),
            fetched_pages=list(data.get("fetched_pages") or []),
        )


@dataclass
class FalsifyOutput:
    verdict: str
    reasoning: str
    counterevidence: list[str] = field(default_factory=list)
    confounders: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    narrowed_statement: str | None = None
    what_killed_it: str | None = None
    quantitative_check: str | None = None
    evidence_quote: str | None = None
    repaired_mechanism: str | None = None
    search_results: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "reasoning": self.reasoning,
            "counterevidence": list(self.counterevidence),
            "confounders": list(self.confounders),
            "sources": list(self.sources),
            "narrowed_statement": self.narrowed_statement,
            "what_killed_it": self.what_killed_it,
            "quantitative_check": self.quantitative_check,
            "evidence_quote": self.evidence_quote,
            "repaired_mechanism": self.repaired_mechanism,
            "search_results": list(self.search_results),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FalsifyOutput:
        require_fields(data, ("verdict", "reasoning"))
        verdict = str(data["verdict"]).strip().lower()
        if verdict not in VALID_VERDICTS:
            raise JSONParseError(
                f"verdict must be one of {VALID_VERDICTS}, got {data['verdict']!r}"
            )
        sources = _only_http_urls(data.get("sources") or [])
        what_killed = data.get("what_killed_it")
        if verdict == "falsified" and not str(what_killed or "").strip():
            raise JSONParseError("falsified verdict requires what_killed_it")
        return cls(
            verdict=verdict,
            reasoning=str(data["reasoning"]).strip(),
            counterevidence=[str(x).strip() for x in (data.get("counterevidence") or []) if str(x).strip()],
            confounders=[str(x).strip() for x in (data.get("confounders") or []) if str(x).strip()],
            sources=sources,
            narrowed_statement=(
                str(data["narrowed_statement"]).strip() if data.get("narrowed_statement") else None
            ),
            what_killed_it=str(what_killed).strip() if what_killed else None,
            quantitative_check=(
                str(data["quantitative_check"]).strip() if data.get("quantitative_check") else None
            ),
            evidence_quote=(
                str(data["evidence_quote"]).strip() if data.get("evidence_quote") else None
            ),
            repaired_mechanism=(
                str(data["repaired_mechanism"]).strip() if data.get("repaired_mechanism") else None
            ),
            search_results=list(data.get("search_results") or []),
        )


@dataclass
class ExperimentProposal:
    setup: str
    metric: str
    threshold: str
    falsification_condition: str
    sources: list[str] = field(default_factory=list)
    evidence_quote: str = ""
    prior_art_classification: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "setup": self.setup,
            "metric": self.metric,
            "threshold": self.threshold,
            "falsification_condition": self.falsification_condition,
            "sources": list(self.sources),
        }
        if self.evidence_quote:
            payload["evidence_quote"] = self.evidence_quote
        if self.prior_art_classification:
            payload["prior_art_classification"] = self.prior_art_classification
        return payload

    def render(self) -> str:
        cites = f" Sources: {', '.join(self.sources)}." if self.sources else ""
        return (
            f"Setup: {self.setup} Metric: {self.metric} "
            f"Threshold: {self.threshold} Falsify if: {self.falsification_condition}.{cites}"
        )


@dataclass
class CompressBelief:
    statement: str
    sources: list[str] = field(default_factory=list)
    action: str = "add"
    evidence_quote: str = ""


@dataclass
class CompressTension:
    statement: str
    sources: list[str] = field(default_factory=list)
    status: str = "open"
    contradicting_evidence: str = ""
    tension_id: str | None = None


@dataclass
class CompressDiscovery:
    statement: str
    sources: list[str] = field(default_factory=list)
    evidence_quote: str = ""


@dataclass
class CompressDeadEnd:
    statement: str
    what_killed_it: str
    sources: list[str] = field(default_factory=list)


@dataclass
class CompressAnalogy:
    source_domain: str
    target_domain: str
    mapping: str
    where_it_breaks: str
    sources: list[str] = field(default_factory=list)


@dataclass
class CompressOutput:
    beliefs: list[CompressBelief] = field(default_factory=list)
    tensions: list[CompressTension] = field(default_factory=list)
    analogies: list[CompressAnalogy] = field(default_factory=list)
    discoveries: list[CompressDiscovery] = field(default_factory=list)
    dead_ends: list[CompressDeadEnd] = field(default_factory=list)
    experiment_proposals: list[ExperimentProposal] = field(default_factory=list)
    belief_shift: bool = False
    tension_resolved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "beliefs": [
                {
                    "statement": item.statement,
                    "sources": list(item.sources),
                    "action": item.action,
                    "evidence_quote": item.evidence_quote,
                }
                for item in self.beliefs
            ],
            "tensions": [
                {
                    "statement": item.statement,
                    "sources": list(item.sources),
                    "status": item.status,
                    "contradicting_evidence": item.contradicting_evidence,
                    "tension_id": item.tension_id,
                }
                for item in self.tensions
            ],
            "analogies": [
                {
                    "source_domain": item.source_domain,
                    "target_domain": item.target_domain,
                    "mapping": item.mapping,
                    "where_it_breaks": item.where_it_breaks,
                    "sources": list(item.sources),
                }
                for item in self.analogies
            ],
            "discoveries": [
                {
                    "statement": item.statement,
                    "sources": list(item.sources),
                    "evidence_quote": item.evidence_quote,
                }
                for item in self.discoveries
            ],
            "dead_ends": [
                {
                    "statement": item.statement,
                    "what_killed_it": item.what_killed_it,
                    "sources": list(item.sources),
                }
                for item in self.dead_ends
            ],
            "experiment_proposals": [item.to_dict() for item in self.experiment_proposals],
            "belief_shift": self.belief_shift,
            "tension_resolved": self.tension_resolved,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CompressOutput:
        if not isinstance(data, dict):
            raise JSONParseError("compress output must be an object")
        required_any = (
            "beliefs",
            "tensions",
            "analogies",
            "discoveries",
            "dead_ends",
            "experiment_proposals",
        )
        if not any(key in data for key in required_any):
            raise JSONParseError("compress output missing living-state keys")
        beliefs = [_parse_belief(item, index) for index, item in enumerate(data.get("beliefs") or [])]
        tensions = [
            _parse_tension(item, index) for index, item in enumerate(data.get("tensions") or [])
        ]
        analogies = [
            _parse_compress_analogy(item, index)
            for index, item in enumerate(data.get("analogies") or [])
        ]
        discoveries = [
            _parse_discovery(item, index) for index, item in enumerate(data.get("discoveries") or [])
        ]
        dead_ends = [
            _parse_dead_end(item, index) for index, item in enumerate(data.get("dead_ends") or [])
        ]
        proposals = [
            _parse_proposal(item, index)
            for index, item in enumerate(data.get("experiment_proposals") or [])
        ]
        return cls(
            beliefs=beliefs,
            tensions=tensions,
            analogies=analogies,
            discoveries=discoveries,
            dead_ends=dead_ends,
            experiment_proposals=proposals,
            belief_shift=bool(data.get("belief_shift")),
            tension_resolved=bool(data.get("tension_resolved")),
        )


def _parse_belief(item: Any, index: int) -> CompressBelief:
    if isinstance(item, str):
        statement = item.strip()
        if not statement:
            raise JSONParseError(f"beliefs[{index}] is empty")
        return CompressBelief(statement=statement)
    if not isinstance(item, dict):
        raise JSONParseError(f"beliefs[{index}] must be an object")
    statement = str(item.get("statement") or item.get("belief") or "").strip()
    if not statement:
        raise JSONParseError(f"beliefs[{index}] missing statement")
    action = str(item.get("action") or "add").strip().lower() or "add"
    return CompressBelief(
        statement=statement,
        sources=_only_http_urls(item.get("sources") or []),
        action=action,
        evidence_quote=str(item.get("evidence_quote") or "").strip(),
    )


def _parse_tension(item: Any, index: int) -> CompressTension:
    if isinstance(item, str):
        statement = item.strip()
        if not statement:
            raise JSONParseError(f"tensions[{index}] is empty")
        return CompressTension(statement=statement)
    if not isinstance(item, dict):
        raise JSONParseError(f"tensions[{index}] must be an object")
    statement = str(item.get("statement") or item.get("claim") or "").strip()
    if not statement:
        raise JSONParseError(f"tensions[{index}] missing statement")
    status = str(item.get("status") or "open").strip().lower() or "open"
    tension_id = item.get("tension_id")
    return CompressTension(
        statement=statement,
        sources=_only_http_urls(item.get("sources") or []),
        status=status,
        contradicting_evidence=str(item.get("contradicting_evidence") or "").strip(),
        tension_id=str(tension_id).strip() if tension_id else None,
    )


def _parse_compress_analogy(item: Any, index: int) -> CompressAnalogy:
    if not isinstance(item, dict):
        raise AnalogySchemaError(f"analogies[{index}] must be an object")
    breaks = str(item.get("where_it_breaks") or "").strip()
    if not breaks:
        raise AnalogySchemaError(f"analogies[{index}] is missing mandatory where_it_breaks")
    return CompressAnalogy(
        source_domain=str(item.get("source_domain") or "").strip() or "unknown",
        target_domain=str(item.get("target_domain") or "").strip() or "unknown",
        mapping=str(item.get("mapping") or "").strip(),
        where_it_breaks=breaks,
        sources=_only_http_urls(item.get("sources") or []),
    )


def _parse_discovery(item: Any, index: int) -> CompressDiscovery:
    if isinstance(item, str):
        statement = item.strip()
        if not statement:
            raise JSONParseError(f"discoveries[{index}] is empty")
        return CompressDiscovery(statement=statement)
    if not isinstance(item, dict):
        raise JSONParseError(f"discoveries[{index}] must be an object")
    statement = str(item.get("statement") or "").strip()
    if not statement:
        raise JSONParseError(f"discoveries[{index}] missing statement")
    return CompressDiscovery(
        statement=statement,
        sources=_only_http_urls(item.get("sources") or []),
        evidence_quote=str(item.get("evidence_quote") or "").strip(),
    )


def _parse_dead_end(item: Any, index: int) -> CompressDeadEnd:
    if not isinstance(item, dict):
        raise JSONParseError(f"dead_ends[{index}] must be an object")
    statement = str(item.get("statement") or "").strip()
    killed = str(item.get("what_killed_it") or "").strip()
    if not statement or not killed:
        raise JSONParseError(f"dead_ends[{index}] requires statement and what_killed_it")
    return CompressDeadEnd(
        statement=statement,
        what_killed_it=killed,
        sources=_only_http_urls(item.get("sources") or []),
    )


def _parse_proposal(item: Any, index: int) -> ExperimentProposal:
    if not isinstance(item, dict):
        raise JSONParseError(f"experiment_proposals[{index}] must be an object")
    setup = str(item.get("setup") or "").strip()
    metric = str(item.get("metric") or "").strip()
    threshold = str(item.get("threshold") or "").strip()
    falsify = str(item.get("falsification_condition") or item.get("falsify_if") or "").strip()
    if not setup or not metric or not threshold or not falsify:
        raise JSONParseError(
            f"experiment_proposals[{index}] requires setup, metric, threshold, "
            "and falsification_condition"
        )
    return ExperimentProposal(
        setup=setup,
        metric=metric,
        threshold=threshold,
        falsification_condition=falsify,
        sources=_only_http_urls(item.get("sources") or []),
        evidence_quote=str(item.get("evidence_quote") or "").strip(),
        prior_art_classification=str(item.get("prior_art_classification") or "").strip(),
    )


def _parse_candidate_beliefs(raw: Any) -> tuple[list[str], list[str]]:
    statements: list[str] = []
    quotes: list[str] = []
    if not isinstance(raw, list):
        return statements, quotes
    for item in raw:
        if isinstance(item, dict):
            statement = str(item.get("statement") or item.get("belief") or "").strip()
            quote = str(item.get("evidence_quote") or "").strip()
        else:
            statement = str(item).strip()
            quote = ""
        if not statement:
            continue
        statements.append(statement)
        quotes.append(quote)
    return statements, quotes


def parse_analogies(raw: Any) -> list[Analogy]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AnalogySchemaError("analogies must be a list")
    parsed: list[Analogy] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise AnalogySchemaError(f"analogies[{index}] must be an object")
        breaks = str(item.get("where_it_breaks") or "").strip()
        if not breaks:
            raise AnalogySchemaError(
                f"analogies[{index}] is missing mandatory where_it_breaks"
            )
        parsed.append(
            Analogy(
                source_domain=str(item.get("source_domain") or "").strip() or "unknown",
                target_domain=str(item.get("target_domain") or "").strip() or "unknown",
                mapping=str(item.get("mapping") or item.get("claim") or "").strip(),
                where_it_breaks=breaks,
            )
        )
    return parsed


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
        else:
            for found in extract_http_urls(text):
                if found not in urls:
                    urls.append(found)
    return urls


def _ground_items(raw: Any, *, url_keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    grounded: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            grounded.append({"claim": item, "sources": extract_http_urls(item)})
            continue
        if not isinstance(item, dict):
            continue
        row = dict(item)
        urls: list[str] = []
        for key in url_keys:
            urls.extend(_only_http_urls(row.get(key)))
        row["sources"] = urls
        grounded.append(row)
    return grounded
