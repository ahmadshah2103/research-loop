import { useEffect, useState } from "react";
import type { DaemonStatus } from "../api/types";
import { engineKind } from "../lib/tauri";
import { Button } from "./spectrum/Button";
import { Dialog } from "./spectrum/Dialog";

interface Props {
  open: boolean;
  status: DaemonStatus | null;
  version: string | null;
  live: boolean;
  logs: string[];
  busy: boolean;
  onClose: () => void;
  onRestart: () => Promise<void>;
  onLoadLogs: () => Promise<string[]>;
}

export function EngineDrawer({
  open,
  status,
  version,
  live,
  logs,
  busy,
  onClose,
  onRestart,
  onLoadLogs,
}: Props) {
  const [showLogs, setShowLogs] = useState(false);
  const kind = engineKind(status, live);
  const label = version ? `v${version.replace(/^v/, "")}` : "engine";

  useEffect(() => {
    if (!open) {
      setShowLogs(false);
    }
  }, [open]);

  return (
    <Dialog open={open} title="Engine" labelledBy="engine-title" variant="drawer" onClose={onClose}>
      <p className="muted">
        {status?.message || (live ? "Local engine is reachable." : "Local engine is not reachable.")}
      </p>
      <dl className="engine-meta">
        <div>
          <dt>Status</dt>
          <dd>{live ? "Running" : status?.starting ? "Starting" : "Offline"}</dd>
        </div>
        <div>
          <dt>Version</dt>
          <dd className="mono">{label}</dd>
        </div>
        <div>
          <dt>Source</dt>
          <dd>{kind}</dd>
        </div>
      </dl>
      <div className="actions engine-actions">
        <Button variant="secondary" disabled={busy} onClick={() => void onRestart()}>
          Restart engine
        </Button>
        <Button
          variant="quiet"
          onClick={async () => {
            await onLoadLogs();
            setShowLogs(true);
          }}
        >
          Engine logs
        </Button>
      </div>
      {showLogs ? (
        <pre className="engine-logs">{logs.length ? logs.join("\n") : "No engine logs yet."}</pre>
      ) : null}
      <div className="actions">
        <Button variant="secondary" onClick={onClose}>
          Done
        </Button>
      </div>
    </Dialog>
  );
}
