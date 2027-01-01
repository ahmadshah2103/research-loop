import type { ProjectStatus } from "../api/types";
import { statusLabel } from "../lib/format";
import { StatusLight, type StatusLightVariant } from "./spectrum/StatusLight";

const VARIANT: Record<ProjectStatus, StatusLightVariant> = {
  running: "positive",
  paused: "notice",
  stopped: "neutral",
  errored: "negative",
  completed: "positive",
};

export function StatusBadge({ status }: { status: ProjectStatus }) {
  return (
    <StatusLight variant={VARIANT[status]} role="status">
      {statusLabel(status)}
    </StatusLight>
  );
}
