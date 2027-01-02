import { useCallback, useEffect, useRef, useState } from "react";
import { isTauri } from "../lib/tauri";

export const RELEASES_URL = "https://github.com/ahmadshah2103/research-loop/releases";
export const FALLBACK_APP_VERSION = "0.10.0";

export type UpdaterStatus =
  | "idle"
  | "checking"
  | "available"
  | "downloading"
  | "ready"
  | "up-to-date"
  | "unavailable"
  | "error";

export interface AppUpdaterState {
  status: UpdaterStatus;
  currentVersion: string;
  availableVersion: string | null;
  releaseNotes: string | null;
  progress: number;
  error: string | null;
  inDesktopRuntime: boolean;
  updaterConfigured: boolean;
  checkForUpdates: () => Promise<void>;
  installAndRestart: () => Promise<void>;
}

interface PendingUpdate {
  version: string;
  body?: string;
  downloadAndInstall: (onEvent?: (event: DownloadEvent) => void) => Promise<void>;
  close?: () => Promise<void>;
}

type DownloadEvent =
  | { event: "Started"; data: { contentLength?: number } }
  | { event: "Progress"; data: { chunkLength: number } }
  | { event: "Finished" };

function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }
  if (typeof error === "string" && error.trim()) {
    return error;
  }
  return fallback;
}

async function readAppVersion(): Promise<string> {
  if (!isTauri()) {
    return FALLBACK_APP_VERSION;
  }
  try {
    const { getVersion } = await import("@tauri-apps/api/app");
    const version = await getVersion();
    return version.trim() || FALLBACK_APP_VERSION;
  } catch {
    return FALLBACK_APP_VERSION;
  }
}

async function updaterIsConfigured(): Promise<boolean> {
  if (!isTauri()) {
    return false;
  }
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return Boolean(await invoke<boolean>("updater_configured"));
  } catch {
    return false;
  }
}

export function useAppUpdater(): AppUpdaterState {
  const [status, setStatus] = useState<UpdaterStatus>("idle");
  const [currentVersion, setCurrentVersion] = useState(FALLBACK_APP_VERSION);
  const [availableVersion, setAvailableVersion] = useState<string | null>(null);
  const [releaseNotes, setReleaseNotes] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [updaterConfigured, setUpdaterConfigured] = useState(false);
  const pendingRef = useRef<PendingUpdate | null>(null);
  const downloadedRef = useRef(0);
  const totalRef = useRef(0);
  const inDesktopRuntime = isTauri();

  const clearPending = useCallback(async () => {
    const pending = pendingRef.current;
    pendingRef.current = null;
    if (pending?.close) {
      try {
        await pending.close();
      } catch {
        // Ignore cleanup failures from a stale updater resource.
      }
    }
  }, []);

  const checkForUpdates = useCallback(
    async (options?: { silent?: boolean }) => {
      const silent = Boolean(options?.silent);
      if (!isTauri()) {
        setStatus("unavailable");
        setUpdaterConfigured(false);
        setError(null);
        return;
      }

      setStatus("checking");
      setError(null);
      try {
        const configured = await updaterIsConfigured();
        setUpdaterConfigured(configured);
        if (!configured) {
          await clearPending();
          setAvailableVersion(null);
          setReleaseNotes(null);
          setProgress(0);
          setStatus("unavailable");
          return;
        }

        const { check } = await import("@tauri-apps/plugin-updater");
        const update = (await check()) as PendingUpdate | null;
        await clearPending();
        if (!update) {
          setAvailableVersion(null);
          setReleaseNotes(null);
          setProgress(0);
          setStatus("up-to-date");
          return;
        }
        pendingRef.current = update;
        setAvailableVersion(update.version);
        setReleaseNotes(update.body?.trim() ? update.body : null);
        setProgress(0);
        setStatus("available");
      } catch (caught) {
        await clearPending();
        setAvailableVersion(null);
        setReleaseNotes(null);
        setProgress(0);
        if (silent) {
          setStatus("unavailable");
          setError(null);
          return;
        }
        setStatus("error");
        setError(errorMessage(caught, "Could not check for updates."));
      }
    },
    [clearPending],
  );

  const installAndRestart = useCallback(async () => {
    if (!isTauri()) {
      setStatus("unavailable");
      return;
    }
    try {
      let update = pendingRef.current;
      if (!update) {
        await checkForUpdates();
        update = pendingRef.current;
      }
      if (!update) {
        return;
      }

      downloadedRef.current = 0;
      totalRef.current = 0;
      setProgress(0);
      setStatus("downloading");
      setError(null);

      await update.downloadAndInstall((event) => {
        if (event.event === "Started") {
          totalRef.current = event.data.contentLength ?? 0;
          setProgress(0);
        } else if (event.event === "Progress") {
          downloadedRef.current += event.data.chunkLength;
          if (totalRef.current > 0) {
            setProgress(Math.min(100, Math.round((downloadedRef.current / totalRef.current) * 100)));
          }
        } else if (event.event === "Finished") {
          setProgress(100);
        }
      });

      setStatus("ready");
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    } catch (caught) {
      setStatus("error");
      setError(errorMessage(caught, "Could not install the update."));
    }
  }, [checkForUpdates]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const version = await readAppVersion();
      if (!cancelled) {
        setCurrentVersion(version);
      }
      if (!cancelled) {
        await checkForUpdates({ silent: true });
      }
    })();
    return () => {
      cancelled = true;
      void clearPending();
    };
  }, [checkForUpdates, clearPending]);

  return {
    status,
    currentVersion,
    availableVersion,
    releaseNotes,
    progress,
    error,
    inDesktopRuntime,
    updaterConfigured,
    checkForUpdates: () => checkForUpdates(),
    installAndRestart,
  };
}
