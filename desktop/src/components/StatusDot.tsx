import type { ProjectStatus } from "../api/types";
import { statusLabel } from "../lib/format";

interface Props {
  status: ProjectStatus;
  showLabel?: boolean;
}

export function StatusDot({ status, showLabel = true }: Props) {
  return (
    <span className={`status-dot-wrap status-dot-wrap--${status}`} role="status">
      <span className="status-dot" aria-hidden="true" />
      {showLabel ? <span className="status-dot-label">{statusLabel(status)}</span> : <span className="sr-only">{statusLabel(status)}</span>}
    </span>
  );
}
