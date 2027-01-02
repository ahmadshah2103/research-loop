#!/usr/bin/env node
/**
 * Tiny local stand-in for the research-loop HTTP API.
 * Used to exercise the desktop client without the Python daemon.
 */
import http from "node:http";

const HOST = "127.0.0.1";
const PORT = 8765;

const keys = {
  providers: [
    { provider: "gemini", configured: false, key_count: 0, masked_preview: null },
    { provider: "openai_compat", configured: false, key_count: 0, masked_preview: null },
    { provider: "context_dev", configured: false, key_count: 0, masked_preview: null },
  ],
};

function isoMinutesAgo(minutes) {
  return new Date(Date.now() - minutes * 60_000).toISOString();
}

function summary(project) {
  const {
    searches,
    beliefs,
    tensions,
    analogies,
    dead_ends,
    discoveries,
    report,
    goal,
    constraints,
    seed_questions,
    telemetry,
    ...rest
  } = project;
  return rest;
}

function makeProject(input) {
  const id = `p_${Date.now().toString(36)}`;
  const now = new Date().toISOString();
  return {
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
    goal: input.goal ?? "",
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
}

const projects = new Map([
  [
    "filtered-ann",
    {
      id: "filtered-ann",
      name: "Filtered ANN Search",
      topic: "Predicate- and permission-filtered approximate nearest neighbor search",
      status: "running",
      current_cycle: 7,
      current_stage: "falsify",
      elapsed_seconds: 18420,
      tokens_burned: 184220,
      prompt_tokens: 141880,
      completion_tokens: 42340,
      total_requests: 96,
      failed_requests: 3,
      error_rate: 0.031,
      last_error: null,
      blockers: [],
      updated_at: isoMinutesAgo(1),
      goal: "Find mechanisms that keep recall stable when filters are selective, including ACL and grant expiry.",
      constraints: "No large local GPU. Prefer methods that can be checked against published HNSW / IVF / DiskANN results.",
      seed_questions: [
        "Where does filtered HNSW recall collapse as selectivity drops?",
        "How do ACORN and Filtered-DiskANN handle predicate evaluation during the walk?",
      ],
      telemetry: {
        status: "running",
        current_cycle: 7,
        current_stage: "falsify",
        elapsed_seconds: 18420,
        tokens_burned: 184220,
        prompt_tokens: 141880,
        completion_tokens: 42340,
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
      ],
      beliefs: [
        {
          id: "b1",
          title: "Selectivity cliffs are a planner problem, not only an index problem",
          body: "When a filter matches a tiny fraction of vectors, graph walks that ignore the predicate waste hops.",
          timestamp: isoMinutesAgo(40),
          urls: ["https://arxiv.org/abs/2403.04871"],
        },
      ],
      tensions: [],
      analogies: [],
      dead_ends: [],
      discoveries: [],
      report: "# Filtered ANN interim report\n\nCycle 7 is testing predicate-agnostic expansion under expiring grants.\n",
    },
  ],
  [
    "grant-expiry",
    {
      id: "grant-expiry",
      name: "Grant expiry in vector search",
      topic: "Revocation and TTL for permission-filtered retrieval",
      status: "paused",
      current_cycle: 3,
      current_stage: "compress",
      elapsed_seconds: 4860,
      tokens_burned: 52110,
      prompt_tokens: 39400,
      completion_tokens: 12710,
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
        elapsed_seconds: 4860,
        tokens_burned: 52110,
        prompt_tokens: 39400,
        completion_tokens: 12710,
        total_requests: 28,
        failed_requests: 1,
        error_rate: 0.036,
        last_error: null,
      },
      searches: [],
      beliefs: [],
      tensions: [],
      analogies: [],
      dead_ends: [],
      discoveries: [],
      report: "",
    },
  ],
]);

const experiments = {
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

const escalations = [
  {
    id: "esc-1",
    project_id: null,
    action: "change_keys",
    caller: "claude-code",
    reason: "External agent asked to replace the Gemini key pool.",
    status: "pending",
    created_at: new Date().toISOString(),
  },
];

function json(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "Content-Type": "application/json",
    "Content-Length": Buffer.byteLength(payload),
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, Accept",
    "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
  });
  res.end(payload);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      const raw = Buffer.concat(chunks).toString("utf8");
      if (!raw) {
        resolve({});
        return;
      }
      try {
        resolve(JSON.parse(raw));
      } catch (error) {
        reject(error);
      }
    });
    req.on("error", reject);
  });
}

function mask(keysList) {
  const first = keysList[0] ?? "";
  if (!first) return null;
  if (first.length <= 8) return "••••";
  return `${first.slice(0, 3)}${"•".repeat(8)}${first.slice(-4)}`;
}

function summarizeExperiments(runs) {
  const frontier = runs.filter((run) => run.is_frontier || run.status === "frontier");
  return {
    runs,
    frontier,
    summary: {
      total: runs.length,
      frontier: frontier.length,
      falsified: runs.filter((run) => run.status === "falsified").length,
      blocked: runs.filter((run) => run.status === "blocked_approval").length,
    },
  };
}

const server = http.createServer(async (req, res) => {
  if (req.method === "OPTIONS") {
    json(res, 204, {});
    return;
  }
  const url = new URL(req.url ?? "/", `http://${HOST}:${PORT}`);
  try {
    if (req.method === "GET" && (url.pathname === "/health" || url.pathname === "/api/v1/health")) {
      json(res, 200, { status: "ok", daemon: true, version: "0.10.0" });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/v1/doctor") {
      json(res, 200, { ok: true, checks: [] });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/v1/keys") {
      json(res, 200, keys);
      return;
    }
    if (req.method === "PUT" && url.pathname === "/api/v1/keys") {
      const body = await readBody(req);
      const provider = String(body.provider ?? "");
      const apiKeys = Array.isArray(body.api_keys) ? body.api_keys.map(String) : [];
      keys.providers = keys.providers.map((row) =>
        row.provider === provider
          ? {
              provider,
              configured: apiKeys.length > 0,
              key_count: apiKeys.length,
              masked_preview: mask(apiKeys),
            }
          : row,
      );
      json(res, 200, keys);
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/v1/keys/validate") {
      const body = await readBody(req);
      const apiKeys = Array.isArray(body.api_keys) ? body.api_keys.map(String) : [];
      json(res, 200, {
        ok: apiKeys.length > 0,
        provider: String(body.provider ?? ""),
        checked: apiKeys.length,
        error: apiKeys.length > 0 ? null : "No keys provided.",
        results: [],
      });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/v1/escalations") {
      json(res, 200, { escalations });
      return;
    }
    const resolve = url.pathname.match(/^\/api\/v1\/escalations\/([^/]+)\/resolve$/);
    if (req.method === "POST" && resolve) {
      const body = await readBody(req);
      const item = escalations.find((entry) => entry.id === decodeURIComponent(resolve[1]));
      if (!item) {
        json(res, 404, { error: "not found" });
        return;
      }
      item.status = body.decision === "approve" ? "approved" : "denied";
      json(res, 200, item);
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/v1/projects") {
      json(res, 200, { projects: [...projects.values()].map(summary) });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/v1/projects") {
      const body = await readBody(req);
      const project = makeProject(body);
      projects.set(project.id, project);
      json(res, 200, project);
      return;
    }
    const experimentsMatch = url.pathname.match(/^\/api\/v1\/projects\/([^/]+)\/experiments(?:\/run)?$/);
    if (experimentsMatch) {
      const projectId = decodeURIComponent(experimentsMatch[1]);
      if (!projects.has(projectId)) {
        json(res, 404, { error: "not found" });
        return;
      }
      if (req.method === "GET") {
        json(res, 200, summarizeExperiments(experiments[projectId] ?? []));
        return;
      }
      if (req.method === "POST") {
        const spec = await readBody(req);
        const run = {
          run_id: `run_mock_${Date.now().toString(36)}`,
          spec_id: String(spec.id ?? "exp"),
          hypothesis: String(spec.hypothesis ?? ""),
          status: "frontier",
          git_sha: "mock",
          started_at: new Date().toISOString(),
          ended_at: new Date().toISOString(),
          wall_sec: 0.4,
          cpu_sec: 0.3,
          exit_code: 0,
          baseline_metrics: { score: 0.5 },
          candidate_metrics: { score: 0.8 },
          is_frontier: true,
          verdict_reason: "Mock daemon records a synthetic frontier win.",
          hardware_meta: { mock: true },
          artifact_dir: "",
        };
        experiments[projectId] = [...(experiments[projectId] ?? []), run];
        json(res, 200, summarizeExperiments(experiments[projectId]));
        return;
      }
    }
    const detail = url.pathname.match(/^\/api\/v1\/projects\/([^/]+)$/);
    if (req.method === "GET" && detail) {
      const project = projects.get(decodeURIComponent(detail[1]));
      if (!project) {
        json(res, 404, { error: "not found" });
        return;
      }
      json(res, 200, project);
      return;
    }
    const action = url.pathname.match(/^\/api\/v1\/projects\/([^/]+)\/(start|stop|continue)$/);
    if (req.method === "POST" && action) {
      const project = projects.get(decodeURIComponent(action[1]));
      if (!project) {
        json(res, 404, { error: "not found" });
        return;
      }
      if (action[2] === "stop") {
        project.status = "stopped";
        project.current_stage = "idle";
      } else {
        project.status = "running";
        project.current_stage = action[2] === "continue" ? "explore" : "target";
      }
      project.telemetry.status = project.status;
      project.telemetry.current_stage = project.current_stage;
      project.updated_at = new Date().toISOString();
      json(res, 200, project);
      return;
    }
    json(res, 404, { error: "not found" });
  } catch (error) {
    json(res, 400, { error: error instanceof Error ? error.message : "bad request" });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`mock research-loop daemon on http://${HOST}:${PORT}`);
});
