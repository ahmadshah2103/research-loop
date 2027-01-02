/** @vitest-environment jsdom */

import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FALLBACK_APP_VERSION, useAppUpdater } from "./useAppUpdater";

const checkMock = vi.fn();
const relaunchMock = vi.fn();
const invokeMock = vi.fn();
const getVersionMock = vi.fn();

vi.mock("@tauri-apps/plugin-updater", () => ({
  check: (...args: unknown[]) => checkMock(...args),
}));

vi.mock("@tauri-apps/plugin-process", () => ({
  relaunch: (...args: unknown[]) => relaunchMock(...args),
}));

vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}));

vi.mock("@tauri-apps/api/app", () => ({
  getVersion: (...args: unknown[]) => getVersionMock(...args),
}));

function enableTauri() {
  Object.defineProperty(window, "__TAURI_INTERNALS__", {
    configurable: true,
    value: {},
  });
}

function disableTauri() {
  Reflect.deleteProperty(window, "__TAURI_INTERNALS__");
}

beforeEach(() => {
  disableTauri();
  checkMock.mockReset();
  relaunchMock.mockReset();
  invokeMock.mockReset();
  getVersionMock.mockReset();
  getVersionMock.mockResolvedValue("0.10.0");
  invokeMock.mockResolvedValue(true);
  relaunchMock.mockResolvedValue(undefined);
});

afterEach(() => {
  disableTauri();
  vi.clearAllMocks();
});

describe("useAppUpdater", () => {
  it("falls back cleanly in browser mode", async () => {
    const { result } = renderHook(() => useAppUpdater());

    await waitFor(() => {
      expect(result.current.status).toBe("unavailable");
    });

    expect(result.current.inDesktopRuntime).toBe(false);
    expect(result.current.currentVersion).toBe(FALLBACK_APP_VERSION);
    expect(result.current.availableVersion).toBeNull();
    expect(checkMock).not.toHaveBeenCalled();
  });

  it("marks updates unavailable when the signing key is not configured", async () => {
    enableTauri();
    invokeMock.mockResolvedValue(false);

    const { result } = renderHook(() => useAppUpdater());

    await waitFor(() => {
      expect(result.current.status).toBe("unavailable");
    });

    expect(result.current.updaterConfigured).toBe(false);
    expect(checkMock).not.toHaveBeenCalled();
  });

  it("exposes an available update from a silent startup check", async () => {
    enableTauri();
    checkMock.mockResolvedValue({
      version: "0.11.0",
      body: "Faster project search.",
      downloadAndInstall: vi.fn(),
    });

    const { result } = renderHook(() => useAppUpdater());

    await waitFor(() => {
      expect(result.current.status).toBe("available");
    });

    expect(result.current.availableVersion).toBe("0.11.0");
    expect(result.current.releaseNotes).toBe("Faster project search.");
    expect(result.current.currentVersion).toBe("0.10.0");
  });

  it("downloads, reports progress, and relaunches", async () => {
    enableTauri();
    const downloadAndInstall = vi.fn(async (onEvent?: (event: unknown) => void) => {
      onEvent?.({ event: "Started", data: { contentLength: 100 } });
      onEvent?.({ event: "Progress", data: { chunkLength: 40 } });
      onEvent?.({ event: "Progress", data: { chunkLength: 60 } });
      onEvent?.({ event: "Finished" });
    });
    checkMock.mockResolvedValue({
      version: "0.11.0",
      body: "Notes",
      downloadAndInstall,
    });

    const { result } = renderHook(() => useAppUpdater());

    await waitFor(() => {
      expect(result.current.status).toBe("available");
    });

    await act(async () => {
      await result.current.installAndRestart();
    });

    expect(downloadAndInstall).toHaveBeenCalledTimes(1);
    expect(relaunchMock).toHaveBeenCalledTimes(1);
    expect(result.current.status).toBe("ready");
    expect(result.current.progress).toBe(100);
  });

  it("records a manual check failure without throwing", async () => {
    enableTauri();
    checkMock.mockRejectedValueOnce(new Error("offline"));
    checkMock.mockRejectedValueOnce(new Error("offline"));

    const { result } = renderHook(() => useAppUpdater());

    await waitFor(() => {
      expect(result.current.status).toBe("unavailable");
    });

    await act(async () => {
      await result.current.checkForUpdates();
    });

    expect(result.current.status).toBe("error");
    expect(result.current.error).toMatch(/offline/);
  });
});
