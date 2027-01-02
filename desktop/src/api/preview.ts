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

function emptyExperiments(): ExperimentsResponse {
  return {
    runs: [],
    frontier: [],
    summary: {
      total: 0,
      frontier: 0,
      passed: 0,
      falsified: 0,
      blocked: 0,
      error: 0,
      timeout: 0,
    },
  };
}

const EMPTY_KEYS: KeysResponse = {
  providers: [
    { provider: "gemini", configured: false, key_count: 0, masked_preview: null },
    { provider: "openai_compat", configured: false, key_count: 0, masked_preview: null },
    { provider: "context_dev", configured: false, key_count: 0, masked_preview: null },
  ],
};

/**
 * In-memory store for an explicit UI preview. It never seeds sample projects,
 * never pretends keys are configured, and never ticks tokens or elapsed time.
 */
export class PreviewStore {
  private projects: ProjectDetail[] = [];
  private experiments: Record<string, ExperimentRun[]> = {};
  private escalations: Escalation[] = [];
  private keys: KeysResponse = structuredClone(EMPTY_KEYS);

  listProjects(): ProjectSummary[] {
    return this.projects.map(summaryOf);
  }

  getProject(id: string): ProjectDetail {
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
    return this.refuseLiveRun(id);
  }

  stop(id: string): ProjectDetail {
    return this.setStatus(id, "stopped", "idle");
  }

  continueProject(id: string): ProjectDetail {
    return this.refuseLiveRun(id);
  }

  getKeys(): KeysResponse {
    return structuredClone(this.keys);
  }

  listEscalations(): Escalation[] {
    return structuredClone(this.escalations);
  }

  listExperiments(projectId: string): ExperimentsResponse {
    const runs = this.experiments[projectId] ?? [];
    if (runs.length === 0) {
      return emptyExperiments();
    }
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

  runExperiment(projectId: string, _spec: ExperimentSpecInput): ExperimentsResponse {
    const project = this.projects.find((item) => item.id === projectId);
    if (!project) {
      throw new Error(`Unknown project ${projectId}`);
    }
    throw new Error("Preview mode cannot run experiments. Connect the local engine first.");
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

  reset(): void {
    this.projects = [];
    this.experiments = {};
    this.escalations = [];
    this.keys = structuredClone(EMPTY_KEYS);
  }

  private refuseLiveRun(id: string): ProjectDetail {
    const project = this.projects.find((item) => item.id === id);
    if (!project) {
      throw new Error(`Unknown project ${id}`);
    }
    throw new Error("Preview mode cannot start a live run. Connect the local engine and add an API key.");
  }

  private setStatus(id: string, status: ProjectDetail["status"], stage: string): ProjectDetail {
    const project = this.projects.find((item) => item.id === id);
    if (!project) {
      throw new Error(`Unknown project ${id}`);
    }
    project.status = status;
    project.current_stage = stage;
    project.telemetry.status = status;
    project.telemetry.current_stage = stage;
    project.updated_at = new Date().toISOString();
    return structuredClone(project);
  }
}

export const previewStore = new PreviewStore();
