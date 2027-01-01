export const PROJECT_STATUSES = [
  "running",
  "paused",
  "stopped",
  "errored",
  "completed",
] as const;

export type ProjectStatus = (typeof PROJECT_STATUSES)[number];

export type ConnectionMode = "live" | "preview" | "offline";

export interface HealthResponse {
  status: string;
  version?: string;
  python_version?: string;
  daemon?: boolean;
}

export interface ProviderKeyStatus {
  provider: string;
  configured: boolean;
  key_count: number;
  masked_preview: string | null;
}

export interface KeysResponse {
  providers: ProviderKeyStatus[];
}

export interface SaveKeysRequest {
  provider: string;
  api_keys: string[];
}

export interface KeyValidationResult {
  ok: boolean;
  provider: string;
  checked: number;
  error: string | null;
  results: Array<{
    ok: boolean;
    masked_preview?: string;
    detail?: string;
    error?: string;
  }>;
}

export interface DoctorCheck {
  name: string;
  status: string;
  detail: string;
  action?: string;
}

export interface DoctorReport {
  ok: boolean;
  checks: DoctorCheck[];
}

export interface ProjectSummary {
  id: string;
  name: string;
  topic: string;
  status: ProjectStatus;
  current_cycle: number;
  current_stage: string;
  elapsed_seconds: number;
  tokens_burned: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_requests: number;
  failed_requests: number;
  error_rate: number;
  last_error: string | null;
  blockers: string[];
  updated_at: string;
}

export interface ProjectsResponse {
  projects: ProjectSummary[];
}

export interface CreateProjectRequest {
  name: string;
  topic: string;
  goal: string;
  constraints?: string;
  seed_questions?: string[];
  max_cycles?: number;
}

export interface SearchHit {
  cycle: number;
  query: string;
  provider: string;
  url: string;
  title: string;
  timestamp: string;
}

export interface KnowledgeEntry {
  id: string;
  title: string;
  body: string;
  timestamp?: string;
  urls: string[];
  meta: Record<string, string>;
}

export interface ProjectTelemetry {
  status: ProjectStatus;
  current_cycle: number;
  current_stage: string;
  elapsed_seconds: number;
  tokens_burned: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_requests: number;
  failed_requests: number;
  error_rate: number;
  last_error: string | null;
}

export interface LivingFiles {
  beliefs: string;
  tensions: string;
  analogies: string;
  dead_ends: string;
  discoveries: string;
  report: string;
}

export interface ProjectDetail extends ProjectSummary {
  goal: string;
  constraints: string;
  seed_questions: string[];
  max_cycles?: number | null;
  created_at?: string | null;
  telemetry: ProjectTelemetry;
  searches: SearchHit[];
  beliefs: KnowledgeEntry[];
  tensions: KnowledgeEntry[];
  analogies: KnowledgeEntry[];
  dead_ends: KnowledgeEntry[];
  discoveries: KnowledgeEntry[];
  report: string;
  living?: LivingFiles;
}

export type DaemonSource = "bundled" | "external" | "path" | "python" | "none" | string;

export interface DaemonStatus {
  running: boolean;
  owned?: boolean;
  spawned_by_app: boolean;
  starting?: boolean;
  source?: DaemonSource;
  version?: string | null;
  binary: string | null;
  message: string;
}

export interface DaemonLogs {
  lines: string[];
}

export const ESCALATION_STATUSES = ["pending", "approved", "denied"] as const;

export type EscalationStatus = (typeof ESCALATION_STATUSES)[number];

export type EscalationDecision = "approve" | "deny";

export interface Escalation {
  id: string;
  project_id: string | null;
  action: string;
  caller: string;
  reason: string;
  status: EscalationStatus;
  created_at: string;
  payload?: Record<string, unknown>;
  resolved_at?: string | null;
  decision?: EscalationDecision | null;
}

export interface EscalationsResponse {
  escalations: Escalation[];
}

export const EXPERIMENT_STATUSES = [
  "frontier",
  "passed",
  "falsified",
  "error",
  "timeout",
  "blocked_approval",
] as const;

export type ExperimentStatus = (typeof EXPERIMENT_STATUSES)[number];

export interface ExperimentRun {
  run_id: string;
  spec_id: string;
  hypothesis: string;
  status: ExperimentStatus;
  git_sha: string;
  started_at: string;
  ended_at: string;
  wall_sec: number;
  cpu_sec: number;
  exit_code: number | null;
  baseline_metrics: Record<string, number>;
  candidate_metrics: Record<string, number>;
  is_frontier: boolean;
  verdict_reason: string;
  hardware_meta: Record<string, unknown>;
  artifact_dir: string;
}

export interface ExperimentSummaryCounts {
  total: number;
  frontier: number;
  passed: number;
  falsified: number;
  blocked: number;
  error: number;
  timeout: number;
}

export interface ExperimentsResponse {
  runs: ExperimentRun[];
  frontier: ExperimentRun[];
  summary: ExperimentSummaryCounts;
}

export interface ExperimentSpecInput {
  id: string;
  hypothesis: string;
  target_dir: string;
  baseline_cmd: string;
  candidate_cmd: string;
  metrics: Array<{ name: string; direction: "higher" | "lower"; threshold?: number | null }>;
  timeout_sec?: number;
  max_memory_mb?: number;
  seed?: number;
}

export interface ResolveEscalationRequest {
  decision: EscalationDecision;
}

export const KEY_PROVIDERS = [
  {
    id: "gemini",
    label: "Gemini",
    hint: "Comma-separated keys rotate automatically. Required to run cycles.",
  },
  {
    id: "openai_compat",
    label: "OpenAI-compatible",
    hint: "Fallback keys for OpenAI, OpenRouter, Groq, or any compatible endpoint.",
  },
  {
    id: "context_dev",
    label: "Context.dev",
    hint: "Optional grounded web search. arXiv and open-web search still work without it.",
  },
] as const;

export type KeyProviderId = (typeof KEY_PROVIDERS)[number]["id"];
