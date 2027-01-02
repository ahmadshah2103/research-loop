import { describe, expect, it, vi } from "vitest";
import { LiveClient, PreviewClient, requestJson } from "./client";
import { normalizeProjectDetail, normalizeProjects } from "./normalize";

describe("normalizeProjects", () => {
  it("fills defaults and maps error aliases", () => {
    const projects = normalizeProjects({
      projects: [{ id: "p1", name: "Demo", status: "failed", blockers: [{ message: "quota" }] }],
    });
    expect(projects[0]?.status).toBe("errored");
    expect(projects[0]?.blockers).toEqual(["quota"]);
    expect(projects[0]?.current_stage).toBe("idle");
  });
});

describe("normalizeProjectDetail", () => {
  it("drops unsafe search URLs and accepts nested project payloads", () => {
    const detail = normalizeProjectDetail({
      project: {
        id: "p1",
        name: "Demo",
        topic: "Topic",
        status: "running",
        searches: [{ cycle: 1, query: "q", provider: "arxiv", url: "javascript:alert(1)", title: "Nope" }],
        beliefs: "# Beliefs\n\n- A claim",
        report: { markdown: "# Report" },
      },
    });
    expect(detail.id).toBe("p1");
    expect(detail.searches[0]?.url).toBe("");
    expect(detail.beliefs.length).toBeGreaterThan(0);
    expect(detail.report).toContain("Report");
  });

  it("reads living markdown and list constraints from the Python API", () => {
    const detail = normalizeProjectDetail({
      id: "p2",
      name: "Live",
      status: "stopped",
      constraints: ["no GPU", "public papers only"],
      living: {
        beliefs: "# Beliefs\n\n- Cycle one survived",
        tensions: "",
        analogies: "",
        dead_ends: "",
        discoveries: "",
        report: "# Research dossier\n\nReady.",
      },
    });
    expect(detail.constraints).toContain("no GPU");
    expect(detail.beliefs.length).toBeGreaterThan(0);
    expect(detail.report).toContain("dossier");
  });
});

describe("LiveClient", () => {
  it("calls the v1 contract and never needs a key in the URL", async () => {
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      expect(url.startsWith("http://127.0.0.1:8765/api/v1/")).toBe(true);
      expect(url.includes("api_keys")).toBe(false);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok" }), { status: 200 });
      }
      if (url.endsWith("/keys") && init?.method === "PUT") {
        const body = JSON.parse(String(init.body)) as { api_keys: string[] };
        expect(body.api_keys).toEqual(["secret-one"]);
        return new Response(
          JSON.stringify({
            providers: [{ provider: "gemini", configured: true, key_count: 1, masked_preview: "sec••••••••-one" }],
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/projects") && (!init?.method || init.method === "GET")) {
        return new Response(JSON.stringify({ projects: [{ id: "p1", name: "Demo", status: "stopped" }] }), {
          status: 200,
        });
      }
      return new Response("not found", { status: 404 });
    }) as unknown as typeof fetch;

    const client = new LiveClient(fetchImpl);
    await expect(client.health()).resolves.toMatchObject({ status: "ok" });
    const saved = await client.saveKeys({ provider: "gemini", api_keys: ["secret-one"] });
    expect(saved.providers[0]?.masked_preview).not.toContain("secret-one");
    await expect(client.listProjects()).resolves.toHaveLength(1);
  });

  it("surfaces daemon connection failures", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("offline");
    }) as unknown as typeof fetch;
    await expect(requestJson("/health", {}, fetchImpl)).rejects.toThrow("Cannot reach the local research-loop daemon.");
  });
});

describe("escalations", () => {
  it("normalizes pending safety-queue items", async () => {
    const { normalizeEscalations } = await import("./normalize");
    const items = normalizeEscalations({
      escalations: [
        {
          id: "e1",
          project_id: "p1",
          action: "delete_project",
          caller: "claude-code",
          reason: "cleanup",
          status: "pending",
          created_at: "2027-01-01T00:00:00Z",
        },
      ],
    });
    expect(items[0]?.action).toBe("delete_project");
    expect(items[0]?.status).toBe("pending");
  });

  it("starts preview mode with no seeded escalations", async () => {
    const { previewStore } = await import("./preview");
    previewStore.reset();
    const client = new PreviewClient();
    await expect(client.listEscalations()).resolves.toEqual([]);
  });
});

describe("PreviewClient", () => {
  it("starts empty and refuses to fake a live run", async () => {
    const { previewStore } = await import("./preview");
    previewStore.reset();
    const client = new PreviewClient();
    await expect(client.listProjects()).resolves.toEqual([]);
    const created = await client.createProject({
      name: "Preview project",
      topic: "Topic",
      goal: "Goal",
    });
    expect(created.status).toBe("stopped");
    expect(created.tokens_burned).toBe(0);
    await expect(client.startProject(created.id)).rejects.toThrow(/cannot start a live run/i);
    const listed = await client.listProjects();
    expect(listed[0]?.tokens_burned).toBe(0);
    expect(listed[0]?.status).toBe("stopped");
    const stopped = await client.stopProject(created.id);
    expect(stopped.status).toBe("stopped");
    await expect(client.continueProject(created.id)).rejects.toThrow(/cannot start a live run/i);
  });
});
