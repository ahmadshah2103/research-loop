import type { Escalation, EscalationDecision, ProjectSummary } from "../api/types";
import { EscalationsPanel } from "../components/EscalationsPanel";
import { StatusDot } from "../components/StatusDot";
import { ActionButton } from "../components/geist/Button";
import { InlineAlert } from "../components/geist/InlineAlert";
import { TableView } from "../components/geist/TableView";
import {
  canContinue,
  canStart,
  canStop,
  formatElapsed,
  formatErrorRate,
  formatTokens,
} from "../lib/format";

interface Props {
  projects: ProjectSummary[];
  escalations: Escalation[];
  busyAction: string | null;
  hasLlmKey: boolean;
  preview: boolean;
  approvalsOnly?: boolean;
  onOpen: (id: string) => void;
  onStart: (id: string) => void;
  onStop: (id: string) => void;
  onContinue: (id: string) => void;
  onResolveEscalation: (id: string, decision: EscalationDecision) => void;
}

function quickAction(project: ProjectSummary): "start" | "stop" | "continue" | null {
  if (canStop(project.status) && project.status === "running") {
    return "stop";
  }
  if (canContinue(project.status) && project.status === "paused") {
    return "continue";
  }
  if (canStart(project.status)) {
    return "start";
  }
  if (canStop(project.status)) {
    return "stop";
  }
  if (canContinue(project.status)) {
    return "continue";
  }
  return null;
}

export function HomeView({
  projects,
  escalations,
  busyAction,
  hasLlmKey,
  preview,
  approvalsOnly = false,
  onOpen,
  onStart,
  onStop,
  onContinue,
  onResolveEscalation,
}: Props) {
  const pending = escalations.filter((item) => item.status === "pending");

  return (
    <section className="canvas-page">
      <header className="canvas-topbar">
        <div className="canvas-title">
          <h1>{approvalsOnly ? "Approvals" : "Research"}</h1>
          <p className="muted">
            {approvalsOnly
              ? "Pending MCP safety requests stay queued until you approve or deny them."
              : `${projects.length} project${projects.length === 1 ? "" : "s"}`}
          </p>
        </div>
      </header>

      <div className="canvas-body">
        {!hasLlmKey && projects.length > 0 ? (
          <InlineAlert variant="neutral" heading="API key required">
            Add a Gemini or OpenAI-compatible API key in Settings to start runs.
          </InlineAlert>
        ) : null}

        <EscalationsPanel
          escalations={escalations}
          projects={projects}
          busyAction={busyAction}
          onResolve={onResolveEscalation}
        />

        {approvalsOnly && pending.length === 0 ? (
          <div className="empty">No pending MCP escalations.</div>
        ) : null}

        {approvalsOnly ? null : (
          <TableView
            isEmpty={projects.length === 0}
            empty={
              <div className="empty">
                {preview
                  ? "Preview mode stays empty. Connect the local engine to create a real project."
                  : hasLlmKey
                    ? "No research projects yet. Create your first project from the sidebar."
                    : "No research projects yet. Add an API key, then create your first project."}
              </div>
            }
          >
            <table className="projects">
              <thead>
                <tr>
                  <th>Status</th>
                  <th>Topic</th>
                  <th className="col-secondary">Cycle</th>
                  <th className="col-secondary">Time</th>
                  <th className="col-secondary">Tokens</th>
                  <th className="col-secondary">Error rate</th>
                  <th>Blockers</th>
                  <th className="col-action">Quick Action</th>
                </tr>
              </thead>
              <tbody>
                {projects.map((project) => {
                  const action = quickAction(project);
                  const locked = !hasLlmKey || preview;
                  return (
                    <tr key={project.id} onClick={() => onOpen(project.id)}>
                      <td>
                        <StatusDot status={project.status} />
                      </td>
                      <td>
                        <button
                          type="button"
                          className="project-name-btn"
                          onClick={(event) => {
                            event.stopPropagation();
                            onOpen(project.id);
                          }}
                        >
                          <span className="project-name">
                            <strong>{project.name}</strong>
                            <span>{project.topic || "No topic yet"}</span>
                          </span>
                        </button>
                      </td>
                      <td className="mono col-secondary">{project.current_cycle}</td>
                      <td className="mono col-secondary">{formatElapsed(project.elapsed_seconds)}</td>
                      <td className="mono col-secondary">{formatTokens(project.tokens_burned)}</td>
                      <td className="mono col-secondary">{formatErrorRate(project.error_rate)}</td>
                      <td className="mono">
                        {project.blockers.length > 0 ? (
                          <span className="blocker-count">{project.blockers.length}</span>
                        ) : (
                          <span className="faint">0</span>
                        )}
                      </td>
                      <td className="col-action">
                        <div className="row-actions">
                          {action === "start" ? (
                            <ActionButton
                              disabled={busyAction !== null || locked}
                              onClick={(event) => {
                                event.stopPropagation();
                                onStart(project.id);
                              }}
                            >
                              Start
                            </ActionButton>
                          ) : null}
                          {action === "stop" ? (
                            <ActionButton
                              disabled={busyAction !== null}
                              onClick={(event) => {
                                event.stopPropagation();
                                onStop(project.id);
                              }}
                            >
                              Stop
                            </ActionButton>
                          ) : null}
                          {action === "continue" ? (
                            <ActionButton
                              disabled={busyAction !== null || locked}
                              onClick={(event) => {
                                event.stopPropagation();
                                onContinue(project.id);
                              }}
                            >
                              Continue
                            </ActionButton>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </TableView>
        )}
      </div>
    </section>
  );
}
