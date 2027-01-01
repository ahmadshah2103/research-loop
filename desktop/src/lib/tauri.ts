import type { DaemonLogs, DaemonStatus } from "../api/types";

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
  try {
    return await invokeCommand<DaemonStatus>("daemon_status");
  } catch {
    return null;
  }
}

export async function startDaemon(): Promise<DaemonStatus | null> {
  if (!isTauri()) {
    return null;
  }
  return invokeCommand<DaemonStatus>("start_daemon");
}

export async function ensureDaemon(): Promise<DaemonStatus | null> {
  if (!isTauri()) {
    return null;
  }
  try {
    return await invokeCommand<DaemonStatus>("ensure_daemon");
  } catch (error) {
    try {
      return await invokeCommand<DaemonStatus>("start_daemon");
    } catch {
      throw error;
    }
  }
}

export async function restartDaemon(): Promise<DaemonStatus | null> {
  if (!isTauri()) {
    return null;
  }
  return invokeCommand<DaemonStatus>("restart_daemon");
}

export async function stopDaemon(): Promise<DaemonStatus | null> {
  if (!isTauri()) {
    return null;
  }
  return invokeCommand<DaemonStatus>("stop_daemon");
}

export async function getDaemonLogs(): Promise<string[]> {
  if (!isTauri()) {
    return [];
  }
  try {
    const payload = await invokeCommand<DaemonLogs>("get_daemon_logs");
    return Array.isArray(payload?.lines) ? payload.lines : [];
  } catch {
    return [];
  }
}

export function engineKind(status: DaemonStatus | null, live: boolean): "bundled" | "external" | "local" | "offline" {
  if (!live && !status?.running) {
    return "offline";
  }
  if (status?.source === "bundled") {
    return "bundled";
  }
  if (status?.owned || status?.spawned_by_app) {
    return status.source === "bundled" ? "bundled" : "local";
  }
  if (live || status?.running) {
    return "external";
  }
  return "offline";
}
