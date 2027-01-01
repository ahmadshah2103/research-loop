/** @vitest-environment jsdom */

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ProjectSummary } from "../api/types";
import { HomeView } from "./HomeView";

afterEach(() => {
  cleanup();
});

const PROJECT: ProjectSummary = {
  id: "filtered-ann",
  name: "Filtered ANN Search",
  topic: "Predicate-filtered nearest neighbor search",
  status: "paused",
  current_cycle: 3,
  current_stage: "search",
  elapsed_seconds: 90,
  tokens_burned: 1200,
  prompt_tokens: 800,
  completion_tokens: 400,
  total_requests: 10,
  failed_requests: 0,
  error_rate: 0,
  last_error: null,
  blockers: [],
  updated_at: "2027-01-01T00:00:00.000Z",
};

function renderHome(onOpen = vi.fn()) {
  render(
    <HomeView
      projects={[PROJECT]}
      escalations={[]}
      busyAction={null}
      hasLlmKey
      preview
      onOpen={onOpen}
      onStart={() => undefined}
      onStop={() => undefined}
      onContinue={() => undefined}
      onResolveEscalation={() => undefined}
    />,
  );
  return onOpen;
}

describe("HomeView project rows", () => {
  it("exposes each project name as a keyboard-focusable button", () => {
    renderHome();
    const openButton = screen.getByRole("button", { name: /Filtered ANN Search/i });
    expect(openButton.tagName).toBe("BUTTON");
    openButton.focus();
    expect(document.activeElement).toBe(openButton);
  });

  it("opens a project with Enter or Space", async () => {
    const user = userEvent.setup();
    const onOpen = renderHome();
    const openButton = screen.getByRole("button", { name: /Filtered ANN Search/i });

    openButton.focus();
    await user.keyboard("{Enter}");
    expect(onOpen).toHaveBeenCalledWith("filtered-ann");

    onOpen.mockClear();
    openButton.focus();
    await user.keyboard(" ");
    expect(onOpen).toHaveBeenCalledWith("filtered-ann");
  });
});
