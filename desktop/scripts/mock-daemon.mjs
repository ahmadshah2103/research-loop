#!/usr/bin/env node
/**
 * Tiny local stand-in for the v0.5 research-loop HTTP API.
 * Used to exercise the desktop client before the backend PR lands.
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

const projects = new Map();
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

function summary(project) {
  const { searches, beliefs, tensions, analogies, dead_ends, discoveries, report, goal, constraints, seed_questions, telemetry, ...rest } = project;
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

const server = http.createServer(async (req, res) => {
  if (req.method === "OPTIONS") {
    json(res, 204, {});
    return;
  }
  const url = new URL(req.url ?? "/", `http://${HOST}:${PORT}`);
  try {
    if (req.method === "GET" && url.pathname === "/api/v1/health") {
      json(res, 200, { status: "ok", daemon: true });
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
