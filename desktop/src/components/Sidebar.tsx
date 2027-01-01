import type { ConnectionMode, ProjectSummary } from "../api/types";
import { formatElapsed } from "../lib/format";
import { StatusDot } from "./StatusDot";
import { Button } from "./spectrum/Button";

interface Props {
  projects: ProjectSummary[];
  selectedId: string | null;
  pendingCount: number;
  mode: ConnectionMode;
  connecting: boolean;
  liveAvailable: boolean;
  theme: "dark" | "light";
  homeActive: boolean;
  approvalsActive: boolean;
  onHome: () => void;
  onOpen: (id: string) => void;
  onNew: () => void;
  onApprovals: () => void;
  onSettings: () => void;
  onToggleTheme: () => void;
  onRetry: () => void;
  onPreview: () => void;
}

function connectionLabel(mode: ConnectionMode, connecting: boolean): string {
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
  liveAvailable,
  theme,
  homeActive,
  approvalsActive,
  onHome,
  onOpen,
  onNew,
  onApprovals,
  onSettings,
  onToggleTheme,
  onRetry,
  onPreview,
}: Props) {
  const connClass = mode === "live" ? "is-live" : mode === "preview" ? "is-preview" : "is-offline";

  return (
    <aside className="sidebar">
      <div className="sidebar-brand">
        <button type="button" className="sidebar-brand-btn" onClick={onHome}>
          <span className="sidebar-mark" aria-hidden="true">
            R
          </span>
          <span className="sidebar-brand-text">
            <strong>Research Loop</strong>
            <span className={`conn-status ${connClass}`}>
              <span className="status-dot" aria-hidden="true" />
              {connectionLabel(mode, connecting)}
            </span>
          </span>
        </button>
        {mode !== "live" ? (
          <div className="sidebar-conn-actions">
            <button type="button" className="text-btn" onClick={onRetry} disabled={connecting}>
              Retry
            </button>
            {mode !== "preview" && !liveAvailable ? (
              <button type="button" className="text-btn" onClick={onPreview}>
                Preview
              </button>
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="sidebar-new">
        <Button variant="primary" className="sidebar-new-btn" onClick={onNew}>
          + New Research
        </Button>
      </div>

      <div className="sidebar-section">
        <div className="sidebar-section-label">
          <span>Research</span>
          <span className="mono faint">{projects.length}</span>
        </div>
        <nav className="sidebar-projects" aria-label="Research projects">
          {projects.length === 0 ? (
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
      </div>
    </aside>
  );
}
