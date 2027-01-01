import type { ExperimentRun, ExperimentSpecInput } from "../api/types";

export type ExperimentFilter = "all" | "frontier" | "falsified";

export function filterExperimentRuns(runs: ExperimentRun[], filter: ExperimentFilter): ExperimentRun[] {
  if (filter === "frontier") {
    return runs.filter((run) => run.is_frontier || run.status === "frontier");
  }
  if (filter === "falsified") {
    return runs.filter((run) => run.status === "falsified");
  }
  return runs;
}

export function formatMetricPair(
  candidate: Record<string, number>,
  baseline: Record<string, number>,
): string {
  const names = Array.from(new Set([...Object.keys(candidate), ...Object.keys(baseline)])).sort();
  if (names.length === 0) {
    return "—";
  }
  return names
    .map((name) => {
      const next = candidate[name];
      const prior = baseline[name];
      const left = next == null ? "—" : String(next);
      const right = prior == null ? "—" : String(prior);
      return `${name} ${left} vs ${right}`;
    })
    .join(" · ");
}

export function parseExperimentSpec(text: string): ExperimentSpecInput {
  const parsed = JSON.parse(text) as unknown;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Experiment spec must be a JSON object.");
  }
  const record = parsed as Record<string, unknown>;
  const metrics = Array.isArray(record.metrics) ? record.metrics : [];
  return {
    id: String(record.id ?? "").trim(),
    hypothesis: String(record.hypothesis ?? "").trim(),
    target_dir: String(record.target_dir ?? "").trim(),
    baseline_cmd: String(record.baseline_cmd ?? "").trim(),
    candidate_cmd: String(record.candidate_cmd ?? "").trim(),
    metrics: metrics.map((item) => {
      const metric = item && typeof item === "object" ? (item as Record<string, unknown>) : {};
      const direction = String(metric.direction ?? "higher") === "lower" ? "lower" : "higher";
      const threshold = metric.threshold;
      return {
        name: String(metric.name ?? "").trim(),
        direction,
        threshold: typeof threshold === "number" ? threshold : threshold == null || threshold === "" ? null : Number(threshold),
      };
    }),
    timeout_sec: record.timeout_sec == null ? 120 : Number(record.timeout_sec),
    max_memory_mb: record.max_memory_mb == null ? 2048 : Number(record.max_memory_mb),
    seed: record.seed == null ? 42 : Number(record.seed),
  };
}

export function specFromQuickForm(input: {
  hypothesis: string;
  targetDir: string;
  baselineCmd: string;
  candidateCmd: string;
  metricName: string;
  direction: "higher" | "lower";
  threshold: string;
}): ExperimentSpecInput {
  const threshold = input.threshold.trim() ? Number(input.threshold) : null;
  return {
    id: `exp_${Date.now().toString(36)}`,
    hypothesis: input.hypothesis.trim(),
    target_dir: input.targetDir.trim(),
    baseline_cmd: input.baselineCmd.trim(),
    candidate_cmd: input.candidateCmd.trim(),
    metrics: [
      {
        name: input.metricName.trim() || "score",
        direction: input.direction,
        threshold: threshold != null && Number.isFinite(threshold) ? threshold : null,
      },
    ],
    timeout_sec: 120,
    max_memory_mb: 2048,
    seed: 42,
  };
}
