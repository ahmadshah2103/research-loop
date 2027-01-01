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
        else:
            payload = self.default[stage]
        if isinstance(payload, str):
            text = payload
        else:
            text = json.dumps(payload)
        return LLMResponse(text=text, model="fake", provider="fake", key_id="fake")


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
    if "cold skeptic" in lowered or "falsifier" in lowered:
        return "falsify"
    if "explore / associate" in lowered:
        return "explore"
    return "target"


def _stage_from_repair_prompt(prompt: str) -> str:
    return _stage_from_system(prompt)
