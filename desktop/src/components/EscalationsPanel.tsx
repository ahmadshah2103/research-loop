import type { Escalation, EscalationDecision, ProjectSummary } from "../api/types";
import { formatTimestamp } from "../lib/format";
import { Button } from "./spectrum/Button";
import { InlineAlert } from "./spectrum/InlineAlert";
import { StatusLight } from "./spectrum/StatusLight";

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

export function EscalationsPanel({ escalations, projects, busyAction, onResolve }: Props) {
  const pending = escalations.filter((item) => item.status === "pending");
  if (pending.length === 0) {
    return null;
  }

  return (
    <section className="panel escalations" aria-labelledby="escalations-title">
      <div className="escalations-head">
        <div>
          <h2 id="escalations-title">Pending agent approvals</h2>
          <p className="muted">
            External MCP agents cannot delete projects, reset state, or change keys until you approve
            the request here.
          </p>
        </div>
        <StatusLight variant="negative" role="status">
          {pending.length} pending
        </StatusLight>
      </div>
      <div className="escalation-list">
        {pending.map((item) => (
          <InlineAlert
            key={item.id}
            variant="negative"
            heading={item.action.replaceAll("_", " ").replace(/^\w/, (letter) => letter.toUpperCase())}
            action={
              <div className="row-actions">
                <Button
                  variant="primary"
                  disabled={busyAction !== null}
                  onClick={() => onResolve(item.id, "approve")}
                >
                  Approve
                </Button>
                <Button
                  variant="negative"
                  disabled={busyAction !== null}
                  onClick={() => onResolve(item.id, "deny")}
                >
                  Deny
                </Button>
              </div>
            }
          >
            <p>{item.reason || "No reason provided."}</p>
            <p className="detail">
              {item.caller} · {projectLabel(projects, item.project_id)} · {formatTimestamp(item.created_at)}
            </p>
          </InlineAlert>
        ))}
      </div>
    </section>
  );
}
