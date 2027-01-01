import type { ProjectStatus } from "../api/types";
import { statusLabel } from "../lib/format";
import { Badge, type BadgeTone } from "./geist/Badge";

interface Props {
  status: ProjectStatus;
  showLabel?: boolean;
}

function toneFor(status: ProjectStatus): BadgeTone {
  if (status === "running") {
    return "running";
  }
  if (status === "completed") {
    return "done";
  }
  if (status === "errored") {
    return "blocked";
  }
  return "idle";
}

export function StatusDot({ status, showLabel = true }: Props) {
  if (showLabel) {
    return (
      <span className={`status-dot-wrap status-dot-wrap--${status}`} role="status">
        <Badge tone={toneFor(status)}>{statusLabel(status)}</Badge>
      </span>
    );
  }
  return (
    <span className={`status-dot-wrap status-dot-wrap--${status}`} role="status">
      <span className="status-dot" aria-hidden="true" />
      <span className="sr-only">{statusLabel(status)}</span>
    </span>
  );
}
