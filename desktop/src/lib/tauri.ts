import type { DaemonStatus } from "../api/types";

export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

async function invokeCommand<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(command, args);
}

export async function getDaemonStatus(): Promise<DaemonStatus | null> {
  if (!isTauri()) {
    return null;
  }
  return invokeCommand<DaemonStatus>("daemon_status");
}

export async function ensureDaemon(): Promise<DaemonStatus | null> {
  if (!isTauri()) {
    return null;
  }
  return invokeCommand<DaemonStatus>("ensure_daemon");
}
