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
    evidence: list[dict[str, Any]] = field(default_factory=list)
    search_results: list[dict[str, Any]] = field(default_factory=list)
    fetched_pages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "queries": list(self.queries),
            "prediction_errors": list(self.prediction_errors),
            "analogies": [item.to_dict() for item in self.analogies],
            "candidate_beliefs": list(self.candidate_beliefs),
            "evidence": list(self.evidence),
            "search_results": list(self.search_results),
            "fetched_pages": list(self.fetched_pages),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExploreOutput:
        analogies = parse_analogies(data.get("analogies") or [])
        errors = _ground_items(data.get("prediction_errors") or [], url_keys=("sources", "urls"))
        evidence = _ground_items(data.get("evidence") or [], url_keys=("url", "sources"))
        return cls(
            queries=[str(q).strip() for q in (data.get("queries") or []) if str(q).strip()],
            prediction_errors=errors,
            analogies=analogies,
            candidate_beliefs=[
                str(item).strip()
                for item in (data.get("candidate_beliefs") or [])
                if str(item).strip()
            ],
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
            search_results=list(data.get("search_results") or []),
        )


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
