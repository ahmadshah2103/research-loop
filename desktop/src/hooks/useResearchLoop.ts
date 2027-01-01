import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createClient, probeLiveDaemon, type ResearchLoopApi } from "../api/client";
import type {
  ConnectionMode,
  CreateProjectRequest,
  Escalation,
  EscalationDecision,
  KeysResponse,
  ProjectDetail,
  ProjectSummary,
  SaveKeysRequest,
} from "../api/types";
import { ensureDaemon, isTauri } from "../lib/tauri";

const POLL_MS = 2500;

export interface ResearchLoopState {
  mode: ConnectionMode;
  liveAvailable: boolean;
  connecting: boolean;
  error: string | null;
  projects: ProjectSummary[];
  keys: KeysResponse | null;
  selected: ProjectDetail | null;
  busyAction: string | null;
}

export function useResearchLoop() {
  const [mode, setMode] = useState<ConnectionMode>("offline");
  const [liveAvailable, setLiveAvailable] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [keys, setKeys] = useState<KeysResponse | null>(null);
  const [escalations, setEscalations] = useState<Escalation[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selected, setSelected] = useState<ProjectDetail | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const clientRef = useRef<ResearchLoopApi>(createClient("live"));
  const selectedIdRef = useRef<string | null>(null);
  selectedIdRef.current = selectedId;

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
    setError(null);
    try {
      if (isTauri()) {
        try {
          await ensureDaemon();
        } catch (daemonError) {
          const message = daemonError instanceof Error ? daemonError.message : String(daemonError);
          setError(message);
        }
      }
      const ok = await probeLiveDaemon();
      setLiveAvailable(ok);
      if (!ok) {
        setMode((current) => (current === "preview" ? "preview" : "offline"));
        if (mode !== "preview") {
          setProjects([]);
          setKeys(null);
          setEscalations([]);
        }
        if (announceFailure) {
          setError("The local daemon is not reachable on 127.0.0.1:8765.");
        }
        return false;
      }
      const client = createClient("live");
      clientRef.current = client;
      setMode("live");
      await refresh(client);
      return true;
    } catch (err) {
      setLiveAvailable(false);
      setError(err instanceof Error ? err.message : "Failed to connect.");
      return false;
    } finally {
      setConnecting(false);
    }
  }, [mode, refresh]);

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
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [mode, refresh]);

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
      resolveEscalation: (id: string, decision: EscalationDecision) =>
        runAction(`escalation:${id}`, async () => {
          await clientRef.current.resolveEscalation(id, decision);
        }),
    }),
    [runAction],
  );

  const hasLlmKey = Boolean(
    keys?.providers.some(
      (provider) =>
        provider.configured && (provider.provider === "gemini" || provider.provider === "openai_compat" || provider.provider === "openai"),
    ),
  );

  return {
    mode,
    liveAvailable,
    connecting,
    error,
    projects,
    keys,
    escalations,
    selected,
    busyAction,
    hasLlmKey,
    connectLive,
    enterPreview,
    ...api,
  };
}
