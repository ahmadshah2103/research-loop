import { useEffect, useState } from "react";
import { EngineDrawer } from "./components/EngineDrawer";
import { EngineSetup } from "./components/EngineSetup";
import { FirstRunSetup } from "./components/FirstRunSetup";
import { NewResearchModal } from "./components/NewResearchModal";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { Sidebar } from "./components/Sidebar";
import { UpdatePill } from "./components/UpdatePill";
import { InlineAlert } from "./components/ui/InlineAlert";
import { useAppUpdater } from "./hooks/useAppUpdater";
import { useResearchLoop } from "./hooks/useResearchLoop";
import { applyTheme, readStoredTheme, readTheme, THEME_STORAGE_KEY, type Theme } from "./lib/theme";
import { HomeView } from "./views/HomeView";
import { ProjectDetailView } from "./views/ProjectDetailView";

type CanvasView = "home" | "approvals";

export function App() {
  const loop = useResearchLoop();
  const updater = useAppUpdater();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [engineOpen, setEngineOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => readTheme());
  const [canvasView, setCanvasView] = useState<CanvasView>("home");
  const pendingCount = loop.escalations.filter((item) => item.status === "pending").length;
  const selectedId = loop.selected?.id ?? null;
  const booting = loop.startingEngine || (loop.connecting && loop.mode !== "preview");
  const showEngineSetup = !booting && loop.mode === "offline" && canvasView === "home" && !loop.selected;
  const showFirstRun =
    loop.mode === "live" && !loop.hasLlmKey && !loop.selected && canvasView === "home" && !booting;

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: light)");
    const onChange = () => {
      if (!readStoredTheme()) {
        setTheme(readTheme());
      }
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  function showHome() {
    setCanvasView("home");
    loop.closeProject();
  }

  function showApprovals() {
    setCanvasView("approvals");
    loop.closeProject();
  }

  return (
    <div className="app-shell">
      <Sidebar
        projects={loop.projects}
        selectedId={selectedId}
        pendingCount={pendingCount}
        mode={loop.mode}
        connecting={loop.connecting}
        startingEngine={booting}
        liveAvailable={loop.liveAvailable}
        daemonStatus={loop.daemonStatus}
        healthVersion={loop.healthVersion}
        theme={theme}
        homeActive={!loop.selected && canvasView === "home"}
        approvalsActive={!loop.selected && canvasView === "approvals"}
        onHome={showHome}
        onOpen={(id) => {
          setCanvasView("home");
          void loop.openProject(id);
        }}
        onNew={() => setCreateOpen(true)}
        onApprovals={showApprovals}
        onSettings={() => setSettingsOpen(true)}
        onEngine={() => setEngineOpen(true)}
        onToggleTheme={() =>
          setTheme((current) => {
            const next = current === "dark" ? "light" : "dark";
            localStorage.setItem(THEME_STORAGE_KEY, next);
            return next;
          })
        }
        onRetry={() => void loop.connectLive()}
        onPreview={() => void loop.enterPreview()}
      />
      <div className="canvas">
        <UpdatePill updater={updater} />
        {booting ? (
          <section className="canvas-page canvas-boot" aria-busy="true">
            <header className="canvas-topbar">
              <div className="canvas-title">
                <h1>Research</h1>
                <p className="muted" role="status">
                  Starting local engine…
                </p>
              </div>
            </header>
            <div className="canvas-body">
              <div className="canvas-skeleton" aria-hidden="true">
                <div className="canvas-skeleton-banner" />
                <div className="canvas-skeleton-row" />
                <div className="canvas-skeleton-row" />
                <div className="canvas-skeleton-row" />
                <div className="canvas-skeleton-row" />
              </div>
            </div>
          </section>
        ) : null}
        {loop.mode === "preview" && !booting ? (
          <InlineAlert variant="neutral" heading="Preview only">
            This is an empty UI preview. It does not run projects, count tokens, or load sample data.
          </InlineAlert>
        ) : null}
        {loop.error && !booting && !showFirstRun && !showEngineSetup ? (
          <InlineAlert variant="negative" heading="Something went wrong">
            {loop.error}
          </InlineAlert>
        ) : null}
        {booting ? null : showEngineSetup ? (
          <div className="canvas-body">
            <EngineSetup
              busy={loop.connecting || loop.startingEngine}
              error={loop.error}
              diagnostics={loop.daemonLogs}
              onRetry={() => void loop.connectLive()}
              onPreview={() => void loop.enterPreview()}
            />
          </div>
        ) : showFirstRun ? (
          <div className="canvas-body">
            <FirstRunSetup
              busy={loop.busyAction === "keys"}
              error={null}
              onSave={async (provider, apiKey) => {
                await loop.testAndSaveKeys({ provider, api_keys: [apiKey] });
                setCreateOpen(true);
              }}
            />
          </div>
        ) : loop.selected ? (
          <ProjectDetailView
            project={loop.selected}
            busyAction={loop.busyAction}
            hasLlmKey={loop.hasLlmKey}
            preview={loop.mode === "preview"}
            onStart={() => void loop.startProject(loop.selected!.id)}
            onStop={() => void loop.stopProject(loop.selected!.id)}
            onContinue={() => void loop.continueProject(loop.selected!.id)}
          />
        ) : (
          <HomeView
            projects={loop.projects}
            escalations={loop.escalations}
            busyAction={loop.busyAction}
            hasLlmKey={loop.hasLlmKey}
            preview={loop.mode === "preview"}
            approvalsOnly={canvasView === "approvals"}
            onOpen={(id) => void loop.openProject(id)}
            onStart={(id) => void loop.startProject(id)}
            onStop={(id) => void loop.stopProject(id)}
            onContinue={(id) => void loop.continueProject(id)}
            onResolveEscalation={(id, decision) => void loop.resolveEscalation(id, decision)}
          />
        )}
      </div>
      <SettingsDrawer
        open={settingsOpen}
        keys={loop.keys}
        busy={loop.busyAction === "keys"}
        preview={loop.mode === "preview"}
        updater={updater}
        onClose={() => setSettingsOpen(false)}
        onSave={loop.saveKeys}
      />
      <EngineDrawer
        open={engineOpen}
        status={loop.daemonStatus}
        version={loop.healthVersion}
        live={loop.liveAvailable}
        logs={loop.daemonLogs}
        busy={loop.startingEngine || loop.connecting}
        error={loop.error}
        onClose={() => setEngineOpen(false)}
        onRestart={loop.restartEngine}
        onConnect={() => loop.connectLive()}
        onLoadLogs={loop.loadEngineLogs}
      />
      <NewResearchModal
        open={createOpen}
        busy={loop.busyAction === "create"}
        locked={loop.mode !== "live" || !loop.hasLlmKey}
        onClose={() => setCreateOpen(false)}
        onCreate={async (input) => {
          await loop.createProject(input);
          setCreateOpen(false);
        }}
      />
    </div>
  );
}
