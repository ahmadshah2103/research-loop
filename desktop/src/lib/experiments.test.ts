import { describe, expect, it } from "vitest";
import { normalizeExperiments } from "../api/normalize";
import { filterExperimentRuns, formatMetricPair, parseExperimentSpec, specFromQuickForm } from "./experiments";
import type { ExperimentRun } from "../api/types";

const RUNS: ExperimentRun[] = [
  {
    run_id: "run_a",
    spec_id: "s1",
    hypothesis: "winner",
    status: "frontier",
    git_sha: "abc",
    started_at: "",
    ended_at: "",
    wall_sec: 1,
    cpu_sec: 1,
    exit_code: 0,
    baseline_metrics: { recall: 0.8 },
    candidate_metrics: { recall: 0.93 },
    is_frontier: true,
    verdict_reason: "ok",
    hardware_meta: {},
    artifact_dir: "",
  },
  {
    run_id: "run_b",
    spec_id: "s2",
    hypothesis: "dead",
    status: "falsified",
    git_sha: "abc",
    started_at: "",
    ended_at: "",
    wall_sec: 1,
    cpu_sec: 1,
    exit_code: 0,
    baseline_metrics: { recall: 0.8 },
    candidate_metrics: { recall: 0.6 },
    is_frontier: false,
    verdict_reason: "threshold",
    hardware_meta: {},
    artifact_dir: "",
  },
];

describe("experiment helpers", () => {
  it("filters frontier and falsified rows", () => {
    expect(filterExperimentRuns(RUNS, "all")).toHaveLength(2);
    expect(filterExperimentRuns(RUNS, "frontier").map((run) => run.run_id)).toEqual(["run_a"]);
    expect(filterExperimentRuns(RUNS, "falsified").map((run) => run.run_id)).toEqual(["run_b"]);
  });

  it("formats measured metrics against baseline", () => {
    expect(formatMetricPair({ recall: 0.93 }, { recall: 0.8 })).toBe("recall 0.93 vs 0.8");
  });

  it("parses a spec JSON object and a quick command form", () => {
    const spec = parseExperimentSpec(
      JSON.stringify({
        id: "exp1",
        hypothesis: "candidate wins",
        target_dir: "/tmp/lab",
        baseline_cmd: "python baseline.py",
        candidate_cmd: "python candidate.py",
        metrics: [{ name: "recall", direction: "higher", threshold: 0.9 }],
      }),
    );
    expect(spec.metrics[0]?.threshold).toBe(0.9);
    const quick = specFromQuickForm({
      hypothesis: "quick",
      targetDir: "/tmp/lab",
      baselineCmd: "python b.py",
      candidateCmd: "python c.py",
      metricName: "latency_ms",
      direction: "lower",
      threshold: "20",
    });
    expect(quick.metrics[0]?.direction).toBe("lower");
    expect(quick.metrics[0]?.threshold).toBe(20);
  });
});

describe("normalizeExperiments", () => {
  it("fills summary counts from the ledger payload", () => {
    const payload = normalizeExperiments({
      runs: RUNS,
      frontier: [RUNS[0]],
      summary: { total: 2, frontier: 1, falsified: 1, blocked: 0 },
    });
    expect(payload.summary.total).toBe(2);
    expect(payload.frontier[0]?.run_id).toBe("run_a");
    expect(payload.runs[1]?.status).toBe("falsified");
  });
});
