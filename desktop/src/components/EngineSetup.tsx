import { ResearchLoopMark } from "./ResearchLoopMark";
import { Button } from "./geist/Button";
import { InlineAlert } from "./geist/InlineAlert";

interface Props {
  busy: boolean;
  error: string | null;
  diagnostics: string[];
  onRetry: () => void;
  onPreview: () => void;
}

export function EngineSetup({ busy, error, diagnostics, onRetry, onPreview }: Props) {
  return (
    <section className="first-run">
      <ResearchLoopMark className="first-run-mark" size={40} title="Research Loop" />
      <p className="first-run-kicker">Local engine</p>
      <h1>Connect the local engine to begin</h1>
      <p className="muted">
        Research Loop keeps projects on this machine. The window stays empty until the engine is
        reachable, then you can add an API key and create the first project.
      </p>
      {error ? (
        <InlineAlert variant="negative" heading="Engine did not start">
          {error}
        </InlineAlert>
      ) : (
        <InlineAlert variant="neutral" heading="Engine offline">
          The local engine is not reachable on 127.0.0.1:8765.
        </InlineAlert>
      )}
      {diagnostics.length > 0 ? (
        <pre className="engine-logs">{diagnostics.slice(-8).join("\n")}</pre>
      ) : null}
      <div className="actions first-run-actions">
        <Button variant="primary" disabled={busy} onClick={onRetry}>
          {busy ? "Starting…" : "Use live daemon"}
        </Button>
        <Button variant="ghost" disabled={busy} onClick={onPreview}>
          Preview the empty UI
        </Button>
      </div>
    </section>
  );
}
