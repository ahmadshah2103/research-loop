import type { Escalation, EscalationDecision, ProjectSummary } from "../api/types";
import { formatTimestamp } from "../lib/format";
import { Button } from "./spectrum/Button";

interface Props {
  escalations: Escalation[];
  projects: ProjectSummary[];
  busyAction: string | null;
  onResolve: (id: string, decision: EscalationDecision) => void;
}

function projectLabel(projects: ProjectSummary[], projectId: string | null): string {
  if (!projectId) {
    return "All projects";
  }
  return projects.find((project) => project.id === projectId)?.name ?? projectId;
}

function actionLabel(action: string): string {
  return action.replaceAll("_", " ").replace(/^\w/, (letter) => letter.toUpperCase());
}

export function EscalationsPanel({ escalations, projects, busyAction, onResolve }: Props) {
  const pending = escalations.filter((item) => item.status === "pending");
  if (pending.length === 0) {
    return null;
  }

  return (
    <section className="escalations-banner" aria-labelledby="escalations-title">
      <div className="escalations-head">
        <div>
          <h2 id="escalations-title">Pending MCP approvals</h2>
          <p className="muted">
            External agents cannot delete projects, reset state, or change keys until you decide here.
          </p>
        </div>
        <span className="count-badge is-alert">{pending.length}</span>
      </div>
      <ul className="escalation-list">
        {pending.map((item) => (
          <li className="escalation-item" key={item.id}>
            <div>
              <strong>{actionLabel(item.action)}</strong>
              <p>{item.reason || "No reason provided."}</p>
              <p className="detail">
                {item.caller} · {projectLabel(projects, item.project_id)} · {formatTimestamp(item.created_at)}
              </p>
            </div>
            <div className="row-actions">
              <Button variant="secondary" disabled={busyAction !== null} onClick={() => onResolve(item.id, "approve")}>
                Approve
              </Button>
              <Button variant="quiet" disabled={busyAction !== null} onClick={() => onResolve(item.id, "deny")}>
                Deny
              </Button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
