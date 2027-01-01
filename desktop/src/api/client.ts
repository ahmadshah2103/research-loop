import { previewStore } from "./preview";
import {
  normalizeEscalation,
  normalizeEscalations,
  normalizeExperiments,
  normalizeHealth,
  normalizeKeys,
  normalizeProjectDetail,
  normalizeProjects,
} from "./normalize";
import type {
  ConnectionMode,
  CreateProjectRequest,
  DoctorReport,
  Escalation,
  EscalationDecision,
  ExperimentSpecInput,
  ExperimentsResponse,
  HealthResponse,
  KeyValidationResult,
  KeysResponse,
  ProjectDetail,
  ProjectSummary,
  SaveKeysRequest,
} from "./types";

export const API_BASE = "http://127.0.0.1:8765/api/v1";
const REQUEST_TIMEOUT_MS = 8_000;
const EXPERIMENT_TIMEOUT_MS = 300_000;

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export interface ResearchLoopApi {
  health(): Promise<HealthResponse>;
  listKeys(): Promise<KeysResponse>;
  saveKeys(input: SaveKeysRequest): Promise<KeysResponse>;
  validateKeys(input: SaveKeysRequest): Promise<KeyValidationResult>;
  doctor(): Promise<DoctorReport>;
  listProjects(): Promise<ProjectSummary[]>;
  createProject(input: CreateProjectRequest): Promise<ProjectDetail>;
  getProject(id: string): Promise<ProjectDetail>;
  startProject(id: string): Promise<ProjectDetail>;
  stopProject(id: string): Promise<ProjectDetail>;
  continueProject(id: string): Promise<ProjectDetail>;
  listEscalations(): Promise<Escalation[]>;
  resolveEscalation(id: string, decision: EscalationDecision): Promise<Escalation | null>;
  listExperiments(projectId: string): Promise<ExperimentsResponse>;
  runExperiment(projectId: string, spec: ExperimentSpecInput): Promise<ExperimentsResponse>;
}

async function parseBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) {
    return {};
  }
  try {
    return JSON.parse(text) as unknown;
  } catch {
    throw new ApiError("Daemon returned a non-JSON response.", response.status);
  }
}

function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object") {
    const record = body as Record<string, unknown>;
    for (const key of ["detail", "error", "message"]) {
      if (typeof record[key] === "string" && record[key]) {
        return record[key];
      }
    }
  }
  return fallback;
}

export async function requestJson(
  path: string,
  init: RequestInit = {},
  fetchImpl: typeof fetch = fetch,
  timeoutMs = REQUEST_TIMEOUT_MS,
): Promise<unknown> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const headers = new Headers(init.headers);
    headers.set("Accept", "application/json");
    if (init.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const response = await fetchImpl(`${API_BASE}${path}`, {
      ...init,
      headers,
      signal: controller.signal,
    });
    const body = await parseBody(response);
    if (!response.ok) {
      throw new ApiError(errorMessage(body, `Request failed (${response.status})`), response.status);
    }
    return body;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("The local daemon timed out.", 0);
    }
    throw new ApiError("Cannot reach the local research-loop daemon.", 0);
  } finally {
    clearTimeout(timer);
  }
}

export class LiveClient implements ResearchLoopApi {
  constructor(private readonly fetchImpl: typeof fetch = fetch) {}

  async health(): Promise<HealthResponse> {
    return normalizeHealth(await requestJson("/health", {}, this.fetchImpl));
  }

  async listKeys(): Promise<KeysResponse> {
    return normalizeKeys(await requestJson("/keys", {}, this.fetchImpl));
  }

  async saveKeys(input: SaveKeysRequest): Promise<KeysResponse> {
    return normalizeKeys(
      await requestJson(
        "/keys",
        { method: "PUT", body: JSON.stringify({ provider: input.provider, api_keys: input.api_keys }) },
        this.fetchImpl,
      ),
    );
  }

  async validateKeys(input: SaveKeysRequest): Promise<KeyValidationResult> {
    const body = (await requestJson(
      "/keys/validate",
      { method: "POST", body: JSON.stringify({ provider: input.provider, api_keys: input.api_keys }) },
      this.fetchImpl,
    )) as Record<string, unknown>;
    return {
      ok: Boolean(body.ok),
      provider: typeof body.provider === "string" ? body.provider : input.provider,
      checked: typeof body.checked === "number" ? body.checked : input.api_keys.length,
      error: typeof body.error === "string" ? body.error : null,
      results: Array.isArray(body.results) ? (body.results as KeyValidationResult["results"]) : [],
    };
  }

  async doctor(): Promise<DoctorReport> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    try {
      const response = await this.fetchImpl("http://127.0.0.1:8765/api/v1/doctor", {
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      const body = (await parseBody(response)) as Record<string, unknown>;
      if (!response.ok) {
        throw new ApiError(errorMessage(body, `Doctor failed (${response.status})`), response.status);
      }
      return {
        ok: Boolean(body.ok),
        checks: Array.isArray(body.checks) ? (body.checks as DoctorReport["checks"]) : [],
      };
    } catch (error) {
      if (error instanceof ApiError) {
        throw error;
      }
      throw new ApiError("Cannot reach the local research-loop daemon.", 0);
    } finally {
      clearTimeout(timer);
    }
  }

  async listProjects(): Promise<ProjectSummary[]> {
    return normalizeProjects(await requestJson("/projects", {}, this.fetchImpl));
  }

  async createProject(input: CreateProjectRequest): Promise<ProjectDetail> {
    const body = await requestJson(
      "/projects",
      { method: "POST", body: JSON.stringify(input) },
      this.fetchImpl,
    );
    const detail = normalizeProjectDetail(body);
    if (detail.id) {
      return detail;
    }
    const record = body && typeof body === "object" ? (body as Record<string, unknown>) : {};
    const id = typeof record.id === "string" ? record.id : "";
    if (!id) {
      throw new ApiError("Daemon created a project without an id.", 500);
    }
    return this.getProject(id);
  }

  async getProject(id: string): Promise<ProjectDetail> {
    return normalizeProjectDetail(await requestJson(`/projects/${encodeURIComponent(id)}`, {}, this.fetchImpl));
  }

  async startProject(id: string): Promise<ProjectDetail> {
    await requestJson(`/projects/${encodeURIComponent(id)}/start`, { method: "POST" }, this.fetchImpl);
    return this.getProject(id);
  }

  async stopProject(id: string): Promise<ProjectDetail> {
    await requestJson(`/projects/${encodeURIComponent(id)}/stop`, { method: "POST" }, this.fetchImpl);
    return this.getProject(id);
  }

  async continueProject(id: string): Promise<ProjectDetail> {
    await requestJson(`/projects/${encodeURIComponent(id)}/continue`, { method: "POST" }, this.fetchImpl);
    return this.getProject(id);
  }

  async listEscalations(): Promise<Escalation[]> {
    try {
      return normalizeEscalations(await requestJson("/escalations", {}, this.fetchImpl));
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        return [];
      }
      throw error;
    }
  }

  async resolveEscalation(id: string, decision: EscalationDecision): Promise<Escalation | null> {
    const body = await requestJson(
      `/escalations/${encodeURIComponent(id)}/resolve`,
      { method: "POST", body: JSON.stringify({ decision }) },
      this.fetchImpl,
    );
    const direct = normalizeEscalation(body);
    if (direct) {
      return direct;
    }
    if (body && typeof body === "object" && "escalation" in body) {
      return normalizeEscalation((body as { escalation: unknown }).escalation);
    }
    return null;
  }

  async listExperiments(projectId: string): Promise<ExperimentsResponse> {
    return normalizeExperiments(
      await requestJson(`/projects/${encodeURIComponent(projectId)}/experiments`, {}, this.fetchImpl),
    );
  }

  async runExperiment(projectId: string, spec: ExperimentSpecInput): Promise<ExperimentsResponse> {
    return normalizeExperiments(
      await requestJson(
        `/projects/${encodeURIComponent(projectId)}/experiments/run`,
        { method: "POST", body: JSON.stringify(spec) },
        this.fetchImpl,
        EXPERIMENT_TIMEOUT_MS,
      ),
    );
  }
}

export class PreviewClient implements ResearchLoopApi {
  async health(): Promise<HealthResponse> {
    return { status: "preview", daemon: false };
  }

  async listKeys(): Promise<KeysResponse> {
    return previewStore.getKeys();
  }

  async saveKeys(input: SaveKeysRequest): Promise<KeysResponse> {
    return previewStore.saveKeys(input);
  }

  async validateKeys(input: SaveKeysRequest): Promise<KeyValidationResult> {
    const cleaned = input.api_keys.map((key) => key.trim()).filter(Boolean);
    return {
      ok: cleaned.length > 0,
      provider: input.provider,
      checked: cleaned.length,
      error: cleaned.length ? null : "Paste at least one key.",
      results: cleaned.map(() => ({ ok: true, detail: "Preview mode skips live key checks." })),
    };
  }

  async doctor(): Promise<DoctorReport> {
    return { ok: true, checks: [{ name: "preview", status: "ok", detail: "Preview mode" }] };
  }

  async listProjects(): Promise<ProjectSummary[]> {
    return previewStore.listProjects();
  }

  async createProject(input: CreateProjectRequest): Promise<ProjectDetail> {
    return previewStore.createProject(input);
  }

  async getProject(id: string): Promise<ProjectDetail> {
    return previewStore.getProject(id);
  }

  async startProject(id: string): Promise<ProjectDetail> {
    return previewStore.start(id);
  }

  async stopProject(id: string): Promise<ProjectDetail> {
    return previewStore.stop(id);
  }

  async continueProject(id: string): Promise<ProjectDetail> {
    return previewStore.continueProject(id);
  }

  async listEscalations(): Promise<Escalation[]> {
    return previewStore.listEscalations();
  }

  async resolveEscalation(id: string, decision: EscalationDecision): Promise<Escalation | null> {
    return previewStore.resolveEscalation(id, decision);
  }

  async listExperiments(projectId: string): Promise<ExperimentsResponse> {
    return previewStore.listExperiments(projectId);
  }

  async runExperiment(projectId: string, spec: ExperimentSpecInput): Promise<ExperimentsResponse> {
    return previewStore.runExperiment(projectId, spec);
  }
}

export function createClient(mode: ConnectionMode): ResearchLoopApi {
  return mode === "preview" ? new PreviewClient() : new LiveClient();
}

export async function probeLiveDaemon(fetchImpl: typeof fetch = fetch): Promise<boolean> {
  try {
    const health = await new LiveClient(fetchImpl).health();
    return health.status !== "error";
  } catch {
    return false;
  }
}
