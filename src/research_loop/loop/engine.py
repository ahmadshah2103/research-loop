"""Four-stage cognitive loop with mid-cycle crash/resume checkpointing."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from research_loop.config.models import LoopConfig
from research_loop.loop.compress import (
    CompressResult,
    compress_cycle,
    deterministic_compress_plan,
    living_snapshot,
    merge_llm_plan_with_stage_defaults,
    open_tensions,
)
from research_loop.loop.grounding import (
    allowed_urls_for_cycle,
    collect_source_texts,
    filter_url_list,
    ground_mapping_urls,
    record_dropped,
    strip_ungrounded_urls,
)
from research_loop.loop.jsonutil import JSONParseError, extract_json_object
from research_loop.loop.prompts import (
    COMPRESS_SYSTEM,
    EXPLORE_SYSTEM,
    FALSIFY_SYSTEM,
    REPAIR_SYSTEM,
    TARGET_SYSTEM,
)
from research_loop.loop.schemas import (
    AnalogySchemaError,
    CompressOutput,
    ExploreOutput,
    FalsifyOutput,
    TargetOutput,
)
from research_loop.router.errors import RouterStoppedError
from research_loop.router.types import LLMRequest, LLMResponse
from research_loop.search.errors import QueryBudgetExceeded
from research_loop.search.fetch import fetched_to_dict
from research_loop.search.router import SearchRouter
from research_loop.search.urls import canonicalize_url
from research_loop.state.checkpoint import Checkpoint
from research_loop.state.store import StateStore

logger = logging.getLogger(__name__)

AfterStageFn = Callable[[str, Checkpoint], None]


class SupportsComplete(Protocol):
    def complete(self, request: LLMRequest) -> LLMResponse: ...


class CognitiveLoop:
    """Run Target → Explore → Falsify → Compress against living research state."""

    def __init__(
        self,
        store: StateStore,
        llm: SupportsComplete,
        search: SearchRouter,
        *,
        loop_config: LoopConfig | None = None,
        fetch_top_pages: int = 2,
        persist_router: Callable[[], None] | None = None,
        stop_event: threading.Event | None = None,
        after_stage: AfterStageFn | None = None,
    ) -> None:
        self.store = store
        self.llm = llm
        self.search = search
        self.loop_config = loop_config or LoopConfig()
        self.fetch_top_pages = fetch_top_pages
        self.persist_router = persist_router
        self.stop_event = stop_event
        self.after_stage = after_stage
        self.llm_calls = 0
        self._cycle_dropped: list[str] = []

    def run_cycles(self, n: int) -> list[CompressResult]:
        results: list[CompressResult] = []
        for _ in range(max(0, n)):
            self._raise_if_stopped()
            results.append(self.run_cycle())
        return results

    def run_daemon(self) -> None:
        while True:
            self._raise_if_stopped()
            self.run_cycle()

    def run_cycle(self) -> CompressResult:
        checkpoint = self.store.load_checkpoint()
        scratch = dict(checkpoint.metadata.get("scratch") or {})
        if checkpoint.current_stage == "idle":
            checkpoint.current_stage = "target"
            checkpoint.metadata["scratch"] = {}
            checkpoint.metadata["cycle_started"] = checkpoint.cycle_number + 1
            self.store.save_checkpoint(checkpoint)
            scratch = {}
            self.search.begin_cycle(queries_used=0)
            self._cycle_dropped = []
        else:
            used = int(scratch.get("queries_used") or 0)
            self.search.begin_cycle(queries_used=used)
            if self.search.history == [] and scratch.get("search_history"):
                self.search.history = list(scratch.get("search_history") or [])

        if checkpoint.current_stage == "target":
            target = self._stage_target(checkpoint)
            scratch["target"] = target.to_dict()
            self._checkpoint_stage("explore", scratch)
            checkpoint = self.store.load_checkpoint()
        else:
            target = TargetOutput.from_dict(scratch["target"])

        if checkpoint.current_stage == "explore":
            explore = self._stage_explore(target)
            scratch["explore"] = explore.to_dict()
            scratch["queries_used"] = self.search.queries_used
            scratch["search_history"] = list(self.search.history)
            self._checkpoint_stage("falsify", scratch)
            checkpoint = self.store.load_checkpoint()
        else:
            explore = ExploreOutput.from_dict(scratch["explore"])

        if checkpoint.current_stage == "falsify":
            falsify = self._stage_falsify(target, explore)
            scratch["falsify"] = falsify.to_dict()
            scratch["queries_used"] = self.search.queries_used
            scratch["search_history"] = list(self.search.history)
            self._checkpoint_stage("compress", scratch)
            checkpoint = self.store.load_checkpoint()
        else:
            falsify = FalsifyOutput.from_dict(scratch["falsify"])

        result = self._stage_compress(checkpoint, target, explore, falsify)
        return result

    def _stage_target(self, checkpoint: Checkpoint) -> TargetOutput:
        brief = _read_brief(self.store.workspace)
        snapshot = living_snapshot(self.store)
        tensions = open_tensions(self.store)
        force_pivot = checkpoint.dry_cycles >= self.loop_config.dry_cycle_threshold
        user = {
            "brief": brief,
            "living_state": snapshot,
            "open_tension_ids": [entry.id for entry in tensions],
            "dry_cycles": checkpoint.dry_cycles,
            "force_pivot": force_pivot,
            "instruction": (
                "Forced zoom-out / lateral pivot: pick a seam between explored ideas or domains."
                if force_pivot
                else "Pick ONE falsifiable hypothesis or unresolved tension."
            ),
        }
        data = self._complete_json(
            TARGET_SYSTEM,
            user,
            required=("statement", "falsifiable_prediction"),
            stage="target",
        )
        target = TargetOutput.from_dict(data)
        if force_pivot:
            target.is_pivot = True
            target.target_kind = "pivot"
            if not target.pivot_reason:
                target.pivot_reason = (
                    f"dry_cycles={checkpoint.dry_cycles} reached threshold "
                    f"{self.loop_config.dry_cycle_threshold}"
                )
        open_ids = {entry.id for entry in tensions}
        if target.tension_id and target.tension_id not in open_ids:
            target.tension_id = None
        if target.tension_id:
            checkpoint.active_tension_id = target.tension_id
            self.store.save_checkpoint(checkpoint)
        elif not force_pivot:
            checkpoint.active_tension_id = None
            self.store.save_checkpoint(checkpoint)
        return target

    def _stage_explore(self, target: TargetOutput) -> ExploreOutput:
        budget = min(self.loop_config.explore_queries, self.search.remaining)
        queries = list(target.search_queries)[:budget]
        evidence_pack = self._run_searches(queries)
        fetched = self._fetch_top(evidence_pack)
        user = {
            "target": target.to_dict(),
            "living_state": living_snapshot(self.store),
            "search_results": evidence_pack,
            "fetched_pages": fetched,
            "query_budget_remaining": self.search.remaining,
        }
        data = self._complete_json(
            EXPLORE_SYSTEM,
            user,
            required=(),
            analogy_required=True,
            stage="explore",
        )
        data["search_results"] = evidence_pack
        data["fetched_pages"] = fetched
        if not data.get("queries"):
            data["queries"] = queries
        explore = ExploreOutput.from_dict(data)
        return self._ground_explore(explore)

    def _stage_falsify(self, target: TargetOutput, explore: ExploreOutput) -> FalsifyOutput:
        adversarial_hits: list[dict[str, Any]] = []
        if self.search.remaining > 0 and self.loop_config.falsify_queries > 0:
            query = target.falsification_query
            try:
                hits = self.search.search(query)
                adversarial_hits = [item.to_dict() for item in hits]
            except QueryBudgetExceeded:
                adversarial_hits = []
        user = {
            "target": target.to_dict(),
            "explore": explore.to_dict(),
            "adversarial_search": adversarial_hits,
            "instruction": (
                "Demand specific numbers, quantitative failure regimes, or cited counterexamples. "
                "Qualitative restatements of the brief are not survival. "
                "A survives verdict requires at least one grounded source URL."
            ),
        }
        data = self._complete_json(
            FALSIFY_SYSTEM,
            user,
            required=("verdict", "reasoning"),
            stage="falsify",
        )
        data["search_results"] = adversarial_hits
        falsify = FalsifyOutput.from_dict(data)
        return self._ground_falsify(falsify, explore)

    def _stage_compress(
        self,
        checkpoint: Checkpoint,
        target: TargetOutput,
        explore: ExploreOutput,
        falsify: FalsifyOutput,
    ) -> CompressResult:
        allowed = self._allowed_urls(explore, falsify)
        source_texts = collect_source_texts(
            search_results=list(explore.search_results),
            fetched_pages=list(explore.fetched_pages),
            extra_results=list(falsify.search_results),
        )
        compressed = self._stage_compress_llm(target, explore, falsify, allowed)
        result = compress_cycle(
            self.store,
            target=target,
            explore=explore,
            falsify=falsify,
            dry_cycles=checkpoint.dry_cycles,
            allowed_urls=allowed,
            compressed=compressed,
            source_texts=source_texts,
        )
        checkpoint = self.store.load_checkpoint()
        checkpoint.cycle_number += 1
        checkpoint.current_stage = "idle"
        checkpoint.dry_cycles = result.dry_cycles
        checkpoint.metadata["scratch"] = {}
        checkpoint.metadata["last_verdict"] = falsify.verdict
        checkpoint.metadata["last_target"] = target.statement
        checkpoint.metadata["last_pivot"] = target.is_pivot
        if result.experiment_proposals:
            checkpoint.metadata["experiment_proposals"] = _merge_experiment_proposals(
                checkpoint.metadata.get("experiment_proposals"),
                result.experiment_proposals,
            )
        if falsify.repaired_mechanism:
            checkpoint.metadata["last_repaired_mechanism"] = falsify.repaired_mechanism
        prior = list(checkpoint.metadata.get("grounded_urls") or [])
        merged = []
        seen: set[str] = set()
        for url in prior + sorted(allowed):
            if url not in seen:
                seen.add(url)
                merged.append(url)
        checkpoint.metadata["grounded_urls"] = merged
        dropped = []
        seen_drop: set[str] = set()
        for url in list(self._cycle_dropped) + list(result.dropped_urls):
            if url and url not in seen_drop:
                seen_drop.add(url)
                dropped.append(url)
        if dropped:
            checkpoint.metadata["dropped_urls"] = dropped
        checkpoint.bump_daily(calls=self.llm_calls, cycles=1)
        self.llm_calls = 0
        if falsify.verdict == "falsified" or result.tension_resolved:
            checkpoint.active_tension_id = None
        self.store.save_checkpoint(checkpoint)
        if self.persist_router is not None:
            self.persist_router()
        if self.after_stage is not None:
            self.after_stage("compress", checkpoint)
        return result

    def _complete_json(
        self,
        system: str,
        user: dict[str, Any],
        *,
        required: tuple[str, ...],
        analogy_required: bool = False,
        compress_required: bool = False,
        stage: str = "target",
    ) -> dict[str, Any]:
        prompt = json.dumps(user, ensure_ascii=False, indent=2)
        last_error: Exception | None = None
        raw_text = ""
        attempts = 1 + self.loop_config.max_json_retries
        for attempt in range(attempts):
            self._raise_if_stopped()
            request_system = system if attempt == 0 else REPAIR_SYSTEM
            request_prompt = (
                prompt
                if attempt == 0
                else json.dumps(
                    {
                        "schema_system": system,
                        "malformed": raw_text,
                        "error": str(last_error),
                        "required": list(required),
                    },
                    ensure_ascii=False,
                )
            )
            temperature = (
                self.loop_config.temperature_for(stage)
                if attempt == 0
                else self.loop_config.temperature_for("repair")
            )
            response = self.llm.complete(
                LLMRequest(
                    prompt=request_prompt,
                    system=request_system,
                    temperature=temperature,
                    json_mode=True,
                )
            )
            self.llm_calls += 1
            raw_text = response.text
            try:
                data = extract_json_object(raw_text)
                for field in required:
                    if field not in data or data[field] in (None, ""):
                        raise JSONParseError(f"Missing required field {field}")
                if analogy_required:
                    ExploreOutput.from_dict({**data, "search_results": [], "fetched_pages": []})
                if compress_required:
                    CompressOutput.from_dict(data)
                return data
            except (JSONParseError, AnalogySchemaError) as exc:
                last_error = exc
                logger.info("JSON parse/repair attempt %s failed: %s", attempt + 1, exc)
                continue
        raise JSONParseError(f"LLM JSON remained invalid after retries: {last_error}")

    def _stage_compress_llm(
        self,
        target: TargetOutput,
        explore: ExploreOutput,
        falsify: FalsifyOutput,
        allowed: set[str],
    ) -> CompressOutput | None:
        fallback = deterministic_compress_plan(
            self.store, target=target, explore=explore, falsify=falsify
        )
        user = {
            "target": target.to_dict(),
            "explore": explore.to_dict(),
            "falsify": falsify.to_dict(),
            "living_state": living_snapshot(self.store, full=True),
            "allowed_urls": sorted(allowed),
            "instruction": (
                "Merge and sharpen beliefs, keep contradicting evidence on tensions, "
                "reject near-duplicate analogy domains, update matching open tensions in place, "
                "and emit concrete experiment proposals. Pass evidence_quote for quantitative claims. "
                "If falsify.repaired_mechanism is present, record it as an open tension."
            ),
        }
        try:
            data = self._complete_json(
                COMPRESS_SYSTEM,
                user,
                required=(),
                analogy_required=False,
                compress_required=True,
                stage="compress",
            )
            plan = CompressOutput.from_dict(data)
        except (JSONParseError, AnalogySchemaError, TypeError, ValueError) as exc:
            logger.info("Compress LLM output failed validation; using deterministic fallback: %s", exc)
            return None
        return merge_llm_plan_with_stage_defaults(plan, fallback)

    def _run_searches(self, queries: list[str]) -> list[dict[str, Any]]:
        pack: list[dict[str, Any]] = []
        for query in queries:
            if self.search.remaining <= 0:
                break
            try:
                results = self.search.search(query)
            except QueryBudgetExceeded:
                break
            pack.append(
                {
                    "query": query,
                    "results": [item.to_dict() for item in results],
                }
            )
        return pack

    def _fetch_top(self, evidence_pack: list[dict[str, Any]]) -> list[dict[str, Any]]:
        fetched: list[dict[str, Any]] = []
        seen: set[str] = set()
        already = self._already_fetched_urls()
        for block in evidence_pack:
            for item in block.get("results") or []:
                url = str(item.get("url") or "")
                if not url or url in seen:
                    continue
                seen.add(url)
                canon = _canonical_or_raw(url)
                if canon in already:
                    continue
                page = self.search.fetch(url)
                if page is None:
                    continue
                fetched.append(fetched_to_dict(page))
                already.add(canon)
                already.add(_canonical_or_raw(page.url))
                if len(fetched) >= self.fetch_top_pages:
                    self._record_fetched_urls(already)
                    return fetched
        self._record_fetched_urls(already)
        return fetched

    def _already_fetched_urls(self) -> set[str]:
        checkpoint = self.store.load_checkpoint()
        found: set[str] = set()
        for url in checkpoint.metadata.get("fetched_urls") or []:
            found.add(_canonical_or_raw(str(url)))
        return found

    def _record_fetched_urls(self, urls: set[str]) -> None:
        checkpoint = self.store.load_checkpoint()
        prior = [str(item) for item in (checkpoint.metadata.get("fetched_urls") or [])]
        merged: list[str] = []
        seen: set[str] = set()
        for url in prior + sorted(urls):
            canon = _canonical_or_raw(url)
            if canon and canon not in seen:
                seen.add(canon)
                merged.append(canon)
        checkpoint.metadata["fetched_urls"] = merged
        self.store.save_checkpoint(checkpoint)

    def _checkpoint_stage(self, next_stage: str, scratch: dict[str, Any]) -> None:
        checkpoint = self.store.load_checkpoint()
        checkpoint.current_stage = next_stage
        checkpoint.metadata["scratch"] = scratch
        self.store.save_checkpoint(checkpoint)
        if self.after_stage is not None:
            self.after_stage(next_stage, checkpoint)

    def _raise_if_stopped(self) -> None:
        if self.stop_event is not None and self.stop_event.is_set():
            raise RouterStoppedError("Cognitive loop stopped")

    def _allowed_urls(self, explore: ExploreOutput, falsify: FalsifyOutput) -> set[str]:
        checkpoint = self.store.load_checkpoint()
        prior = list(checkpoint.metadata.get("grounded_urls") or [])
        return allowed_urls_for_cycle(
            self.store,
            search_results=list(explore.search_results),
            fetched_pages=list(explore.fetched_pages),
            extra_results=list(falsify.search_results),
            prior_grounded=prior,
        )

    def _ground_explore(self, explore: ExploreOutput) -> ExploreOutput:
        allowed = allowed_urls_for_cycle(
            self.store,
            search_results=list(explore.search_results),
            fetched_pages=list(explore.fetched_pages),
        )
        dropped: list[str] = []
        grounded_errors = []
        for item in explore.prediction_errors:
            row, drop = ground_mapping_urls(item, allowed)
            grounded_errors.append(row)
            dropped.extend(drop)
        grounded_evidence = []
        for item in explore.evidence:
            row, drop = ground_mapping_urls(item, allowed)
            grounded_evidence.append(row)
            dropped.extend(drop)
        beliefs = []
        quotes = []
        raw_quotes = list(explore.candidate_belief_quotes)
        for index, belief in enumerate(explore.candidate_beliefs):
            text, drop = strip_ungrounded_urls(belief, allowed)
            dropped.extend(drop)
            if not text:
                continue
            beliefs.append(text)
            quotes.append(raw_quotes[index] if index < len(raw_quotes) else "")
        record_dropped(dropped, where="explore")
        self._cycle_dropped.extend(dropped)
        explore.prediction_errors = grounded_errors
        explore.evidence = grounded_evidence
        explore.candidate_beliefs = beliefs
        explore.candidate_belief_quotes = quotes
        return explore

    def _ground_falsify(self, falsify: FalsifyOutput, explore: ExploreOutput) -> FalsifyOutput:
        allowed = self._allowed_urls(explore, falsify)
        kept, dropped = filter_url_list(list(falsify.sources), allowed)
        reasoning, drop_reason = strip_ungrounded_urls(falsify.reasoning, allowed)
        dropped.extend(drop_reason)
        killed = falsify.what_killed_it
        if killed:
            killed, drop_killed = strip_ungrounded_urls(killed, allowed)
            dropped.extend(drop_killed)
        narrowed = falsify.narrowed_statement
        if narrowed:
            narrowed, drop_narrow = strip_ungrounded_urls(narrowed, allowed)
            dropped.extend(drop_narrow)
        repaired = falsify.repaired_mechanism
        if repaired:
            repaired, drop_repair = strip_ungrounded_urls(repaired, allowed)
            dropped.extend(drop_repair)
        record_dropped(dropped, where="falsify")
        self._cycle_dropped.extend(dropped)
        falsify.sources = kept
        falsify.reasoning = reasoning
        falsify.what_killed_it = killed
        falsify.narrowed_statement = narrowed
        falsify.repaired_mechanism = repaired
        return falsify


def _read_brief(workspace: Path) -> str:
    path = workspace / "brief.md"
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def _canonical_or_raw(url: str) -> str:
    try:
        return canonicalize_url(url)
    except Exception:
        return url


def _merge_experiment_proposals(prior: object, incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _key(item: dict[str, Any]) -> str:
        return "|".join(
            str(item.get(field) or "").strip().lower()
            for field in ("setup", "metric", "threshold", "falsification_condition")
        )

    for block in (prior if isinstance(prior, list) else [], incoming):
        for item in block:
            if not isinstance(item, dict):
                continue
            key = _key(item)
            if not key.strip("|") or key in seen:
                continue
            seen.add(key)
            merged.append(item)
    return merged[:12]


