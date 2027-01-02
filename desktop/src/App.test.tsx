/** @vitest-environment jsdom */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { previewStore } from "./api/preview";

afterEach(() => {
  cleanup();
  previewStore.reset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function failLiveEngine() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new TypeError("offline");
    }),
  );
}

describe("fresh install", () => {
  it("renders an empty first-run state with zero projects", async () => {
    failLiveEngine();
    render(<App />);

    await waitFor(
      () => {
        expect(screen.getByRole("heading", { name: /Connect the local engine to begin/i })).toBeTruthy();
      },
      { timeout: 4000 },
    );

    expect(screen.queryByText("Filtered ANN Search")).toBeNull();
    expect(screen.queryByText("Grant expiry in vector search")).toBeNull();
    expect(screen.getByText("No projects yet")).toBeTruthy();
    expect(screen.getByText("0")).toBeTruthy();
  }, 10_000);

  it("does not crash when Use live daemon is clicked and the engine is unreachable", async () => {
    failLiveEngine();
    const user = userEvent.setup();
    render(<App />);

    await waitFor(
      () => {
        expect(screen.getByRole("button", { name: /Use live daemon/i })).toBeTruthy();
      },
      { timeout: 4000 },
    );

    await user.click(screen.getByRole("button", { name: /Use live daemon/i }));

    await waitFor(
      () => {
        expect(screen.getByRole("heading", { name: /Connect the local engine to begin/i })).toBeTruthy();
      },
      { timeout: 4000 },
    );
    expect(screen.getAllByText(/not reachable|failed to start|did not start/i).length).toBeGreaterThan(0);
    expect(screen.queryByText("Filtered ANN Search")).toBeNull();
  }, 15_000);
});
