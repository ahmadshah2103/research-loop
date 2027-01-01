import { useMemo, useState } from "react";
import type { KnowledgeEntry, ProjectDetail, SearchHit } from "../api/types";
import { ExperimentsPanel } from "../components/ExperimentsPanel";
import { StatusDot } from "../components/StatusDot";
import { Button } from "../components/spectrum/Button";
import { InlineAlert } from "../components/spectrum/InlineAlert";
import { Tabs } from "../components/spectrum/Tabs";
import {
  canContinue,
  canStart,
  canStop,
  formatElapsed,
  formatErrorRate,
  formatTimestamp,
  formatTokens,
} from "../lib/format";
import { renderSafeMarkdown } from "../lib/knowledge";
import { hostnameOf, safeHttpUrl } from "../lib/urls";

const TABS = [
  { id: "overview", label: "Overview & Report" },
  { id: "searches", label: "Searches & Sources" },
  { id: "beliefs", label: "Beliefs" },
  { id: "tensions", label: "Tensions" },
  { id: "analogies", label: "Analogies" },
  { id: "dead_ends", label: "Dead Ends" },
  { id: "discoveries", label: "Discoveries" },
  { id: "experiments", label: "Experiments" },
  { id: "blockers", label: "Blockers" },
] as const;

type TabId = (typeof TABS)[number]["id"];

interface Props {
  project: ProjectDetail;
  busyAction: string | null;
  hasLlmKey: boolean;
  preview: boolean;
  onStart: () => void;
  onStop: () => void;
  onContinue: () => void;
}

export function ProjectDetailView({
  project,
  busyAction,
  hasLlmKey,
  preview,
  onStart,
  onStop,
  onContinue,
}: Props) {
  const [tab, setTab] = useState<TabId>("overview");
  const telemetry = project.telemetry;
  const problems = useMemo(() => {
    const items = [...project.blockers];
    if (project.last_error) {
      items.unshift(project.last_error);
    }
    return items;
  }, [project.blockers, project.last_error]);

  const startEnabled = canStart(project.status) && busyAction === null && (hasLlmKey || preview);
  const continueEnabled = canContinue(project.status) && busyAction === null && (hasLlmKey || preview);
  const stopEnabled = canStop(project.status) && busyAction === null;
  const primaryAction =
    project.status === "paused" ? "continue" : canStart(project.status) ? "start" : canStop(project.status) ? "stop" : null;

  return (
    <section className="canvas-page">
      <header className="canvas-topbar">
        <div className="canvas-title">
          <div className="canvas-title-row">
            <h1>{project.name}</h1>
            <StatusDot status={project.status} />
          </div>
          {project.topic ? <p className="muted">{project.topic}</p> : null}
        </div>
        <div className="row-actions detail-actions">
          <Button variant={primaryAction === "start" ? "primary" : "secondary"} disabled={!startEnabled} onClick={onStart}>
            Start
          </Button>
          <Button variant={primaryAction === "stop" ? "secondary" : "quiet"} disabled={!stopEnabled} onClick={onStop}>
            Stop
          </Button>
          <Button
            variant={primaryAction === "continue" ? "primary" : "secondary"}
            disabled={!continueEnabled}
            onClick={onContinue}
          >
            Continue
          </Button>
        </div>
      </header>

      <div className="telemetry-bar" aria-label="Project telemetry">
        <TelemetryItem label="Cycles" value={String(telemetry.current_cycle)} />
        <TelemetryItem label="Stage" value={telemetry.current_stage} />
        <TelemetryItem label="Elapsed Time" value={formatElapsed(telemetry.elapsed_seconds)} />
        <TelemetryItem label="Tokens Burned" value={formatTokens(telemetry.tokens_burned)} />
        <TelemetryItem label="Error Rate" value={formatErrorRate(telemetry.error_rate)} />
        <TelemetryItem label="Sources" value={String(project.searches.length)} />
      </div>

      {problems.length > 0 ? (
        <div className="canvas-alert">
          <InlineAlert variant="negative" heading="Blocker">
            {problems[0]}
            {problems.length > 1 ? ` · ${problems.length - 1} more in Blockers` : ""}
          </InlineAlert>
        </div>
      ) : null}

      <div className="canvas-tabs">
        <Tabs items={[...TABS]} selected={tab} onSelect={setTab} />
      </div>

      <div className="canvas-body">
        {tab === "overview" ? <OverviewPanel project={project} /> : null}
        {tab === "searches" ? <SearchesPanel searches={project.searches} /> : null}
        {tab === "beliefs" ? <KnowledgePanel entries={project.beliefs} empty="No beliefs recorded yet." /> : null}
        {tab === "tensions" ? <KnowledgePanel entries={project.tensions} empty="No tensions recorded yet." /> : null}
        {tab === "analogies" ? <KnowledgePanel entries={project.analogies} empty="No analogies recorded yet." /> : null}
        {tab === "dead_ends" ? <KnowledgePanel entries={project.dead_ends} empty="No dead ends recorded yet." /> : null}
        {tab === "discoveries" ? (
          <KnowledgePanel entries={project.discoveries} empty="No discoveries recorded yet." />
        ) : null}
        {tab === "experiments" ? <ExperimentsPanel projectId={project.id} preview={preview} /> : null}
        {tab === "blockers" ? <BlockersPanel problems={problems} /> : null}
      </div>
    </section>
  );
}

function TelemetryItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="telemetry-item">
      <span>{label}</span>
      <strong className="mono">{value}</strong>
    </div>
  );
}

function OverviewPanel({ project }: { project: ProjectDetail }) {
  return (
    <div className="overview-stack">
      <section className="overview-block">
        <h2>Goal</h2>
        <p>{project.goal || "No goal recorded."}</p>
        {project.constraints ? (
          <>
            <h2>Constraints</h2>
            <p className="muted">{project.constraints}</p>
          </>
        ) : null}
        {project.seed_questions.length > 0 ? (
          <>
            <h2>Seed questions</h2>
            <ul>
              {project.seed_questions.map((question) => (
                <li key={question}>{question}</li>
              ))}
            </ul>
          </>
        ) : null}
      </section>
      <section className="overview-block">
        <h2>Report</h2>
        <ReportPanel report={project.report} />
      </section>
    </div>
  );
}

function SearchesPanel({ searches }: { searches: SearchHit[] }) {
  if (searches.length === 0) {
    return <div className="empty">No searches recorded yet.</div>;
  }
  return (
    <div className="s2-table-view">
      <table className="projects sources">
        <thead>
          <tr>
            <th className="col-secondary">Cycle</th>
            <th>Query</th>
            <th>Source</th>
            <th className="col-secondary">Provider</th>
            <th className="col-secondary">When</th>
          </tr>
        </thead>
        <tbody>
          {searches.map((hit, index) => {
            const href = safeHttpUrl(hit.url);
            return (
              <tr key={`${hit.cycle}-${hit.url}-${index}`}>
                <td className="mono col-secondary">{hit.cycle}</td>
                <td>{hit.query || "Untitled query"}</td>
                <td className="source-cell">
                  {href ? (
                    <a className="source-title" href={href} target="_blank" rel="noopener noreferrer">
                      {hit.title || hostnameOf(href)}
                    </a>
                  ) : (
                    <span className="muted source-title">{hit.title || "No source URL"}</span>
                  )}
                  {href ? <div className="faint mono">{hostnameOf(href)}</div> : null}
                </td>
                <td className="mono col-secondary">{hit.provider}</td>
                <td className="mono col-secondary">{formatTimestamp(hit.timestamp)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function KnowledgePanel({ entries, empty }: { entries: KnowledgeEntry[]; empty: string }) {
  if (entries.length === 0) {
    return <div className="empty">{empty}</div>;
  }
  return (
    <div className="knowledge-list">
      {entries.map((entry) => (
        <article className="knowledge-item" key={entry.id}>
          <header>
            <strong>{entry.title}</strong>
            <span className="faint">{formatTimestamp(entry.timestamp)}</span>
          </header>
          <div className="markdown" dangerouslySetInnerHTML={{ __html: renderSafeMarkdown(entry.body) }} />
          {entry.urls.length > 0 ? (
            <ul className="source-urls">
              {entry.urls.map((url) => (
                <li key={url}>
                  <a href={url} target="_blank" rel="noopener noreferrer">
                    {url}
                  </a>
                </li>
              ))}
            </ul>
          ) : null}
        </article>
      ))}
    </div>
  );
}

function BlockersPanel({ problems }: { problems: string[] }) {
  if (problems.length === 0) {
    return <div className="empty">No blockers. The loop is clear to continue.</div>;
  }
  return (
    <ul className="blocker-list">
      {problems.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

function ReportPanel({ report }: { report: string }) {
  if (!report.trim()) {
    return <div className="empty inset">No report yet. The dossier appears after the loop writes one.</div>;
  }
  return <div className="markdown" dangerouslySetInnerHTML={{ __html: renderSafeMarkdown(report) }} />;
}
