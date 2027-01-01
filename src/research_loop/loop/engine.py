"""Cognitive loop with prior-art gating, frontier rotation, and crash/resume."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from research_loop.config.models import LoopConfig
from research_loop.dossier import generate_dossier
from research_loop.experiments.ledger import compact_ledger_summary
from research_loop.loop.budget import TokenBudgetExceeded, check_token_budget, estimate_tokens
from research_loop.loop.compress import (
    COMPRESS_EVIDENCE_CHARS,
    COMPRESS_PAGE_CHARS,
    CompressResult,
    compact_living_snapshot,
    compress_cycle,
    deterministic_compress_plan,
    living_snapshot,
    merge_llm_plan_with_stage_defaults,
    open_tensions,
)
from research_loop.loop.excerpt import excerpt_document, excerpt_fetched_pages
from research_loop.loop.grounding import (
    allowed_urls_for_cycle,
    collect_source_texts,
    filter_url_list,
    ground_mapping_urls,
    record_dropped,
    strip_ungrounded_urls,
)
from research_loop.loop.jsonutil import JSONParseError, extract_json_object
from research_loop.loop.prior_art import (
    PriorArtVerdict,
    apply_same_cycle_coverage,
    collect_same_cycle_evidence,
    fallback_prior_art_verdict,
    generate_prior_art_queries,
    ground_prior_art_verdict,
    proposed_mechanism,
    same_cycle_evidence_as_hits,
    should_run_prior_art,
)
from research_loop.loop.prompts import (
    COMPRESS_SYSTEM,
    EXPLORE_SYSTEM,
    FALSIFY_SYSTEM,
    PRIOR_ART_SYSTEM,
    REPAIR_SYSTEM,
    TARGET_SYSTEM,
    cognitive_phase_for,
)
from research_loop.loop.queries import extract_keyword_query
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
from research_loop.state.models import FrontierHistory, FrontierThread
from research_loop.state.snapshots import write_cycle_snapshot
from research_loop.state.store import StateStore
from research_loop.state.telemetry import TelemetryStore

logger = logging.getLogger(__name__)

AfterStageFn = Callable[[str, Checkpoint], None]


class SupportsComplete(Protocol):
    def complete(self, request: LLMRequest) -> LLMResponse: ...


class CognitiveLoop:
    """Run Target → Explore → Falsify → Prior-Art → Compress against living research state."""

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
        telemetry: TelemetryStore | None = None,
        secrets: list[str] | None = None,
    ) -> None:
        self.store = store
        self.llm = llm
        self.search = search
        self.loop_config = loop_config or LoopConfig()
        self.fetch_top_pages = fetch_top_pages
        self.persist_router = persist_router
        self.stop_event = stop_event
        self.after_stage = after_stage
        self.telemetry = telemetry or TelemetryStore(store.workspace, secrets=secrets)
        self.llm_calls = 0
        self._cycle_dropped: list[str] = []
        self._search_history_index = 0
        self._cycle_tokens = 0
        self._run_tokens = 0

    def run_cycles(self, n: int) -> list[CompressResult]:
        results: list[CompressResult] = []
        checkpoint = self.store.load_checkpoint()
        self.telemetry.mark_running(cycle=checkpoint.cycle_number, stage=checkpoint.current_stage)
        try:
            for _ in range(max(0, n)):
                self._raise_if_stopped()
                results.append(self.run_cycle())
        except TokenBudgetExceeded as exc:
            self.telemetry.mark_stopped(paused=True, blocker=str(exc))
            return results
        except RouterStoppedError:
            paused = self.store.load_checkpoint().current_stage != "idle"
            self.telemetry.mark_stopped(paused=paused, blocker="stopped by operator")
            raise
        except Exception as exc:
            self.telemetry.mark_error(str(exc))
            raise
        self.telemetry.mark_completed()
        return results

    def run_daemon(self) -> None:
        checkpoint = self.store.load_checkpoint()
        self.telemetry.mark_running(cycle=checkpoint.cycle_number, stage=checkpoint.current_stage)
        try:
            while True:
                self._raise_if_stopped()
                self.run_cycle()
        except TokenBudgetExceeded as exc:
            self.telemetry.mark_stopped(paused=True, blocker=str(exc))
            return
        except RouterStoppedError:
            paused = self.store.load_checkpoint().current_stage != "idle"
            self.telemetry.mark_stopped(paused=paused, blocker="stopped by operator")
            raise
        except Exception as exc:
            self.telemetry.mark_error(str(exc))
            raise

    def run_cycle(self) -> CompressResult:
        checkpoint = self.store.load_checkpoint()
        scratch = dict(checkpoint.metadata.get("scratch") or {})
        self.telemetry.mark_running(
            cycle=checkpoint.cycle_number + (0 if checkpoint.current_stage != "idle" else 1),
            stage=checkpoint.current_stage if checkpoint.current_stage != "idle" else "target",
        )
        if checkpoint.current_stage == "idle":
            checkpoint.current_stage = "target"
            checkpoint.metadata["scratch"] = {}
            checkpoint.metadata["cycle_started"] = checkpoint.cycle_number + 1
            self.store.save_checkpoint(checkpoint)
            scratch = {}
            self.search.begin_cycle(queries_used=0)
            self._cycle_dropped = []
            self._search_history_index = 0
            self._cycle_tokens = 0
            self._reset_stage_summaries()
        else:
            used = int(scratch.get("queries_used") or 0)
            self.search.begin_cycle(queries_used=used)
            if self.search.history == [] and scratch.get("search_history"):
                self.search.history = list(scratch.get("search_history") or [])
            self._search_history_index = 0
        self.search.configure_prior_art(
            budget=self.loop_config.prior_art_queries if self.loop_config.prior_art_enabled else 0,
            used=int(scratch.get("prior_art_queries_used") or 0),
        )

        if checkpoint.current_stage == "target":
            target = self._stage_target(checkpoint)
            scratch["target"] = target.to_dict()
            self._write_stage_summary("target", target.to_dict())
            self._checkpoint_stage("explore", scratch)
            checkpoint = self.store.load_checkpoint()
        else:
            target = TargetOutput.from_dict(scratch["target"])

        if checkpoint.current_stage == "explore":
            explore = self._stage_explore(target)
            scratch["explore"] = explore.to_dict()
            self._write_stage_summary("explore", _explore_summary(explore))
            scratch["queries_used"] = self.search.queries_used
            scratch["search_history"] = list(self.search.history)
            self._checkpoint_stage("falsify", scratch)
            checkpoint = self.store.load_checkpoint()
        else:
            explore = ExploreOutput.from_dict(scratch["explore"])

        if checkpoint.current_stage == "falsify":
            falsify = self._stage_falsify(target, explore)
            scratch["falsify"] = falsify.to_dict()
            self._write_stage_summary("falsify", falsify.to_dict())
            scratch["queries_used"] = self.search.queries_used
            scratch["search_history"] = list(self.search.history)
            next_stage = (
                "prior_art"
                if should_run_prior_art(
                    falsify, enabled=self.loop_config.prior_art_enabled
                )
                else "compress"
            )
            self._checkpoint_stage(next_stage, scratch)
            checkpoint = self.store.load_checkpoint()
        else:
            falsify = FalsifyOutput.from_dict(scratch["falsify"])

        if checkpoint.current_stage == "prior_art":
            prior_art = self._stage_prior_art(target, explore, falsify)
            scratch["prior_art"] = prior_art.to_dict()
            self._write_stage_summary("prior_art", prior_art.to_dict())
            scratch["queries_used"] = self.search.queries_used
            scratch["prior_art_queries_used"] = self.search.prior_art_queries_used
            scratch["search_history"] = list(self.search.history)
            self._checkpoint_stage("compress", scratch)
            checkpoint = self.store.load_checkpoint()
        elif scratch.get("prior_art"):
            prior_art = PriorArtVerdict.from_dict(scratch["prior_art"])
        else:
            prior_art = PriorArtVerdict.skipped_verdict(proposed_mechanism(target, falsify))

        result = self._stage_compress(checkpoint, target, explore, falsify, prior_art)
        return result

    def _stage_target(self, checkpoint: Checkpoint) -> TargetOutput:
        brief = _read_brief(self.store.workspace)
        snapshot = living_snapshot(self.store)
        tensions = open_tensions(self.store)
        force_pivot = checkpoint.dry_cycles >= self.loop_config.dry_cycle_threshold
        history = FrontierHistory.from_raw(
            checkpoint.frontier_history,
            consecutive_same_frontier=checkpoint.consecutive_same_frontier,
        )
        force_rotate = history.should_rotate(self.loop_config.max_consecutive_same_frontier)
        recent_threads = history.recent_labels()
        instruction = "Pick ONE falsifiable hypothesis or unresolved tension."
        if force_pivot:
            instruction = (
                "Forced zoom-out / lateral pivot: pick a seam between explored ideas or domains."
            )
        if force_rotate:
            rotate = (
                "Frontier rotation: the loop has spent "
                f"{history.consecutive_same_frontier} consecutive cycles on the same "
                "sub-question/tension cluster. Step away from recently worked threads "
                f"{recent_threads} and pick an under-explored open tension or a different "
                "sub-question from brief.md."
            )
            instruction = f"{instruction} {rotate}" if force_pivot else rotate
        user = {
            "brief": brief,
            "living_state": snapshot,
            "open_tension_ids": [entry.id for entry in tensions],
            "dry_cycles": checkpoint.dry_cycles,
            "force_pivot": force_pivot,
            "force_frontier_rotation": force_rotate,
            "consecutive_same_frontier": history.consecutive_same_frontier,
            "recent_frontier_threads": recent_threads,
            "frontier_history": checkpoint.frontier_history,
            "cognitive_phase": cognitive_phase_for("target"),
            "instruction": instruction,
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
        if not target.frontier_tag:
            target.frontier_tag = extract_keyword_query(target.statement, max_words=6) or None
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
            "fetched_pages": excerpt_fetched_pages(
                fetched, max_chars=self.loop_config.max_fetched_page_chars
            ),
            "query_budget_remaining": self.search.remaining,
            "cognitive_phase": cognitive_phase_for("explore"),
            "instruction": (
                "Stay 100% optimistic, divergent, and associative. Do not falsify, "
                "narrow, or apply prior-art skepticism in this stage."
            ),
        }
        experiment_summary = compact_ledger_summary(self.store.workspace)
        if experiment_summary is not None:
            user["experiment_ledger"] = experiment_summary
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
        self._flush_search_telemetry()
        user = {
            "target": target.to_dict(),
            "explore": _explore_for_prompt(
                explore, max_chars=self.loop_config.max_fetched_page_chars
            ),
            "adversarial_search": adversarial_hits,
            "cognitive_phase": cognitive_phase_for("falsify"),
            "instruction": (
                "Phase B skeptical rigor starts now. Demand specific numbers, quantitative "
                "failure regimes, or cited counterexamples. Qualitative restatements of the "
                "brief are not survival. A survives verdict requires at least one grounded source URL."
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

    def _stage_prior_art(
        self,
        target: TargetOutput,
        explore: ExploreOutput,
        falsify: FalsifyOutput,
    ) -> PriorArtVerdict:
        mechanism = proposed_mechanism(target, falsify)
        query_limit = min(2, max(0, self.loop_config.prior_art_queries))
        queries = generate_prior_art_queries(mechanism, limit=max(1, query_limit) if query_limit else 1)
        if query_limit == 0:
            queries = []
        evidence_pack: list[dict[str, Any]] = []
        for query in queries[: self.loop_config.prior_art_queries]:
            if self.search.prior_art_remaining <= 0:
                break
            try:
                hits = self.search.search_prior_art(query)
            except QueryBudgetExceeded:
                break
            evidence_pack.append(
                {
                    "query": query,
                    "results": [item.to_dict() for item in hits],
                }
            )
        self._flush_search_telemetry()
        same_cycle = collect_same_cycle_evidence(
            search_results=list(explore.search_results),
            fetched_pages=list(explore.fetched_pages),
            extra_results=list(falsify.search_results),
        )
        combined_hits = list(evidence_pack) + same_cycle_evidence_as_hits(same_cycle)
        user = {
            "mechanism": mechanism,
            "target": target.to_dict(),
            "falsify": falsify.to_dict(),
            "checked_queries": queries,
            "prior_art_hits": evidence_pack,
            "same_cycle_evidence": _excerpt_same_cycle_evidence(
                same_cycle, max_chars=self.loop_config.max_fetched_page_chars
            ),
            "cognitive_phase": cognitive_phase_for("prior_art"),
            "instruction": (
                "Classify the proposed mechanism against BOTH the dedicated prior-art hits "
                "AND same-cycle evidence already fetched earlier in this cycle. "
                "If a same-cycle paper already covers the mechanism, classify already_exists. "
                "Use only URLs from prior_art_hits or same_cycle_evidence. Do not invent citations."
            ),
        }
        try:
            data = self._complete_json(
                PRIOR_ART_SYSTEM,
                user,
                required=("classification",),
                prior_art_required=True,
                stage="prior_art",
            )
            data["search_results"] = combined_hits
            if not data.get("checked_queries"):
                data["checked_queries"] = queries
            if not data.get("mechanism"):
                data["mechanism"] = mechanism
            verdict = PriorArtVerdict.from_dict(data)
        except (JSONParseError, TypeError, ValueError) as exc:
            logger.info("Prior-art classifier failed; using fallback verdict: %s", exc)
            verdict = fallback_prior_art_verdict(
                mechanism=mechanism,
                queries=queries,
                search_results=combined_hits,
            )
        verdict = apply_same_cycle_coverage(
            verdict, mechanism=mechanism, same_cycle_evidence=same_cycle
        )
        verdict.checked_queries = list(queries)
        verdict.search_results = combined_hits
        allowed = self._allowed_urls(explore, falsify, prior_art=verdict)
        grounded, dropped = ground_prior_art_verdict(verdict, allowed)
        record_dropped(dropped, where="prior_art")
        self._cycle_dropped.extend(dropped)
        return grounded

    def _stage_compress(
        self,
        checkpoint: Checkpoint,
        target: TargetOutput,
        explore: ExploreOutput,
        falsify: FalsifyOutput,
        prior_art: PriorArtVerdict,
    ) -> CompressResult:
        allowed = self._allowed_urls(explore, falsify, prior_art=prior_art)
        source_texts = collect_source_texts(
            search_results=list(explore.search_results) + list(prior_art.search_results),
            fetched_pages=list(explore.fetched_pages),
            extra_results=list(falsify.search_results),
        )
        compressed = self._stage_compress_llm(target, explore, falsify, allowed, prior_art)
        result = compress_cycle(
            self.store,
            target=target,
            explore=explore,
            falsify=falsify,
            dry_cycles=checkpoint.dry_cycles,
            allowed_urls=allowed,
            compressed=compressed,
            source_texts=source_texts,
            prior_art=prior_art,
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
        elif prior_art.novelty_blocked:
            # already_exists mechanisms must not leave a stale novelty proposal as the latest emit.
            checkpoint.metadata["last_blocked_experiment"] = True
        if falsify.repaired_mechanism:
            checkpoint.metadata["last_repaired_mechanism"] = falsify.repaired_mechanism
        if not prior_art.skipped:
            checkpoint.metadata["last_prior_art"] = prior_art.to_dict()
            audits = list(checkpoint.metadata.get("prior_art_audits") or [])
            audits.append(prior_art.to_dict())
            checkpoint.metadata["prior_art_audits"] = audits[-12:]
        self._record_frontier(checkpoint, target)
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
        self.telemetry.mark_stage(cycle=checkpoint.cycle_number, stage="idle")
        self._write_stage_summary(
            "compress",
            {
                "belief_shift": result.belief_shift,
                "tension_resolved": result.tension_resolved,
                "dry_cycles": result.dry_cycles,
                "experiment_proposals": list(result.experiment_proposals),
                "prior_art": result.prior_art,
            },
        )
        generate_dossier(self.store, output=self.store.workspace / "dossier.md")
        write_cycle_snapshot(self.store.workspace, checkpoint.cycle_number)
        if self.persist_router is not None:
            self.persist_router()
        self.telemetry.clear_transient_blockers()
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
        prior_art_required: bool = False,
        stage: str = "target",
        compact: bool = False,
    ) -> dict[str, Any]:
        prompt = json.dumps(
            user,
            ensure_ascii=False,
            indent=None if compact else 2,
            separators=(",", ":") if compact else None,
        )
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
            check_token_budget(
                cycle_used=self._cycle_tokens,
                run_used=self._run_tokens,
                max_tokens_per_cycle=self.loop_config.max_tokens_per_cycle,
                max_tokens_per_run=self.loop_config.max_tokens_per_run,
            )
            try:
                response = self.llm.complete(
                    LLMRequest(
                        prompt=request_prompt,
                        system=request_system,
                        temperature=temperature,
                        json_mode=True,
                    )
                )
            except Exception as exc:
                self.telemetry.record_llm_failure(str(exc))
                raise
            self.telemetry.record_llm_success(response.usage)
            prompt_tokens, completion_tokens = _usage_or_estimate(
                response.usage, request_system, request_prompt, response.text
            )
            burned = prompt_tokens + completion_tokens
            self._cycle_tokens += burned
            self._run_tokens += burned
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
                if prior_art_required:
                    PriorArtVerdict.from_dict(data)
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
        prior_art: PriorArtVerdict,
    ) -> CompressOutput | None:
        fallback = deterministic_compress_plan(
            self.store, target=target, explore=explore, falsify=falsify
        )
        cycle_delta = _compress_cycle_delta(target, explore, falsify, prior_art)
        user = {
            "cycle_delta": cycle_delta,
            "target": cycle_delta["target"],
            "explore": cycle_delta["explore"],
            "falsify": cycle_delta["falsify"],
            "prior_art": cycle_delta["prior_art"],
            "living_state": compact_living_snapshot(self.store),
            "allowed_urls": sorted(allowed),
            "cognitive_phase": cognitive_phase_for("compress"),
            "instruction": (
                "Phase B skeptical compression. Use cycle_delta plus living_state. "
                "Merge and sharpen beliefs, keep contradicting evidence on tensions, "
                "reject near-duplicate analogy domains, update matching open tensions "
                "in place, and emit concrete experiment proposals. Pass evidence_quote "
                "for quantitative claims. If falsify.repaired_mechanism is present, record it as an "
                "open tension. If prior_art.classification is already_exists, do not claim novelty "
                "or emit experiment proposals."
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
                compact=True,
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
        self._flush_search_telemetry()
        return pack

    def _fetch_top(self, evidence_pack: list[dict[str, Any]]) -> list[dict[str, Any]]:
        fetched: list[dict[str, Any]] = []
        seen: set[str] = set()
        already = self._already_fetched_urls()
        for block in evidence_pack:
            for item in block.get("results") or []:
                url = str(item.get("url") or "")
                if not url:
                    continue
                canon = _canonical_or_raw(url)
                if canon in seen:
                    continue
                seen.add(canon)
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
        cycle = checkpoint.cycle_number + (0 if next_stage == "idle" else 1)
        self.telemetry.mark_stage(cycle=cycle, stage=next_stage)
        if self.after_stage is not None:
            self.after_stage(next_stage, checkpoint)

    def _flush_search_telemetry(self) -> None:
        checkpoint = self.store.load_checkpoint()
        cycle = checkpoint.cycle_number + (0 if checkpoint.current_stage == "idle" else 1)
        history = list(self.search.history)
        for block in history[self._search_history_index :]:
            if isinstance(block, dict):
                self.telemetry.record_search_block(cycle, block)
        self._search_history_index = len(history)

    def _raise_if_stopped(self) -> None:
        if self.stop_event is not None and self.stop_event.is_set():
            raise RouterStoppedError("Cognitive loop stopped")

    def _allowed_urls(
        self,
        explore: ExploreOutput,
        falsify: FalsifyOutput,
        prior_art: PriorArtVerdict | None = None,
    ) -> set[str]:
        checkpoint = self.store.load_checkpoint()
        prior = list(checkpoint.metadata.get("grounded_urls") or [])
        extra = list(falsify.search_results)
        search_results = list(explore.search_results)
        if prior_art is not None:
            search_results = search_results + list(prior_art.search_results)
        return allowed_urls_for_cycle(
            self.store,
            search_results=search_results,
            fetched_pages=list(explore.fetched_pages),
            extra_results=extra,
            prior_grounded=prior,
        )

    def _record_frontier(self, checkpoint: Checkpoint, target: TargetOutput) -> None:
        history = FrontierHistory.from_raw(
            checkpoint.frontier_history,
            consecutive_same_frontier=checkpoint.consecutive_same_frontier,
        )
        history.record(
            FrontierThread(
                key=_frontier_key(target),
                label=_frontier_label(target),
                cycle=checkpoint.cycle_number,
                tension_id=target.tension_id,
                frontier_tag=target.frontier_tag,
            )
        )
        checkpoint.frontier_history = history.to_list()
        checkpoint.consecutive_same_frontier = history.consecutive_same_frontier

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


    def _reset_stage_summaries(self) -> None:
        stages = self.store.workspace / "stages"
        if stages.is_dir():
            for path in stages.glob("*.json"):
                try:
                    path.unlink()
                except OSError:
                    continue
        stages.mkdir(parents=True, exist_ok=True)

    def _write_stage_summary(self, stage: str, payload: dict[str, Any]) -> None:
        stages = self.store.workspace / "stages"
        stages.mkdir(parents=True, exist_ok=True)
        path = stages / f"{stage}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_brief(workspace: Path) -> str:
    path = workspace / "brief.md"
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def _frontier_key(target: TargetOutput) -> str:
    if target.tension_id:
        return f"tension:{target.tension_id}"
    tag = (target.frontier_tag or "").strip().lower()
    if tag:
        return f"tag:{tag}"
    theme = extract_keyword_query(target.statement, max_words=6).lower()
    return f"theme:{theme or 'unknown'}"


def _frontier_label(target: TargetOutput) -> str:
    if target.frontier_tag:
        return target.frontier_tag
    if target.tension_id:
        return f"{target.tension_id}: {target.statement[:80]}"
    return target.statement[:120]


def _canonical_or_raw(url: str) -> str:
    try:
        return canonicalize_url(url)
    except Exception:
        return url


def _usage_or_estimate(
    usage: dict[str, Any] | None,
    system: str,
    prompt: str,
    completion: str,
) -> tuple[int, int]:
    from research_loop.state.telemetry import normalize_usage

    prompt_tokens, completion_tokens = normalize_usage(usage)
    if prompt_tokens or completion_tokens:
        return prompt_tokens, completion_tokens
    return estimate_tokens(system, prompt), estimate_tokens(completion)


def _bound_text(value: Any, max_chars: int) -> str:
    text = str(value or "").strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _compress_cycle_delta(
    target: TargetOutput,
    explore: ExploreOutput,
    falsify: FalsifyOutput,
    prior_art: PriorArtVerdict,
) -> dict[str, Any]:
    """Compact Stage 4 input: cycle findings plus bounded evidence excerpts."""
    hits: list[dict[str, Any]] = []
    for block in list(explore.search_results) + list(falsify.search_results):
        if not isinstance(block, dict):
            continue
        results = block.get("results") if isinstance(block.get("results"), list) else [block]
        query = str(block.get("query") or "")
        for item in results:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "")
            if not url:
                continue
            hits.append(
                {
                    "query": query,
                    "title": _bound_text(item.get("title"), 160),
                    "url": url,
                    "snippet": _bound_text(item.get("snippet") or item.get("text"), COMPRESS_EVIDENCE_CHARS),
                }
            )
            if len(hits) >= 12:
                break
        if len(hits) >= 12:
            break
    pages = []
    for page in list(explore.fetched_pages)[:2]:
        if not isinstance(page, dict):
            continue
        pages.append(
            {
                "url": page.get("url"),
                "excerpt": excerpt_document(str(page.get("text") or ""), max_chars=COMPRESS_PAGE_CHARS),
            }
        )
    prior = prior_art.to_dict()
    prior.pop("search_results", None)
    return {
        "target": {
            "statement": target.statement,
            "falsifiable_prediction": target.falsifiable_prediction,
            "tension_id": target.tension_id,
            "frontier_tag": target.frontier_tag,
            "target_kind": target.target_kind,
        },
        "explore": {
            "prediction_errors": list(explore.prediction_errors)[:8],
            "analogies": [item.to_dict() for item in explore.analogies],
            "candidate_beliefs": list(explore.candidate_beliefs),
            "candidate_belief_quotes": list(explore.candidate_belief_quotes),
            "evidence": [
                {
                    "note": _bound_text(item.get("note"), COMPRESS_EVIDENCE_CHARS),
                    "url": item.get("url"),
                }
                for item in explore.evidence
                if isinstance(item, dict)
            ][:8],
            "search_hits": hits,
            "fetched_excerpts": pages,
        },
        "falsify": {
            "verdict": falsify.verdict,
            "reasoning": _bound_text(falsify.reasoning, 1200),
            "counterevidence": list(falsify.counterevidence)[:6],
            "confounders": list(falsify.confounders)[:6],
            "sources": list(falsify.sources),
            "narrowed_statement": falsify.narrowed_statement,
            "what_killed_it": falsify.what_killed_it,
            "quantitative_check": falsify.quantitative_check,
            "evidence_quote": falsify.evidence_quote,
            "repaired_mechanism": falsify.repaired_mechanism,
        },
        "prior_art": prior,
    }


def _explore_for_prompt(explore: Any, *, max_chars: int) -> dict[str, Any]:
    payload = explore.to_dict()
    payload["fetched_pages"] = excerpt_fetched_pages(
        list(payload.get("fetched_pages") or []), max_chars=max_chars
    )
    return payload


def _explore_summary(explore: Any) -> dict[str, Any]:
    payload = explore.to_dict()
    pages = []
    for page in payload.get("fetched_pages") or []:
        if not isinstance(page, dict):
            continue
        text = str(page.get("text") or "")
        pages.append(
            {
                "url": page.get("url"),
                "chars": len(text),
                "excerpt": excerpt_document(text, max_chars=1200),
            }
        )
    payload["fetched_pages"] = pages
    return payload


def _excerpt_same_cycle_evidence(
    evidence: list[dict[str, Any]], *, max_chars: int
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in evidence:
        row = dict(item)
        if row.get("text"):
            row["text"] = excerpt_document(str(row.get("text") or ""), max_chars=max_chars)
        if row.get("snippet"):
            row["snippet"] = excerpt_document(str(row.get("snippet") or ""), max_chars=min(2000, max_chars))
        rows.append(row)
    return rows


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


