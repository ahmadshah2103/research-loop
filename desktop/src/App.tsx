import { useEffect, useState } from "react";
import { NewResearchModal } from "./components/NewResearchModal";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { Sidebar } from "./components/Sidebar";
import { Button } from "./components/spectrum/Button";
import { InlineAlert } from "./components/spectrum/InlineAlert";
import { useResearchLoop } from "./hooks/useResearchLoop";
import { HomeView } from "./views/HomeView";
import { ProjectDetailView } from "./views/ProjectDetailView";

type Theme = "dark" | "light";
type CanvasView = "home" | "approvals";

function readTheme(): Theme {
  const stored = localStorage.getItem("research-loop-theme");
  return stored === "light" ? "light" : "dark";
}

export function App() {
  const loop = useResearchLoop();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => readTheme());
  const [canvasView, setCanvasView] = useState<CanvasView>("home");
  const pendingCount = loop.escalations.filter((item) => item.status === "pending").length;
  const selectedId = loop.selected?.id ?? null;

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.colorScheme = theme;
    localStorage.setItem("research-loop-theme", theme);
  }, [theme]);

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
        liveAvailable={loop.liveAvailable}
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
        onToggleTheme={() => setTheme((current) => (current === "dark" ? "light" : "dark"))}
        onRetry={() => void loop.connectLive(true)}
        onPreview={() => void loop.enterPreview()}
      />
      <div className="canvas">
        {loop.mode === "preview" ? (
          <InlineAlert
            variant="neutral"
            heading="Preview sample data"
            action={
              <Button variant="quiet" onClick={() => void loop.connectLive(true)}>
                Use live daemon
              </Button>
            }
          >
            Connect the local daemon to run real projects.
          </InlineAlert>
        ) : null}
        {loop.error ? (
          <InlineAlert variant="negative" heading="Something went wrong">
            {loop.error}
          </InlineAlert>
        ) : null}
        {loop.selected ? (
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
        onClose={() => setSettingsOpen(false)}
        onSave={loop.saveKeys}
      />
      <NewResearchModal
        open={createOpen}
        busy={loop.busyAction === "create"}
        locked={!loop.hasLlmKey && loop.mode !== "preview"}
        onClose={() => setCreateOpen(false)}
        onCreate={async (input) => {
          await loop.createProject(input);
          setCreateOpen(false);
        }}
      />
    </div>
  );
}
