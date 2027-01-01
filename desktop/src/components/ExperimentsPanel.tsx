import { useEffect, useMemo, useState, type FormEvent } from "react";
import { createClient } from "../api/client";
import type { ExperimentRun, ExperimentsResponse } from "../api/types";
import {
  filterExperimentRuns,
  formatMetricPair,
  parseExperimentSpec,
  specFromQuickForm,
  type ExperimentFilter,
} from "../lib/experiments";
import { Badge } from "./geist/Badge";
import { Button } from "./geist/Button";
import { InlineAlert } from "./geist/InlineAlert";

interface Props {
  projectId: string;
  preview: boolean;
}

const EMPTY_FORM = {
  hypothesis: "",
  targetDir: "",
  baselineCmd: "",
  candidateCmd: "",
  metricName: "score",
  direction: "higher" as "higher" | "lower",
  threshold: "",
  specJson: "",
};

export function ExperimentsPanel({ projectId, preview }: Props) {
  const client = useMemo(() => createClient(preview ? "preview" : "live"), [preview]);
  const [payload, setPayload] = useState<ExperimentsResponse | null>(null);
  const [filter, setFilter] = useState<ExperimentFilter>("all");
  const [form, setForm] = useState(EMPTY_FORM);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    void client
      .listExperiments(projectId)
      .then((next) => {
        if (!cancelled) {
          setPayload(next);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Could not load experiments.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [client, projectId]);

  const rows = filterExperimentRuns(payload?.runs ?? [], filter);
  const summary = payload?.summary;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const spec = form.specJson.trim()
        ? parseExperimentSpec(form.specJson)
        : specFromQuickForm(form);
      if (!spec.hypothesis || !spec.target_dir || !spec.baseline_cmd || !spec.candidate_cmd) {
        throw new Error("Hypothesis, target dir, baseline command, and candidate command are required.");
      }
      const next = await client.runExperiment(projectId, spec);
      setPayload(next);
      setForm(EMPTY_FORM);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Experiment failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="experiments-stack">
      <div className="telemetry-bar experiment-summary" aria-label="Experiment summary">
        <SummaryItem label="Total Runs" value={String(summary?.total ?? 0)} />
        <SummaryItem label="Frontier Winners" value={String(summary?.frontier ?? 0)} />
        <SummaryItem label="Falsified" value={String(summary?.falsified ?? 0)} />
        <SummaryItem label="Blocked" value={String(summary?.blocked ?? 0)} />
      </div>

      <div className="experiment-toolbar">
        <div className="filter-toggle" role="group" aria-label="Filter experiment runs">
          {(["all", "frontier", "falsified"] as const).map((item) => (
            <button
              key={item}
              type="button"
              className={`geist-tab ${filter === item ? "is-selected" : ""}`}
              onClick={() => setFilter(item)}
            >
              {item === "all" ? "All" : item === "frontier" ? "Frontier" : "Falsified"}
            </button>
          ))}
        </div>
      </div>

      {error ? (
        <InlineAlert variant="negative" heading="Experiment">
          {error}
        </InlineAlert>
      ) : null}

      {rows.length === 0 ? (
        <div className="empty">No experiment runs in this view yet.</div>
      ) : (
        <div className="geist-table-view">
          <table className="projects experiments">
            <thead>
              <tr>
                <th>Run ID</th>
                <th>Hypothesis</th>
                <th>Status</th>
                <th>Measured vs Baseline</th>
                <th>Wall / CPU</th>
                <th>Git SHA</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((run) => (
                <ExperimentRow key={run.run_id} run={run} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <form className="experiment-form" onSubmit={(event) => void submit(event)}>
        <h2>New Experiment</h2>
        <p className="muted">Paste a spec JSON, or fill the quick command fields against a local target dir.</p>
        <div className="field">
          <label htmlFor="experiment-spec">Spec JSON</label>
          <textarea
            id="experiment-spec"
            value={form.specJson}
            onChange={(event) => setForm((current) => ({ ...current, specJson: event.target.value }))}
            placeholder='{"id":"exp1","hypothesis":"...","target_dir":"/path","baseline_cmd":"...","candidate_cmd":"...","metrics":[{"name":"score","direction":"higher"}]}'
          />
        </div>
        <div className="experiment-quick-grid">
          <div className="field">
            <label htmlFor="experiment-hypothesis">Hypothesis</label>
            <input
              id="experiment-hypothesis"
              value={form.hypothesis}
              onChange={(event) => setForm((current) => ({ ...current, hypothesis: event.target.value }))}
            />
          </div>
          <div className="field">
            <label htmlFor="experiment-target">Target dir</label>
            <input
              id="experiment-target"
              value={form.targetDir}
              onChange={(event) => setForm((current) => ({ ...current, targetDir: event.target.value }))}
            />
          </div>
          <div className="field">
            <label htmlFor="experiment-baseline">Baseline command</label>
            <input
              id="experiment-baseline"
              value={form.baselineCmd}
              onChange={(event) => setForm((current) => ({ ...current, baselineCmd: event.target.value }))}
            />
          </div>
          <div className="field">
            <label htmlFor="experiment-candidate">Candidate command</label>
            <input
              id="experiment-candidate"
              value={form.candidateCmd}
              onChange={(event) => setForm((current) => ({ ...current, candidateCmd: event.target.value }))}
            />
          </div>
          <div className="field">
            <label htmlFor="experiment-metric">Metric</label>
            <input
              id="experiment-metric"
              value={form.metricName}
              onChange={(event) => setForm((current) => ({ ...current, metricName: event.target.value }))}
            />
          </div>
          <div className="field">
            <label htmlFor="experiment-threshold">Threshold</label>
            <input
              id="experiment-threshold"
              value={form.threshold}
              onChange={(event) => setForm((current) => ({ ...current, threshold: event.target.value }))}
            />
          </div>
        </div>
        <div className="actions">
          <Button variant="primary" type="submit" disabled={busy}>
            {busy ? "Running…" : "Run experiment"}
          </Button>
        </div>
      </form>
    </div>
  );
}

function SummaryItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="telemetry-item">
      <span>{label}</span>
      <strong className="mono">{value}</strong>
    </div>
  );
}

function experimentTone(status: ExperimentRun["status"]): "green" | "amber" | "red" | "neutral" {
  if (status === "frontier" || status === "passed") {
    return "green";
  }
  if (status === "falsified") {
    return "amber";
  }
  if (status === "error" || status === "timeout" || status === "blocked_approval") {
    return "red";
  }
  return "neutral";
}

function ExperimentRow({ run }: { run: ExperimentRun }) {
  return (
    <tr>
      <td className="mono">{run.run_id}</td>
      <td>{run.hypothesis || "Untitled hypothesis"}</td>
      <td>
        <Badge tone={experimentTone(run.status)}>{run.status.replace("_", " ")}</Badge>
      </td>
      <td className="mono">{formatMetricPair(run.candidate_metrics, run.baseline_metrics)}</td>
      <td className="mono">
        {run.wall_sec.toFixed(2)}s / {run.cpu_sec.toFixed(2)}s
      </td>
      <td className="mono">{run.git_sha ? run.git_sha.slice(0, 8) : "—"}</td>
    </tr>
  );
}
