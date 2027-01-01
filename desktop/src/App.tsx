import { useEffect, useState } from "react";
import { ConnectionBar } from "./components/ConnectionBar";
import { NewResearchModal } from "./components/NewResearchModal";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { Button } from "./components/spectrum/Button";
import { InlineAlert } from "./components/spectrum/InlineAlert";
import { useResearchLoop } from "./hooks/useResearchLoop";
import { HomeView } from "./views/HomeView";
import { ProjectDetailView } from "./views/ProjectDetailView";

type Theme = "dark" | "light";

function readTheme(): Theme {
  const stored = localStorage.getItem("research-loop-theme");
  return stored === "light" ? "light" : "dark";
}

export function App() {
  const loop = useResearchLoop();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => readTheme());
  const pendingCount = loop.escalations.filter((item) => item.status === "pending").length;

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.colorScheme = theme;
    localStorage.setItem("research-loop-theme", theme);
  }, [theme]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <strong>Research Loop</strong>
          <span>24/7 control</span>
        </div>
        <ConnectionBar
          mode={loop.mode}
          liveAvailable={loop.liveAvailable}
          connecting={loop.connecting}
          onRetry={() => void loop.connectLive(true)}
          onPreview={() => void loop.enterPreview()}
        />
        <div className="topbar-spacer" />
        {pendingCount > 0 && loop.selected ? (
          <Button variant="negative" onClick={loop.closeProject}>
            {pendingCount} pending approval{pendingCount === 1 ? "" : "s"}
          </Button>
        ) : null}
        <Button variant="quiet" onClick={() => setTheme((current) => (current === "dark" ? "light" : "dark"))}>
          {theme === "dark" ? "Light" : "Dark"}
        </Button>
        <Button variant="secondary" onClick={() => setSettingsOpen(true)}>
          Settings
        </Button>
      </header>
      <main className="main">
        {loop.mode === "preview" ? (
          <InlineAlert
            variant="notice"
            heading="Preview sample data"
            action={
              <Button variant="secondary" onClick={() => void loop.connectLive(true)}>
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
            onBack={loop.closeProject}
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
            onOpen={(id) => void loop.openProject(id)}
            onNew={() => setCreateOpen(true)}
            onStart={(id) => void loop.startProject(id)}
            onStop={(id) => void loop.stopProject(id)}
            onContinue={(id) => void loop.continueProject(id)}
            onResolveEscalation={(id, decision) => void loop.resolveEscalation(id, decision)}
          />
        )}
      </main>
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
