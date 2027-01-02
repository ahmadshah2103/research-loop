import { useEffect, useState } from "react";
import type { DaemonStatus } from "../api/types";
import { engineKind } from "../lib/tauri";
import { Button } from "./geist/Button";
import { Dialog } from "./geist/Dialog";

interface Props {
  open: boolean;
  status: DaemonStatus | null;
  version: string | null;
  live: boolean;
  logs: string[];
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onRestart: () => Promise<void>;
  onConnect: () => Promise<boolean>;
  onLoadLogs: () => Promise<string[]>;
}

export function EngineDrawer({
  open,
  status,
  version,
  live,
  logs,
  busy,
  error,
  onClose,
  onRestart,
  onConnect,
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
      {error ? <p className="muted">{error}</p> : null}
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
        <Button variant="secondary" disabled={busy} onClick={() => void onConnect()}>
          Use live daemon
        </Button>
        <Button variant="secondary" disabled={busy} onClick={() => void onRestart()}>
          Restart engine
        </Button>
        <Button
          variant="ghost"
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
