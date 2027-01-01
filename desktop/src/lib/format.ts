import { PROJECT_STATUSES, type ProjectStatus } from "../api/types";

export function isProjectStatus(value: unknown): value is ProjectStatus {
  return typeof value === "string" && (PROJECT_STATUSES as readonly string[]).includes(value);
}

export function formatElapsed(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(Number.isFinite(totalSeconds) ? totalSeconds : 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  if (hours > 0) {
    return `${hours}h ${String(minutes).padStart(2, "0")}m`;
  }
  if (minutes > 0) {
    return `${minutes}m ${String(rest).padStart(2, "0")}s`;
  }
  return `${rest}s`;
}

export function formatTokens(value: number): string {
  const n = Number.isFinite(value) ? Math.max(0, value) : 0;
  if (n >= 1_000_000) {
    return `${(n / 1_000_000).toFixed(n >= 10_000_000 ? 0 : 1)}M`;
  }
  if (n >= 10_000) {
    return `${(n / 1_000).toFixed(1)}k`;
  }
  return new Intl.NumberFormat("en-US").format(Math.round(n));
}

export function formatErrorRate(value: number): string {
  const n = Number.isFinite(value) ? value : 0;
  const pct = n <= 1 ? n * 100 : n;
  return `${pct.toFixed(pct >= 10 ? 0 : 1)}%`;
}

export function formatTimestamp(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function maskSecret(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) {
    return "";
  }
  if (trimmed.length <= 8) {
    return "•".repeat(Math.max(4, trimmed.length));
  }
  return `${trimmed.slice(0, 3)}${"•".repeat(8)}${trimmed.slice(-4)}`;
}

export function splitApiKeys(raw: string): string[] {
  return raw
    .split(/[\n,]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

export function statusLabel(status: ProjectStatus): string {
  switch (status) {
    case "running":
      return "Running";
    case "paused":
      return "Paused";
    case "stopped":
      return "Stopped";
    case "errored":
      return "Errored";
    case "completed":
      return "Completed";
  }
}

export function canStart(status: ProjectStatus): boolean {
  return status === "stopped" || status === "errored" || status === "completed";
}

export function canStop(status: ProjectStatus): boolean {
  return status === "running" || status === "paused";
}

export function canContinue(status: ProjectStatus): boolean {
  return status === "paused" || status === "stopped" || status === "errored";
}
