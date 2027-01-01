import type { ConnectionMode } from "../api/types";
import { ActionButton } from "./spectrum/Button";
import { StatusLight } from "./spectrum/StatusLight";

interface Props {
  mode: ConnectionMode;
  liveAvailable: boolean;
  connecting: boolean;
  onRetry: () => void;
  onPreview: () => void;
}

export function ConnectionBar({ mode, liveAvailable, connecting, onRetry, onPreview }: Props) {
  const label =
    mode === "live"
      ? "Daemon connected"
      : mode === "preview"
        ? "Preview sample data"
        : connecting
          ? "Connecting…"
          : "Daemon offline";
  const variant = mode === "live" ? "positive" : mode === "preview" ? "notice" : "negative";

  return (
    <div className="conn">
      <StatusLight variant={variant} role="status">
        {label}
      </StatusLight>
      {mode !== "live" ? (
        <ActionButton onClick={onRetry} disabled={connecting}>
          Retry live
        </ActionButton>
      ) : null}
      {mode !== "preview" && !liveAvailable ? (
        <ActionButton onClick={onPreview}>Preview</ActionButton>
      ) : null}
    </div>
  );
}
