import {
  isProjectStatus,
} from "../lib/format";
import { normalizeKnowledge, normalizeReport } from "../lib/knowledge";
import { safeHttpUrl } from "../lib/urls";
import type {
  Escalation,
  EscalationStatus,
  ExperimentRun,
  ExperimentStatus,
  ExperimentsResponse,
  ExperimentSummaryCounts,
  HealthResponse,
  KeysResponse,
  ProjectDetail,
  ProjectStatus,
  ProjectSummary,
  ProjectTelemetry,
  ProviderKeyStatus,
  SearchHit,
} from "./types";
import { ESCALATION_STATUSES, EXPERIMENT_STATUSES } from "./types";

function asRecord(value: unknown): Record<string, unknown> {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  return {};
}

function asString(value: unknown, fallback = ""): string {
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return fallback;
}

function asNumber(value: unknown, fallback = 0): number {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string" && value.trim() && Number.isFinite(Number(value))) {
    return Number(value);
  }
  return fallback;
}

function asStringList(value: unknown): string[] {
  if (typeof value === "string" && value.trim()) {
    return [value.trim()];
  }
  if (!Array.isArray(value)) {
    return [];
  }
  return value
    .map((item) => {
      if (typeof item === "string") {
        return item.trim();
      }
      const record = asRecord(item);
      return asString(record.message) || asString(record.reason) || asString(record.title) || asString(record.detail);
    })
    .filter(Boolean);
}

function asStatus(value: unknown): ProjectStatus {
  const raw = asString(value).toLowerCase();
  if (raw === "error" || raw === "failed") {
    return "errored";
  }
  if (raw === "idle" || raw === "created") {
    return "stopped";
  }
  if (isProjectStatus(raw)) {
    return raw;
  }
  return "stopped";
}

export function normalizeHealth(value: unknown): HealthResponse {
  const record = asRecord(value);
  return {
    status: asString(record.status, "ok") || "ok",
    version: asString(record.version) || undefined,
    python_version: asString(record.python_version) || undefined,
    daemon: typeof record.daemon === "boolean" ? record.daemon : undefined,
  };
}

export function normalizeKeys(value: unknown): KeysResponse {
  const record = asRecord(value);
  const raw = Array.isArray(record.providers) ? record.providers : Array.isArray(value) ? value : [];
  const providers: ProviderKeyStatus[] = raw.map((item) => {
    const row = asRecord(item);
    const preview = asString(row.masked_preview);
    return {
      provider: asString(row.provider, "unknown"),
      configured: Boolean(row.configured),
      key_count: asNumber(row.key_count),
      masked_preview: preview || null,
    };
  });
  return { providers };
}

export function normalizeProjectSummary(value: unknown): ProjectSummary {
  const record = asRecord(value);
  const blockers = asStringList(record.blockers);
  return {
    id: asString(record.id),
    name: asString(record.name, "Untitled research"),
    topic: asString(record.topic),
    status: asStatus(record.status),
    current_cycle: asNumber(record.current_cycle),
    current_stage: asString(record.current_stage, "idle"),
    elapsed_seconds: asNumber(record.elapsed_seconds),
    tokens_burned: asNumber(record.tokens_burned),
    prompt_tokens: asNumber(record.prompt_tokens),
    completion_tokens: asNumber(record.completion_tokens),
    total_requests: asNumber(record.total_requests),
    failed_requests: asNumber(record.failed_requests),
    error_rate: asNumber(record.error_rate),
    last_error: asString(record.last_error) || null,
    blockers,
    updated_at: asString(record.updated_at),
  };
}

function normalizeSearch(value: unknown): SearchHit | null {
  const record = asRecord(value);
  const url = safeHttpUrl(asString(record.url)) ?? "";
  const query = asString(record.query);
  const title = asString(record.title) || url || query;
  if (!query && !url && !title) {
    return null;
  }
  return {
    cycle: asNumber(record.cycle),
    query,
    provider: asString(record.provider, "unknown"),
    url,
    title,
    timestamp: asString(record.timestamp),
  };
}

function telemetryFrom(summary: ProjectSummary, value: unknown): ProjectTelemetry {
  const record = asRecord(value);
  return {
    status: record.status ? asStatus(record.status) : summary.status,
    current_cycle: record.current_cycle != null ? asNumber(record.current_cycle) : summary.current_cycle,
    current_stage: asString(record.current_stage, summary.current_stage),
    elapsed_seconds: record.elapsed_seconds != null ? asNumber(record.elapsed_seconds) : summary.elapsed_seconds,
    tokens_burned: record.tokens_burned != null ? asNumber(record.tokens_burned) : summary.tokens_burned,
    prompt_tokens: record.prompt_tokens != null ? asNumber(record.prompt_tokens) : summary.prompt_tokens,
    completion_tokens:
      record.completion_tokens != null ? asNumber(record.completion_tokens) : summary.completion_tokens,
    total_requests: record.total_requests != null ? asNumber(record.total_requests) : summary.total_requests,
    failed_requests: record.failed_requests != null ? asNumber(record.failed_requests) : summary.failed_requests,
    error_rate: record.error_rate != null ? asNumber(record.error_rate) : summary.error_rate,
    last_error: asString(record.last_error, summary.last_error ?? "") || summary.last_error,
  };
}

export function normalizeProjectDetail(value: unknown): ProjectDetail {
  const record = asRecord(value);
  const nested = asRecord(record.project);
  const source = Object.keys(nested).length > 0 ? { ...record, ...nested } : record;
  const summary = normalizeProjectSummary(source);
  const searchesRaw = Array.isArray(source.searches) ? source.searches : [];
  const living = asRecord(source.living);
  const constraints = Array.isArray(source.constraints)
    ? asStringList(source.constraints).join("; ")
    : asString(source.constraints);
  return {
    ...summary,
    goal: asString(source.goal),
    constraints,
    seed_questions: asStringList(source.seed_questions),
    max_cycles: source.max_cycles == null || source.max_cycles === "" ? null : asNumber(source.max_cycles),
    created_at: asString(source.created_at) || null,
    telemetry: telemetryFrom(summary, source.telemetry),
    searches: searchesRaw.map(normalizeSearch).filter((item): item is SearchHit => item !== null),
    beliefs: normalizeKnowledge(source.beliefs ?? living.beliefs),
    tensions: normalizeKnowledge(source.tensions ?? living.tensions),
    analogies: normalizeKnowledge(source.analogies ?? living.analogies),
    dead_ends: normalizeKnowledge(source.dead_ends ?? living.dead_ends),
    discoveries: normalizeKnowledge(source.discoveries ?? living.discoveries),
    report: normalizeReport(source.report ?? living.report),
    blockers: asStringList(source.blockers).length ? asStringList(source.blockers) : summary.blockers,
    living: Object.keys(living).length
      ? {
          beliefs: asString(living.beliefs),
          tensions: asString(living.tensions),
          analogies: asString(living.analogies),
          dead_ends: asString(living.dead_ends),
          discoveries: asString(living.discoveries),
          report: asString(living.report),
        }
      : undefined,
  };
}

export function normalizeProjects(value: unknown): ProjectSummary[] {
  const record = asRecord(value);
  const raw = Array.isArray(record.projects) ? record.projects : Array.isArray(value) ? value : [];
  return raw.map(normalizeProjectSummary).filter((project) => project.id);
}

function asEscalationStatus(value: unknown): EscalationStatus {
  const raw = asString(value).toLowerCase();
  if ((ESCALATION_STATUSES as readonly string[]).includes(raw)) {
    return raw as EscalationStatus;
  }
  if (raw === "approve" || raw === "accepted") {
    return "approved";
  }
  if (raw === "deny" || raw === "rejected") {
    return "denied";
  }
  return "pending";
}

export function normalizeEscalation(value: unknown): Escalation | null {
  const record = asRecord(value);
  const id = asString(record.id);
  if (!id) {
    return null;
  }
  const projectId = asString(record.project_id);
  return {
    id,
    project_id: projectId || null,
    action: asString(record.action, "unknown"),
    caller: asString(record.caller, "unknown"),
    reason: asString(record.reason),
    status: asEscalationStatus(record.status),
    created_at: asString(record.created_at),
    payload: asRecord(record.payload),
    resolved_at: asString(record.resolved_at) || null,
    decision:
      asString(record.decision) === "approve" || asString(record.decision) === "deny"
        ? (asString(record.decision) as "approve" | "deny")
        : null,
  };
}

export function normalizeEscalations(value: unknown): Escalation[] {
  const record = asRecord(value);
  const raw = Array.isArray(record.escalations) ? record.escalations : Array.isArray(value) ? value : [];
  return raw.map(normalizeEscalation).filter((item): item is Escalation => item !== null);
}

function asMetricMap(value: unknown): Record<string, number> {
  const record = asRecord(value);
  const metrics: Record<string, number> = {};
  for (const [key, item] of Object.entries(record)) {
    const number = asNumber(item, Number.NaN);
    if (Number.isFinite(number)) {
      metrics[key] = number;
    }
  }
  return metrics;
}

function asExperimentStatus(value: unknown): ExperimentStatus {
  const raw = asString(value).toLowerCase();
  if ((EXPERIMENT_STATUSES as readonly string[]).includes(raw)) {
    return raw as ExperimentStatus;
  }
  return "error";
}

export function normalizeExperimentRun(value: unknown): ExperimentRun | null {
  const record = asRecord(value);
  const runId = asString(record.run_id);
  if (!runId) {
    return null;
  }
  const exitCode = record.exit_code;
  return {
    run_id: runId,
    spec_id: asString(record.spec_id),
    hypothesis: asString(record.hypothesis),
    status: asExperimentStatus(record.status),
    git_sha: asString(record.git_sha),
    started_at: asString(record.started_at),
    ended_at: asString(record.ended_at),
    wall_sec: asNumber(record.wall_sec),
    cpu_sec: asNumber(record.cpu_sec),
    exit_code: exitCode == null || exitCode === "" ? null : asNumber(exitCode),
    baseline_metrics: asMetricMap(record.baseline_metrics),
    candidate_metrics: asMetricMap(record.candidate_metrics),
    is_frontier: Boolean(record.is_frontier) || asExperimentStatus(record.status) === "frontier",
    verdict_reason: asString(record.verdict_reason),
    hardware_meta: asRecord(record.hardware_meta),
    artifact_dir: asString(record.artifact_dir),
  };
}

function emptyExperimentSummary(): ExperimentSummaryCounts {
  return { total: 0, frontier: 0, passed: 0, falsified: 0, blocked: 0, error: 0, timeout: 0 };
}

export function normalizeExperiments(value: unknown): ExperimentsResponse {
  const record = asRecord(value);
  const runs = (Array.isArray(record.runs) ? record.runs : [])
    .map(normalizeExperimentRun)
    .filter((item): item is ExperimentRun => item !== null);
  const frontier = (Array.isArray(record.frontier) ? record.frontier : runs.filter((run) => run.is_frontier))
    .map(normalizeExperimentRun)
    .filter((item): item is ExperimentRun => item !== null);
  const summaryRecord = asRecord(record.summary);
  const summary = emptyExperimentSummary();
  summary.total = asNumber(summaryRecord.total, runs.length);
  summary.frontier = asNumber(summaryRecord.frontier, frontier.length);
  summary.passed = asNumber(summaryRecord.passed, runs.filter((run) => run.status === "passed").length);
  summary.falsified = asNumber(summaryRecord.falsified, runs.filter((run) => run.status === "falsified").length);
  summary.blocked = asNumber(
    summaryRecord.blocked,
    runs.filter((run) => run.status === "blocked_approval").length,
  );
  summary.error = asNumber(summaryRecord.error, runs.filter((run) => run.status === "error").length);
  summary.timeout = asNumber(summaryRecord.timeout, runs.filter((run) => run.status === "timeout").length);
  return { runs, frontier, summary };
}
