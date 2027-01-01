"""Deterministic LLM and search fakes for cognitive-loop tests."""

from __future__ import annotations

import json
from typing import Any

from research_loop.router.types import LLMRequest, LLMResponse
from research_loop.search.types import SearchResult


class FakeLLM:
    """Return canned JSON keyed by cognitive stage inferred from the system prompt."""

    def __init__(self, scripts: dict[str, list[Any]] | None = None) -> None:
        self.scripts = {key: list(value) for key, value in (scripts or {}).items()}
        self.calls: list[dict[str, str]] = []
        self.default = {
            "target": {
                "statement": "Sparse coding predicts that reconstruction error rises when lateral inhibition is removed.",
                "falsifiable_prediction": "Ablating inhibition increases reconstruction error on held-out patches.",
                "rationale": "Open tension between efficiency and robustness.",
                "target_kind": "hypothesis",
                "tension_id": None,
                "is_pivot": False,
                "pivot_reason": None,
                "search_queries": [
                    "sparse coding lateral inhibition",
                    "reconstruction error inhibition ablation",
                ],
                "falsification_query": "inhibition ablation null reconstruction error",
            },
            "explore": {
                "queries": ["sparse coding inhibition reconstruction error"],
                "prediction_errors": [
                    {
                        "claim": "Inhibition always improves reconstruction.",
                        "contradiction": "Some ablations report no error increase.",
                        "sources": ["https://example.test/inhibition"],
                    }
                ],
                "analogies": [
                    {
                        "source_domain": "immune repertoire",
                        "target_domain": "sparse coding",
                        "mapping": "Both allocate scarce detectors to surprising inputs.",
                        "where_it_breaks": "Immune memory is clonal; sparse codes are distributed activations.",
                    }
                ],
                "candidate_beliefs": [
                    "Lateral inhibition is necessary for sparse reconstruction under this protocol."
                ],
                "evidence": [
                    {"note": "Ablation study", "url": "https://example.test/inhibition"}
                ],
            },
            "falsify": {
                "verdict": "survives",
                "reasoning": "No decisive counterexample in the grounded pack.",
                "counterevidence": [],
                "confounders": ["dataset size"],
                "sources": ["https://example.test/inhibition"],
                "narrowed_statement": None,
                "what_killed_it": None,
                "quantitative_check": "Ablation raised reconstruction error by 18% on held-out patches.",
                "evidence_quote": "Removing lateral inhibition increased reconstruction error.",
                "repaired_mechanism": None,
            },
            "compress": {
                "beliefs": [
                    {
                        "statement": "Lateral inhibition is necessary for sparse reconstruction under this protocol.",
                        "sources": ["https://example.test/inhibition"],
                        "action": "add",
                    }
                ],
                "tensions": [
                    {
                        "statement": "Inhibition always improves reconstruction.",
                        "sources": ["https://example.test/inhibition"],
                        "status": "open",
                        "contradicting_evidence": "Some ablations report no error increase.",
                    }
                ],
                "analogies": [
                    {
                        "source_domain": "immune repertoire",
                        "target_domain": "sparse coding",
                        "mapping": "Both allocate scarce detectors to surprising inputs.",
                        "where_it_breaks": "Immune memory is clonal; sparse codes are distributed activations.",
                        "sources": ["https://example.test/inhibition"],
                    }
                ],
                "discoveries": [
                    {
                        "statement": "Surviving hypothesis: inhibition helps sparse reconstruction.",
                        "sources": ["https://example.test/inhibition"],
                    }
                ],
                "dead_ends": [],
                "experiment_proposals": [
                    {
                        "setup": "Ablate lateral inhibition on a held-out patch reconstruction task.",
                        "metric": "Mean reconstruction error",
                        "threshold": ">=10% increase versus the intact control",
                        "falsification_condition": "Error stays within 2% of control after ablation",
                        "sources": ["https://example.test/inhibition"],
                    }
                ],
                "belief_shift": True,
                "tension_resolved": False,
            },
            "prior_art": {
                "classification": "genuinely_open_gap",
                "mechanism": "Lateral inhibition is necessary for sparse reconstruction under this protocol.",
                "closest_prior_work": "",
                "closest_prior_urls": [],
                "delta": "",
                "checked_queries": [
                    "lateral inhibition sparse coding",
                    "sparse coding reconstruction",
                ],
                "rationale": (
                    "Checked prior-art queries found no retrieved work that already solves "
                    "this exact sparse-coding inhibition gap."
                ),
            },
            "repair": {},
        }

    def complete(self, request: LLMRequest) -> LLMResponse:
        system = request.system or ""
        prompt = request.prompt or ""
        stage = _stage_from_system(system)
        if stage == "repair":
            stage = _stage_from_repair_prompt(prompt)
        self.calls.append(
            {
                "stage": stage,
                "system": system,
                "prompt": prompt,
                "temperature": request.temperature,
                "repair": "repair malformed json" in system.lower(),
            }
        )
        queue = self.scripts.get(stage)
        if queue:
            payload = queue.pop(0)
        elif stage == "compress":
            payload = _compress_from_prompt(prompt) or self.default[stage]
        elif stage in self.default:
            payload = self.default[stage]
        else:
            payload = self.default["target"]
        if isinstance(payload, str):
            text = payload
        else:
            text = json.dumps(payload)
        return LLMResponse(
            text=text,
            model="fake",
            provider="fake",
            key_id="fake",
            usage={"prompt_tokens": 11, "completion_tokens": 7},
        )


class FakeSearchAdapter:
    name = "fake"

    def __init__(self, results: list[SearchResult] | None = None) -> None:
        self.results = results or [
            SearchResult(
                title="Inhibition ablation",
                url="https://example.test/inhibition",
                snippet="Removing lateral inhibition increased reconstruction error.",
                source="fake",
            )
        ]
        self.queries: list[str] = []

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        self.queries.append(query)
        return list(self.results)[:limit]


def _stage_from_system(system: str) -> str:
    lowered = system.lower()
    if "repair malformed json" in lowered:
        return "repair"
    if "stage 4 compressor" in lowered or "compress living beliefs" in lowered:
        return "compress"
    if "prior-art gate" in lowered or "prior art gate" in lowered:
        return "prior_art"
    if "cold skeptic" in lowered or "falsifier" in lowered:
        return "falsify"
    if "explore / associate" in lowered:
        return "explore"
    return "target"


def _stage_from_repair_prompt(prompt: str) -> str:
    return _stage_from_system(prompt)


def _compress_from_prompt(prompt: str) -> dict[str, Any] | None:
    try:
        data = json.loads(prompt)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    falsify = data.get("falsify") or {}
    explore = data.get("explore") or {}
    target = data.get("target") or {}
    if not isinstance(falsify, dict):
        return None
    sources = [str(url) for url in (falsify.get("sources") or []) if str(url).startswith("http")]
    verdict = str(falsify.get("verdict") or "survives")
    beliefs: list[dict[str, Any]] = []
    discoveries: list[dict[str, Any]] = []
    dead_ends: list[dict[str, Any]] = []
    analogies: list[dict[str, Any]] = []
    tensions: list[dict[str, Any]] = []
    if verdict == "falsified":
        dead_ends.append(
            {
                "statement": f"Falsified: {target.get('statement') or ''}",
                "what_killed_it": falsify.get("what_killed_it") or falsify.get("reasoning") or "killed",
                "sources": sources,
            }
        )
    elif verdict == "narrowed":
        statement = falsify.get("narrowed_statement") or target.get("statement") or "narrowed"
        beliefs.append(
            {
                "statement": f"Narrowed belief: {statement}",
                "sources": sources,
                "action": "sharpen",
                "evidence_quote": str(falsify.get("evidence_quote") or ""),
            }
        )
    else:
        for belief in explore.get("candidate_beliefs") or []:
            beliefs.append(
                {
                    "statement": str(belief),
                    "sources": sources,
                    "action": "add",
                    "evidence_quote": str(falsify.get("evidence_quote") or ""),
                }
            )
        if beliefs:
            discoveries.append(
                {
                    "statement": f"Surviving hypothesis: {target.get('statement') or ''}",
                    "sources": sources,
                    "evidence_quote": str(falsify.get("evidence_quote") or ""),
                }
            )
    for analogy in explore.get("analogies") or []:
        if isinstance(analogy, dict) and analogy.get("where_it_breaks"):
            analogies.append(
                {
                    "source_domain": analogy.get("source_domain") or "unknown",
                    "target_domain": analogy.get("target_domain") or "unknown",
                    "mapping": analogy.get("mapping") or "",
                    "where_it_breaks": analogy.get("where_it_breaks"),
                    "sources": sources,
                }
            )
    for error in explore.get("prediction_errors") or []:
        if isinstance(error, dict) and (error.get("claim") or error.get("contradiction")):
            tensions.append(
                {
                    "statement": str(error.get("claim") or error.get("contradiction")),
                    "sources": list(error.get("sources") or sources),
                    "status": "open",
                    "contradicting_evidence": str(error.get("contradiction") or ""),
                }
            )
    return {
        "beliefs": beliefs,
        "tensions": tensions,
        "analogies": analogies,
        "discoveries": discoveries,
        "dead_ends": dead_ends,
        "experiment_proposals": [
            {
                "setup": f"Intervene on the mechanism in: {target.get('statement') or 'the target claim'}",
                "metric": "Primary outcome on a held-out split",
                "threshold": ">=10% change versus control",
                "falsification_condition": str(
                    target.get("falsifiable_prediction") or "predicted effect is absent"
                ),
                "sources": sources,
            }
        ],
        "belief_shift": bool(beliefs),
        "tension_resolved": verdict == "falsified",
    }
