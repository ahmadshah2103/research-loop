import type { ConnectionMode, DaemonStatus, ProjectSummary } from "../api/types";
import { formatElapsed } from "../lib/format";
import { engineKind } from "../lib/tauri";
import { ResearchLoopMark } from "./ResearchLoopMark";
import { StatusDot } from "./StatusDot";
import { Button } from "./geist/Button";

interface Props {
  projects: ProjectSummary[];
  selectedId: string | null;
  pendingCount: number;
  mode: ConnectionMode;
  connecting: boolean;
  startingEngine: boolean;
  liveAvailable: boolean;
  daemonStatus: DaemonStatus | null;
  healthVersion: string | null;
  theme: "dark" | "light";
  homeActive: boolean;
  approvalsActive: boolean;
  onHome: () => void;
  onOpen: (id: string) => void;
  onNew: () => void;
  onApprovals: () => void;
  onSettings: () => void;
  onEngine: () => void;
  onToggleTheme: () => void;
  onRetry: () => void;
  onPreview: () => void;
}

function connectionLabel(mode: ConnectionMode, connecting: boolean, startingEngine: boolean): string {
  if (startingEngine) {
    return "Starting";
  }
  if (mode === "live") {
    return "Connected";
  }
  if (mode === "preview") {
    return "Preview";
  }
  if (connecting) {
    return "Connecting";
  }
  return "Offline";
}

export function Sidebar({
  projects,
  selectedId,
  pendingCount,
  mode,
  connecting,
  startingEngine,
  liveAvailable,
  daemonStatus,
  healthVersion,
  theme,
  homeActive,
  approvalsActive,
  onHome,
  onOpen,
  onNew,
  onApprovals,
  onSettings,
  onEngine,
  onToggleTheme,
  onRetry,
  onPreview,
}: Props) {
  const connClass = startingEngine
    ? "is-starting"
    : mode === "live"
      ? "is-live"
      : mode === "preview"
        ? "is-preview"
        : "is-offline";
  const kind = engineKind(daemonStatus, liveAvailable);
  const version = healthVersion || daemonStatus?.version || "0.9.0";
  const pillKind = kind === "bundled" ? "bundled" : kind === "offline" ? "offline" : kind === "local" ? "local" : "external";

  return (
    <aside className="sidebar">
      <div className="sidebar-brand">
        <button type="button" className="sidebar-brand-btn" onClick={onHome}>
          <span className="sidebar-mark" aria-hidden="true">
            <ResearchLoopMark size={20} />
          </span>
          <span className="sidebar-brand-text">
            <strong>Research Loop</strong>
            <span className={`conn-status ${connClass}`}>
              <span className="status-dot" aria-hidden="true" />
              {connectionLabel(mode, connecting, startingEngine)}
            </span>
          </span>
        </button>
        {mode !== "live" || startingEngine ? (
          <div className="sidebar-conn-actions">
            {startingEngine ? (
              <span className="text-btn sidebar-conn-placeholder" aria-hidden="true">
                Retry
              </span>
            ) : (
              <>
                <button type="button" className="text-btn" onClick={onRetry} disabled={connecting}>
                  Retry
                </button>
                {mode !== "preview" && !liveAvailable ? (
                  <button type="button" className="text-btn" onClick={onPreview}>
                    Preview
                  </button>
                ) : null}
              </>
            )}
          </div>
        ) : null}
      </div>

      <div className="sidebar-new">
        <Button variant="primary" className="sidebar-new-btn" onClick={onNew}>
          New Research
        </Button>
      </div>

      <div className="sidebar-section">
        <div className="sidebar-section-label">
          <span>Research</span>
          <span className="mono faint">{projects.length}</span>
        </div>
        <nav className="sidebar-projects" aria-label="Research projects">
          {startingEngine && projects.length === 0 ? (
            [0, 1, 2, 3].map((index) => (
              <div key={index} className="sidebar-project sidebar-project-skeleton" aria-hidden="true">
                <span className="status-dot" />
                <span className="sidebar-project-copy">
                  <span className="sidebar-project-name">&nbsp;</span>
                  <span className="sidebar-project-meta mono">&nbsp;</span>
                </span>
              </div>
            ))
          ) : projects.length === 0 ? (
            <p className="sidebar-empty">No projects yet</p>
          ) : (
            projects.map((project) => {
              const selected = project.id === selectedId;
              return (
                <button
                  key={project.id}
                  type="button"
                  className={`sidebar-project ${selected ? "is-selected" : ""}`}
                  onClick={() => onOpen(project.id)}
                  aria-current={selected ? "page" : undefined}
                >
                  <StatusDot status={project.status} showLabel={false} />
                  <span className="sidebar-project-copy">
                    <span className="sidebar-project-name">{project.name}</span>
                    <span className="sidebar-project-meta mono">
                      {project.current_cycle} · {formatElapsed(project.elapsed_seconds)}
                    </span>
                  </span>
                </button>
              );
            })
          )}
        </nav>
      </div>

      <div className="sidebar-footer">
        <button
          type="button"
          className={`sidebar-nav-item ${homeActive ? "is-selected" : ""}`}
          onClick={onHome}
        >
          Overview
        </button>
        <button
          type="button"
          className={`sidebar-nav-item ${approvalsActive ? "is-selected" : ""}`}
          onClick={onApprovals}
        >
          <span>Approvals</span>
          {pendingCount > 0 ? <span className="count-badge">{pendingCount}</span> : null}
        </button>
        <button type="button" className="sidebar-nav-item" onClick={onSettings}>
          Settings & API Keys
        </button>
        <button type="button" className="sidebar-nav-item" onClick={onToggleTheme}>
          {theme === "dark" ? "Light theme" : "Dark theme"}
        </button>
        <button type="button" className={`engine-pill ${liveAvailable ? "is-live" : startingEngine ? "is-starting" : "is-offline"}`} onClick={onEngine}>
          <span className="status-dot" aria-hidden="true" />
          <span className="engine-pill-copy">
            <span>Engine</span>
            <span className="mono">
              v{String(version).replace(/^v/, "")} · {pillKind}
            </span>
          </span>
        </button>
      </div>
    </aside>
  );
}
