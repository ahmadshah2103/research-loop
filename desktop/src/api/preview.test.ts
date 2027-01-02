import { afterEach, describe, expect, it } from "vitest";
import { PreviewClient } from "./client";
import { previewStore } from "./preview";

afterEach(() => {
  previewStore.reset();
});

describe("fresh preview store", () => {
  it("starts with zero projects and no fake metrics", async () => {
    const client = new PreviewClient();
    await expect(client.listProjects()).resolves.toEqual([]);
    const keys = await client.listKeys();
    expect(keys.providers.every((provider) => !provider.configured)).toBe(true);
  });

  it("does not increment tokens when a start is attempted without a live engine", async () => {
    const client = new PreviewClient();
    const created = await client.createProject({
      name: "Empty start",
      topic: "Topic",
      goal: "Goal",
    });
    await expect(client.startProject(created.id)).rejects.toThrow(/API key|local engine/i);
    const again = await client.getProject(created.id);
    expect(again.tokens_burned).toBe(0);
    expect(again.prompt_tokens).toBe(0);
    expect(again.elapsed_seconds).toBe(0);
    expect(again.status).toBe("stopped");
  });
});
