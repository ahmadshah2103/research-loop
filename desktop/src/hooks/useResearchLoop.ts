import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createClient, probeLiveDaemon, type ResearchLoopApi } from "../api/client";
import type {
  ConnectionMode,
  CreateProjectRequest,
  DaemonStatus,
  Escalation,
  EscalationDecision,
  KeysResponse,
  ProjectDetail,
  ProjectSummary,
  SaveKeysRequest,
} from "../api/types";
import {
  ensureDaemon,
  getDaemonLogs,
  getDaemonStatus,
  isTauri,
  restartDaemon,
} from "../lib/tauri";

const POLL_MS = 2500;
const BOOT_POLL_MS = 400;
const BOOT_TIMEOUT_MS = 20_000;

export interface ResearchLoopState {
  mode: ConnectionMode;
  liveAvailable: boolean;
  connecting: boolean;
  startingEngine: boolean;
  error: string | null;
  projects: ProjectSummary[];
  keys: KeysResponse | null;
  selected: ProjectDetail | null;
  busyAction: string | null;
}

function llmKeyConfigured(keys: KeysResponse | null): boolean {
  return Boolean(
    keys?.providers.some(
      (provider) =>
        provider.configured &&
        (provider.provider === "gemini" ||
          provider.provider === "openai" ||
          provider.provider === "openai_compat" ||
          provider.provider === "openai_compatible"),
    ),
  );
}

async function waitForLiveDaemon(timeoutMs: number): Promise<boolean> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (await probeLiveDaemon()) {
      return true;
    }
    await new Promise((resolve) => window.setTimeout(resolve, BOOT_POLL_MS));
  }
  return probeLiveDaemon();
}

export function useResearchLoop() {
  const [mode, setMode] = useState<ConnectionMode>("offline");
  const [liveAvailable, setLiveAvailable] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const [startingEngine, setStartingEngine] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [keys, setKeys] = useState<KeysResponse | null>(null);
  const [escalations, setEscalations] = useState<Escalation[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selected, setSelected] = useState<ProjectDetail | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [daemonStatus, setDaemonStatus] = useState<DaemonStatus | null>(null);
  const [daemonLogs, setDaemonLogs] = useState<string[]>([]);
  const [healthVersion, setHealthVersion] = useState<string | null>(null);
  const clientRef = useRef<ResearchLoopApi>(createClient("live"));
  const selectedIdRef = useRef<string | null>(null);
  selectedIdRef.current = selectedId;

  const refreshDaemon = useCallback(async () => {
    if (isTauri()) {
      const status = await getDaemonStatus();
      setDaemonStatus(status);
      if (status?.version) {
        setHealthVersion(status.version);
      }
      return status;
    }
    try {
      const health = await createClient("live").health();
      setHealthVersion(health.version ?? null);
      setDaemonStatus({
        running: health.status !== "error",
        spawned_by_app: false,
        owned: false,
        source: "external",
        version: health.version ?? null,
        binary: null,
        message: "Local engine is reachable on 127.0.0.1:8765.",
      });
    } catch {
      setDaemonStatus({
        running: false,
        spawned_by_app: false,
        owned: false,
        source: "none",
        version: healthVersion,
        binary: null,
        message: "Local engine is not reachable.",
      });
    }
    return null;
  }, [healthVersion]);

  const refresh = useCallback(async (client: ResearchLoopApi) => {
    const [nextProjects, nextKeys, nextEscalations] = await Promise.all([
      client.listProjects(),
      client.listKeys(),
      client.listEscalations(),
    ]);
    setProjects(nextProjects);
    setKeys(nextKeys);
    setEscalations(nextEscalations);
    const currentId = selectedIdRef.current;
    if (currentId) {
      try {
        setSelected(await client.getProject(currentId));
      } catch {
        setSelected(null);
        setSelectedId(null);
      }
    }
  }, []);

  const connectLive = useCallback(async (announceFailure = false) => {
    setConnecting(true);
    setStartingEngine(true);
    setError(null);
    try {
      if (isTauri()) {
        try {
          const status = await ensureDaemon();
          if (status) {
            setDaemonStatus(status);
            if (status.version) {
              setHealthVersion(status.version);
            }
          }
        } catch (daemonError) {
          const message = daemonError instanceof Error ? daemonError.message : String(daemonError);
          if (announceFailure) {
            setError(message);
          }
        }
      }
      const ok = await waitForLiveDaemon(isTauri() ? BOOT_TIMEOUT_MS : 2_500);
      setLiveAvailable(ok);
      await refreshDaemon();
      if (!ok) {
        setMode((current) => (current === "preview" ? "preview" : "offline"));
        if (mode !== "preview") {
          setProjects([]);
          setKeys(null);
          setEscalations([]);
        }
        if (announceFailure) {
          setError("The local engine is not reachable on 127.0.0.1:8765.");
        }
        return false;
      }
      const client = createClient("live");
      clientRef.current = client;
      setMode("live");
      try {
        const health = await client.health();
        setHealthVersion(health.version ?? null);
      } catch {
        // Health version is decorative in the engine pill.
      }
      await refresh(client);
      return true;
    } catch (err) {
      setLiveAvailable(false);
      setError(err instanceof Error ? err.message : "Failed to connect.");
      return false;
    } finally {
      setConnecting(false);
      setStartingEngine(false);
    }
  }, [mode, refresh, refreshDaemon]);

  const enterPreview = useCallback(async () => {
    const client = createClient("preview");
    clientRef.current = client;
    setMode("preview");
    setError(null);
    setConnecting(true);
    try {
      await refresh(client);
    } finally {
      setConnecting(false);
      setStartingEngine(false);
    }
  }, [refresh]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const live = await connectLive();
      if (!cancelled && !live) {
        await enterPreview();
      }
    })();
    return () => {
      cancelled = true;
    };
    // Initial boot only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (mode === "offline") {
      return;
    }
    const timer = window.setInterval(() => {
      void refresh(clientRef.current).catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "Refresh failed.");
        if (mode === "live") {
          setLiveAvailable(false);
        }
      });
      void refreshDaemon();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [mode, refresh, refreshDaemon]);

  const runAction = useCallback(
    async (label: string, work: () => Promise<void>) => {
      setBusyAction(label);
      setError(null);
      try {
        await work();
        await refresh(clientRef.current);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Action failed.");
      } finally {
        setBusyAction(null);
      }
    },
    [refresh],
  );

  const api = useMemo(
    () => ({
      openProject: async (id: string) => {
        setSelectedId(id);
        setSelected(await clientRef.current.getProject(id));
      },
      closeProject: () => {
        setSelectedId(null);
        setSelected(null);
      },
      createProject: (input: CreateProjectRequest) =>
        runAction("create", async () => {
          const created = await clientRef.current.createProject(input);
          setSelectedId(created.id);
        }),
      startProject: (id: string) => runAction(`start:${id}`, async () => clientRef.current.startProject(id).then(() => undefined)),
      stopProject: (id: string) => runAction(`stop:${id}`, async () => clientRef.current.stopProject(id).then(() => undefined)),
      continueProject: (id: string) =>
        runAction(`continue:${id}`, async () => clientRef.current.continueProject(id).then(() => undefined)),
      saveKeys: (input: SaveKeysRequest) =>
        runAction("keys", async () => {
          setKeys(await clientRef.current.saveKeys(input));
        }),
      testAndSaveKeys: async (input: SaveKeysRequest) => {
        setBusyAction("keys");
        setError(null);
        try {
          const validation = await clientRef.current.validateKeys(input);
          if (!validation.ok) {
            throw new Error(validation.error || "That API key was rejected.");
          }
          setKeys(await clientRef.current.saveKeys(input));
          const report = await clientRef.current.doctor();
          if (!report.ok) {
            const failed = report.checks.find((check) => check.status === "fail");
            throw new Error(failed?.detail || "Doctor found a blocking issue after saving the key.");
          }
          await refresh(clientRef.current);
        } catch (err) {
          const message = err instanceof Error ? err.message : "Could not save that key.";
          throw err instanceof Error ? err : new Error(message);
        } finally {
          setBusyAction(null);
        }
      },
      resolveEscalation: (id: string, decision: EscalationDecision) =>
        runAction(`escalation:${id}`, async () => {
          await clientRef.current.resolveEscalation(id, decision);
        }),
      restartEngine: async () => {
        setStartingEngine(true);
        setError(null);
        try {
          if (isTauri()) {
            const status = await restartDaemon();
            if (status) {
              setDaemonStatus(status);
            }
          }
          await connectLive(true);
        } catch (err) {
          setError(err instanceof Error ? err.message : "Could not restart the engine.");
        } finally {
          setStartingEngine(false);
        }
      },
      loadEngineLogs: async () => {
        const lines = await getDaemonLogs();
        setDaemonLogs(lines);
        return lines;
      },
    }),
    [connectLive, runAction],
  );

  const hasLlmKey = llmKeyConfigured(keys);

  return {
    mode,
    liveAvailable,
    connecting,
    startingEngine,
    error,
    projects,
    keys,
    escalations,
    selected,
    busyAction,
    hasLlmKey,
    daemonStatus,
    daemonLogs,
    healthVersion,
    connectLive,
    enterPreview,
    ...api,
  };
}
