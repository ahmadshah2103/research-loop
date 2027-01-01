import type { Escalation, EscalationDecision, ProjectSummary } from "../api/types";
import { EscalationsPanel } from "../components/EscalationsPanel";
import { StatusBadge } from "../components/StatusBadge";
import { ActionButton, Button } from "../components/spectrum/Button";
import { InlineAlert } from "../components/spectrum/InlineAlert";
import { StatusLight } from "../components/spectrum/StatusLight";
import { TableView } from "../components/spectrum/TableView";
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
  onOpen: (id: string) => void;
  onNew: () => void;
  onStart: (id: string) => void;
  onStop: (id: string) => void;
  onContinue: (id: string) => void;
  onResolveEscalation: (id: string, decision: EscalationDecision) => void;
}

export function HomeView({
  projects,
  escalations,
  busyAction,
  hasLlmKey,
  preview,
  onOpen,
  onNew,
  onStart,
  onStop,
  onContinue,
  onResolveEscalation,
}: Props) {
  return (
    <section>
      <div className="page-head">
        <div>
          <h1>Research projects</h1>
          <p>Each row is a live 24/7 loop. Open a project to inspect searches, sources, and blockers.</p>
        </div>
        <Button variant="accent" onClick={onNew}>
          New Research
        </Button>
      </div>
      {!hasLlmKey && !preview ? (
        <InlineAlert variant="notice" heading="API key required">
          Add a Gemini or OpenAI-compatible API key to start runs.
        </InlineAlert>
      ) : null}
      <EscalationsPanel
        escalations={escalations}
        projects={projects}
        busyAction={busyAction}
        onResolve={onResolveEscalation}
      />
      <TableView
        isEmpty={projects.length === 0}
        empty={<div className="empty">No research projects yet. Create one to start a loop.</div>}
      >
        <table className="projects">
          <thead>
            <tr>
              <th>Project</th>
              <th>Status</th>
              <th>Cycle / stage</th>
              <th>Elapsed</th>
              <th>Tokens</th>
              <th>Error rate</th>
              <th>Blockers</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {projects.map((project) => (
              <tr key={project.id} onClick={() => onOpen(project.id)}>
                <td>
                  <div className="project-name">
                    <strong>{project.name}</strong>
                    <span>{project.topic || "No topic yet"}</span>
                  </div>
                </td>
                <td>
                  <StatusBadge status={project.status} />
                </td>
                <td className="mono">
                  {project.current_cycle} · {project.current_stage}
                </td>
                <td className="mono">{formatElapsed(project.elapsed_seconds)}</td>
                <td className="mono">{formatTokens(project.tokens_burned)}</td>
                <td className="mono">{formatErrorRate(project.error_rate)}</td>
                <td>
                  {project.blockers.length > 0 ? (
                    <StatusLight variant="negative">{project.blockers.length}</StatusLight>
                  ) : (
                    <span className="faint">0</span>
                  )}
                </td>
                <td>
                  <div className="row-actions" onClick={(event) => event.stopPropagation()}>
                    <ActionButton
                      disabled={!canStart(project.status) || busyAction !== null || (!hasLlmKey && !preview)}
                      onClick={() => onStart(project.id)}
                    >
                      Start
                    </ActionButton>
                    <ActionButton
                      disabled={!canStop(project.status) || busyAction !== null}
                      onClick={() => onStop(project.id)}
                    >
                      Stop
                    </ActionButton>
                    <ActionButton
                      disabled={!canContinue(project.status) || busyAction !== null || (!hasLlmKey && !preview)}
                      onClick={() => onContinue(project.id)}
                    >
                      Continue
                    </ActionButton>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableView>
    </section>
  );
}
