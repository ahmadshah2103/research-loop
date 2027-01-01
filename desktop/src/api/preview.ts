import type {
  CreateProjectRequest,
  Escalation,
  EscalationDecision,
  ExperimentRun,
  ExperimentSpecInput,
  ExperimentsResponse,
  KeysResponse,
  ProjectDetail,
  ProjectSummary,
  SaveKeysRequest,
} from "./types";

function isoMinutesAgo(minutes: number): string {
  return new Date(Date.now() - minutes * 60_000).toISOString();
}

function summaryOf(project: ProjectDetail): ProjectSummary {
  return {
    id: project.id,
    name: project.name,
    topic: project.topic,
    status: project.status,
    current_cycle: project.current_cycle,
    current_stage: project.current_stage,
    elapsed_seconds: project.elapsed_seconds,
    tokens_burned: project.tokens_burned,
    prompt_tokens: project.prompt_tokens,
    completion_tokens: project.completion_tokens,
    total_requests: project.total_requests,
    failed_requests: project.failed_requests,
    error_rate: project.error_rate,
    last_error: project.last_error,
    blockers: project.blockers,
    updated_at: project.updated_at,
  };
}

function cloneProjects(source: ProjectDetail[]): ProjectDetail[] {
  return source.map((project) => structuredClone(project));
}

const SEED: ProjectDetail[] = [
  {
    id: "filtered-ann",
    name: "Filtered ANN Search",
    topic: "Predicate- and permission-filtered approximate nearest neighbor search",
    status: "running",
    current_cycle: 7,
    current_stage: "falsify",
    elapsed_seconds: 18_420,
    tokens_burned: 184_220,
    prompt_tokens: 141_880,
    completion_tokens: 42_340,
    total_requests: 96,
    failed_requests: 3,
    error_rate: 0.031,
    last_error: null,
    blockers: [],
    updated_at: isoMinutesAgo(1),
    goal: "Find mechanisms that keep recall stable when filters are selective, including ACL and grant expiry.",
    constraints:
      "No large local GPU. Prefer methods that can be checked against published HNSW / IVF / DiskANN results.",
    seed_questions: [
      "Where does filtered HNSW recall collapse as selectivity drops?",
      "How do ACORN and Filtered-DiskANN handle predicate evaluation during the walk?",
    ],
    telemetry: {
      status: "running",
      current_cycle: 7,
      current_stage: "falsify",
      elapsed_seconds: 18_420,
      tokens_burned: 184_220,
      prompt_tokens: 141_880,
      completion_tokens: 42_340,
      total_requests: 96,
      failed_requests: 3,
      error_rate: 0.031,
      last_error: null,
    },
    searches: [
      {
        cycle: 7,
        query: "ACORN filtered HNSW predicate selectivity recall",
        provider: "arxiv",
        url: "https://arxiv.org/abs/2403.04871",
        title: "ACORN: Performant and Predicate-Agnostic Search Over Vector Embeddings",
        timestamp: isoMinutesAgo(4),
      },
      {
        cycle: 7,
        query: "Filtered-DiskANN streaming filters",
        provider: "openalex",
        url: "https://arxiv.org/abs/2205.00970",
        title: "Filtered-DiskANN: Graph Algorithms for Approximate Nearest Neighbor Search with Filters",
        timestamp: isoMinutesAgo(11),
      },
      {
        cycle: 6,
        query: "pgvector iterative scan filtered search",
        provider: "open_web",
        url: "https://github.com/pgvector/pgvector",
        title: "pgvector: Open-source vector similarity search for Postgres",
        timestamp: isoMinutesAgo(48),
      },
    ],
    beliefs: [
      {
        id: "b1",
        title: "Selectivity cliffs are a planner problem, not only an index problem",
        body: "When a filter matches a tiny fraction of vectors, graph walks that ignore the predicate waste hops. Hybrid planners that switch strategy below a selectivity threshold keep recall more stable. See https://arxiv.org/abs/2403.04871.",
        timestamp: isoMinutesAgo(40),
        urls: ["https://arxiv.org/abs/2403.04871"],
        meta: { cycle: "6" },
      },
    ],
    tensions: [
      {
        id: "t1",
        title: "Shared index vs per-tenant index",
        body: "A global index is cheap and can leak or collapse under ACL filters. Per-grant indexes preserve isolation but explode memory.",
        timestamp: isoMinutesAgo(70),
        urls: [],
        meta: {},
      },
    ],
    analogies: [
      {
        id: "a1",
        title: "Query planners in relational databases",
        body: "SQL engines already switch between index scans and sequential scans when selectivity changes. Filtered ANN may need the same kind of cost model.",
        timestamp: isoMinutesAgo(90),
        urls: [],
        meta: {},
      },
    ],
    dead_ends: [
      {
        id: "d1",
        title: "Post-filtering a large unfiltered candidate list",
        body: "Retrieving thousands of neighbors and then applying the predicate looks simple, but recall collapses once the filter is selective.",
        timestamp: isoMinutesAgo(120),
        urls: [],
        meta: {},
      },
    ],
    discoveries: [
      {
        id: "v1",
        title: "Predicate-agnostic expansion can delay the selectivity cliff",
        body: "ACORN-style two-hop expansion keeps more valid neighbors in play when the predicate is only known at query time.",
        timestamp: isoMinutesAgo(35),
        urls: ["https://arxiv.org/abs/2403.04871"],
        meta: {},
      },
    ],
    report:
      "# Filtered ANN interim report\n\nCycle 7 is testing whether predicate-agnostic expansion still holds when grants expire between index time and query time.\n\n- Grounded sources so far include ACORN and Filtered-DiskANN.\n- Open tension: shared index vs per-tenant isolation.\n",
  },
  {
    id: "grant-expiry",
    name: "Grant expiry in vector search",
    topic: "Revocation and TTL for permission-filtered retrieval",
    status: "paused",
    current_cycle: 3,
    current_stage: "compress",
    elapsed_seconds: 4_860,
    tokens_burned: 52_110,
    prompt_tokens: 39_400,
    completion_tokens: 12_710,
    total_requests: 28,
    failed_requests: 1,
    error_rate: 0.036,
    last_error: null,
    blockers: ["Paused after quota sleep; waiting for Gemini refill."],
    updated_at: isoMinutesAgo(18),
    goal: "Determine how cached allow-lists should be invalidated when a grant expires.",
    constraints: "Stay within published systems; no production tenant data.",
    seed_questions: ["What snapshot should a filtered walk use when grants change mid-query?"],
    telemetry: {
      status: "paused",
      current_cycle: 3,
      current_stage: "compress",
      elapsed_seconds: 4_860,
      tokens_burned: 52_110,
      prompt_tokens: 39_400,
      completion_tokens: 12_710,
      total_requests: 28,
      failed_requests: 1,
      error_rate: 0.036,
      last_error: null,
    },
    searches: [
      {
        cycle: 3,
        query: "vector database ACL filter consistency snapshot",
        provider: "context_dev",
        url: "https://qdrant.tech/documentation/concepts/filtering/",
        title: "Qdrant filtering overview",
        timestamp: isoMinutesAgo(22),
      },
    ],
    beliefs: [
      {
        id: "b2",
        title: "Allow-lists need a snapshot timestamp",
        body: "If membership is cached without a version, a revoked grant can still surface a neighbor.",
        timestamp: isoMinutesAgo(30),
        urls: ["https://qdrant.tech/documentation/concepts/filtering/"],
        meta: {},
      },
    ],
    tensions: [],
    analogies: [],
    dead_ends: [],
    discoveries: [],
    report: "# Grant expiry notes\n\nPaused during compression after a quota window.\n",
  },
  {
    id: "caps-repro",
    name: "CAPS mechanism check",
    topic: "Reproduce CAPS claims for constrained ANN",
    status: "errored",
    current_cycle: 2,
    current_stage: "explore",
    elapsed_seconds: 1_540,
    tokens_burned: 21_004,
    prompt_tokens: 16_220,
    completion_tokens: 4_784,
    total_requests: 19,
    failed_requests: 6,
    error_rate: 0.316,
    last_error: "Gemini HTTP 429 on every key in the pool.",
    blockers: [
      "All Gemini keys are cooling down.",
      "OpenAI-compatible fallback is not configured.",
    ],
    updated_at: isoMinutesAgo(6),
    goal: "Check whether CAPS still wins when the constraint is a permission bitmap.",
    constraints: "Use only public papers and docs.",
    seed_questions: [],
    telemetry: {
      status: "errored",
      current_cycle: 2,
      current_stage: "explore",
      elapsed_seconds: 1_540,
      tokens_burned: 21_004,
      prompt_tokens: 16_220,
      completion_tokens: 4_784,
      total_requests: 19,
      failed_requests: 6,
      error_rate: 0.316,
      last_error: "Gemini HTTP 429 on every key in the pool.",
    },
    searches: [
      {
        cycle: 2,
        query: "CAPS constrained approximate nearest neighbor",
        provider: "arxiv",
        url: "https://arxiv.org/abs/2308.10856",
        title: "CAPS: A Practical Partition Index for Filtered Similarity Search",
        timestamp: isoMinutesAgo(9),
      },
    ],
    beliefs: [],
    tensions: [
      {
        id: "t2",
        title: "Partition indexes vs graph indexes under bitmap filters",
        body: "Need a falsification query that CAPS and HNSW both have to answer.",
        timestamp: isoMinutesAgo(12),
        urls: [],
        meta: {},
      },
    ],
    analogies: [],
    dead_ends: [],
    discoveries: [],
    report: "",
  },
  {
    id: "honeybee",
    name: "HoneyBee replication notes",
    topic: "Replicated vector copies under hierarchical grants",
    status: "completed",
    current_cycle: 5,
    current_stage: "compress",
    elapsed_seconds: 9_600,
    tokens_burned: 77_430,
    prompt_tokens: 58_900,
    completion_tokens: 18_530,
    total_requests: 41,
    failed_requests: 0,
    error_rate: 0,
    last_error: null,
    blockers: [],
    updated_at: isoMinutesAgo(240),
    goal: "Summarize whether replicated copies can outlive a revoked hierarchical grant.",
    constraints: "Literature review only.",
    seed_questions: ["Can a replica serve a vector after the grant is gone?"],
    telemetry: {
      status: "completed",
      current_cycle: 5,
      current_stage: "compress",
      elapsed_seconds: 9_600,
      tokens_burned: 77_430,
      prompt_tokens: 58_900,
      completion_tokens: 18_530,
      total_requests: 41,
      failed_requests: 0,
      error_rate: 0,
      last_error: null,
    },
    searches: [
      {
        cycle: 4,
        query: "HoneyBee replication vector search",
        provider: "openalex",
        url: "https://arxiv.org/abs/2205.09707",
        title: "HoneyBee: Progressive replication for scalable vector search",
        timestamp: isoMinutesAgo(260),
      },
    ],
    beliefs: [
      {
        id: "b3",
        title: "Replica freshness is part of authorization",
        body: "A replica that still serves a vector after grant revocation is an authorization bug, even if ANN recall looks fine.",
        timestamp: isoMinutesAgo(250),
        urls: [],
        meta: {},
      },
    ],
    tensions: [],
    analogies: [],
    dead_ends: [],
    discoveries: [
      {
        id: "v2",
        title: "Revocation needs a serving-path check, not only an index rebuild",
        body: "Rebuilding after every grant change is too slow. Serving-path checks close the window while a rebuild catches up.",
        timestamp: isoMinutesAgo(245),
        urls: [],
        meta: {},
      },
    ],
    report: "# HoneyBee replication notes\n\nCompleted literature pass. Serving-path grant checks remain the open engineering question.\n",
  },
];

function maskPreview(keys: string[]): string | null {
  if (keys.length === 0) {
    return null;
  }
  const first = keys[0];
  if (first.length <= 8) {
    return "••••";
  }
  return `${first.slice(0, 3)}${"•".repeat(8)}${first.slice(-4)}`;
}

const PREVIEW_EXPERIMENTS: Record<string, ExperimentRun[]> = {
  "filtered-ann": [
    {
      run_id: "run_preview_win",
      spec_id: "hnsw-filter",
      hypothesis: "Predicate-aware HNSW keeps recall above 0.90 at 1% selectivity.",
      status: "frontier",
      git_sha: "a1b2c3d4e5f6",
      started_at: isoMinutesAgo(40),
      ended_at: isoMinutesAgo(39),
      wall_sec: 12.4,
      cpu_sec: 11.1,
      exit_code: 0,
      baseline_metrics: { recall: 0.81, latency_ms: 18 },
      candidate_metrics: { recall: 0.93, latency_ms: 16 },
      is_frontier: true,
      verdict_reason: "candidate passed thresholds and is not dominated",
      hardware_meta: { cpu_count: 8 },
      artifact_dir: "experiments/runs/run_preview_win",
    },
    {
      run_id: "run_preview_dead",
      spec_id: "post-filter",
      hypothesis: "Post-filtering after an unfiltered HNSW walk is enough at 1% selectivity.",
      status: "falsified",
      git_sha: "a1b2c3d4e5f6",
      started_at: isoMinutesAgo(28),
      ended_at: isoMinutesAgo(27),
      wall_sec: 9.8,
      cpu_sec: 8.4,
      exit_code: 0,
      baseline_metrics: { recall: 0.81, latency_ms: 18 },
      candidate_metrics: { recall: 0.62, latency_ms: 14 },
      is_frontier: false,
      verdict_reason: "candidate failed metric threshold: recall=0.62 below threshold 0.9 (higher is better)",
      hardware_meta: { cpu_count: 8 },
      artifact_dir: "experiments/runs/run_preview_dead",
    },
  ],
};

function summarizeExperiments(runs: ExperimentRun[]): ExperimentsResponse {
  const frontier = runs.filter((run) => run.is_frontier || run.status === "frontier");
  return {
    runs: structuredClone(runs),
    frontier: structuredClone(frontier),
    summary: {
      total: runs.length,
      frontier: frontier.length,
      passed: runs.filter((run) => run.status === "passed").length,
      falsified: runs.filter((run) => run.status === "falsified").length,
      blocked: runs.filter((run) => run.status === "blocked_approval").length,
      error: runs.filter((run) => run.status === "error").length,
      timeout: runs.filter((run) => run.status === "timeout").length,
    },
  };
}

export class PreviewStore {
  private projects = cloneProjects(SEED);
  private experiments: Record<string, ExperimentRun[]> = structuredClone(PREVIEW_EXPERIMENTS);
  private escalations: Escalation[] = [
    {
      id: "esc-delete-caps",
      project_id: "caps-repro",
      action: "delete_project",
      caller: "claude-code",
      reason: "External agent asked to delete the CAPS mechanism check project.",
      status: "pending",
      created_at: isoMinutesAgo(3),
    },
    {
      id: "esc-rotate-keys",
      project_id: null,
      action: "change_keys",
      caller: "codex",
      reason: "External agent asked to replace the Gemini key pool.",
      status: "pending",
      created_at: isoMinutesAgo(8),
    },
  ];
  private keys: KeysResponse = {
    providers: [
      { provider: "gemini", configured: true, key_count: 2, masked_preview: "AIz••••••••9kQ2" },
      { provider: "openai_compat", configured: false, key_count: 0, masked_preview: null },
      { provider: "context_dev", configured: true, key_count: 1, masked_preview: "ctx••••••••21ab" },
    ],
  };

  listProjects(): ProjectSummary[] {
    this.tickRunning();
    return this.projects.map(summaryOf);
  }

  getProject(id: string): ProjectDetail {
    this.tickRunning();
    const project = this.projects.find((item) => item.id === id);
    if (!project) {
      throw new Error(`Unknown project ${id}`);
    }
    return structuredClone(project);
  }

  createProject(input: CreateProjectRequest): ProjectDetail {
    const id = `preview-${Date.now().toString(36)}`;
    const now = new Date().toISOString();
    const project: ProjectDetail = {
      id,
      name: input.name,
      topic: input.topic,
      status: "stopped",
      current_cycle: 0,
      current_stage: "idle",
      elapsed_seconds: 0,
      tokens_burned: 0,
      prompt_tokens: 0,
      completion_tokens: 0,
      total_requests: 0,
      failed_requests: 0,
      error_rate: 0,
      last_error: null,
      blockers: [],
      updated_at: now,
      goal: input.goal,
      constraints: input.constraints ?? "",
      seed_questions: input.seed_questions ?? [],
      telemetry: {
        status: "stopped",
        current_cycle: 0,
        current_stage: "idle",
        elapsed_seconds: 0,
        tokens_burned: 0,
        prompt_tokens: 0,
        completion_tokens: 0,
        total_requests: 0,
        failed_requests: 0,
        error_rate: 0,
        last_error: null,
      },
      searches: [],
      beliefs: [],
      tensions: [],
      analogies: [],
      dead_ends: [],
      discoveries: [],
      report: "",
    };
    this.projects = [project, ...this.projects];
    return structuredClone(project);
  }

  start(id: string): ProjectDetail {
    return this.setStatus(id, "running", "target");
  }

  stop(id: string): ProjectDetail {
    return this.setStatus(id, "stopped", "idle");
  }

  continueProject(id: string): ProjectDetail {
    return this.setStatus(id, "running", "explore");
  }

  getKeys(): KeysResponse {
    return structuredClone(this.keys);
  }

  listEscalations(): Escalation[] {
    return structuredClone(this.escalations);
  }

  listExperiments(projectId: string): ExperimentsResponse {
    return summarizeExperiments(this.experiments[projectId] ?? []);
  }

  runExperiment(projectId: string, spec: ExperimentSpecInput): ExperimentsResponse {
    const project = this.projects.find((item) => item.id === projectId);
    if (!project) {
      throw new Error(`Unknown project ${projectId}`);
    }
    const run: ExperimentRun = {
      run_id: `run_preview_${Date.now().toString(36)}`,
      spec_id: spec.id,
      hypothesis: spec.hypothesis,
      status: "frontier",
      git_sha: "preview",
      started_at: new Date().toISOString(),
      ended_at: new Date().toISOString(),
      wall_sec: 0.4,
      cpu_sec: 0.3,
      exit_code: 0,
      baseline_metrics: { score: 0.5 },
      candidate_metrics: { score: 0.8 },
      is_frontier: true,
      verdict_reason: "Preview mode records a synthetic frontier win.",
      hardware_meta: { preview: true },
      artifact_dir: "",
    };
    this.experiments[projectId] = [...(this.experiments[projectId] ?? []), run];
    return this.listExperiments(projectId);
  }

  resolveEscalation(id: string, decision: EscalationDecision): Escalation {
    const item = this.escalations.find((entry) => entry.id === id);
    if (!item) {
      throw new Error(`Unknown escalation ${id}`);
    }
    item.status = decision === "approve" ? "approved" : "denied";
    if (decision === "approve" && item.action === "delete_project" && item.project_id) {
      this.projects = this.projects.filter((project) => project.id !== item.project_id);
    }
    return structuredClone(item);
  }

  saveKeys(input: SaveKeysRequest): KeysResponse {
    const cleaned = input.api_keys.map((key) => key.trim()).filter(Boolean);
    this.keys = {
      providers: this.keys.providers.map((row) =>
        row.provider === input.provider
          ? {
              provider: row.provider,
              configured: cleaned.length > 0,
              key_count: cleaned.length,
              masked_preview: maskPreview(cleaned),
            }
          : row,
      ),
    };
    if (!this.keys.providers.some((row) => row.provider === input.provider)) {
      this.keys.providers.push({
        provider: input.provider,
        configured: cleaned.length > 0,
        key_count: cleaned.length,
        masked_preview: maskPreview(cleaned),
      });
    }
    return this.getKeys();
  }

  private setStatus(id: string, status: ProjectDetail["status"], stage: string): ProjectDetail {
    const project = this.projects.find((item) => item.id === id);
    if (!project) {
      throw new Error(`Unknown project ${id}`);
    }
    project.status = status;
    if (status === "running") {
      project.current_stage = stage;
    } else if (status === "stopped") {
      project.current_stage = "idle";
    }
    project.telemetry.status = status;
    project.telemetry.current_stage = project.current_stage;
    project.updated_at = new Date().toISOString();
    if (status === "running") {
      project.blockers = project.blockers.filter((item) => !item.toLowerCase().includes("paused"));
      project.last_error = null;
      project.telemetry.last_error = null;
    }
    return structuredClone(project);
  }

  private tickRunning(): void {
    for (const project of this.projects) {
      if (project.status !== "running") {
        continue;
      }
      project.elapsed_seconds += 2;
      project.tokens_burned += 18;
      project.prompt_tokens += 12;
      project.completion_tokens += 6;
      project.telemetry.elapsed_seconds = project.elapsed_seconds;
      project.telemetry.tokens_burned = project.tokens_burned;
      project.telemetry.prompt_tokens = project.prompt_tokens;
      project.telemetry.completion_tokens = project.completion_tokens;
      project.updated_at = new Date().toISOString();
    }
  }
}

export const previewStore = new PreviewStore();
