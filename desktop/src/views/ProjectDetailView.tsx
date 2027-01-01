import { useMemo, useState } from "react";
import type { KnowledgeEntry, ProjectDetail, SearchHit } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { ActionButton, Button } from "../components/spectrum/Button";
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
  { id: "searches", label: "Searches & Sources" },
  { id: "beliefs", label: "Beliefs" },
  { id: "tensions", label: "Tensions" },
  { id: "analogies", label: "Analogies" },
  { id: "dead_ends", label: "Dead Ends" },
  { id: "discoveries", label: "Discoveries" },
  { id: "report", label: "Report" },
] as const;

type TabId = (typeof TABS)[number]["id"];

interface Props {
  project: ProjectDetail;
  busyAction: string | null;
  hasLlmKey: boolean;
  preview: boolean;
  onBack: () => void;
  onStart: () => void;
  onStop: () => void;
  onContinue: () => void;
}

export function ProjectDetailView({
  project,
  busyAction,
  hasLlmKey,
  preview,
  onBack,
  onStart,
  onStop,
  onContinue,
}: Props) {
  const [tab, setTab] = useState<TabId>("searches");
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
  const accentIsContinue = project.status === "paused";

  return (
    <section>
      <ActionButton className="back" onClick={onBack}>
        All projects
      </ActionButton>
      <div className="detail-head">
        <div>
          <h1>{project.name}</h1>
          <p className="muted">{project.topic}</p>
          {project.goal ? <p>{project.goal}</p> : null}
          {project.constraints ? <p className="detail">Constraints: {project.constraints}</p> : null}
        </div>
        <div className="row-actions">
          <StatusBadge status={project.status} />
          <Button variant={accentIsContinue ? "secondary" : "accent"} disabled={!startEnabled} onClick={onStart}>
            Start
          </Button>
          <Button variant="secondary" disabled={!canStop(project.status) || busyAction !== null} onClick={onStop}>
            Stop
          </Button>
          <Button
            variant={accentIsContinue ? "accent" : "secondary"}
            disabled={!continueEnabled}
            onClick={onContinue}
          >
            Continue
          </Button>
        </div>
      </div>

      <div className="telemetry">
        <Metric label="Status" value={project.status} />
        <Metric label="Elapsed" value={formatElapsed(telemetry.elapsed_seconds)} />
        <Metric label="Tokens" value={formatTokens(telemetry.tokens_burned)} />
        <Metric
          label="Prompt / completion"
          value={`${formatTokens(telemetry.prompt_tokens)} / ${formatTokens(telemetry.completion_tokens)}`}
        />
        <Metric label="Error rate" value={formatErrorRate(telemetry.error_rate)} />
        <Metric label="Cycle / stage" value={`${telemetry.current_cycle} · ${telemetry.current_stage}`} />
      </div>

      {problems.length > 0 ? (
        <InlineAlert variant="negative" heading="Blockers and problems">
          <ul>
            {problems.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </InlineAlert>
      ) : null}

      <Tabs items={[...TABS]} selected={tab} onSelect={setTab} />

      {tab === "searches" ? <SearchesPanel searches={project.searches} /> : null}
      {tab === "beliefs" ? <KnowledgePanel entries={project.beliefs} empty="No beliefs recorded yet." /> : null}
      {tab === "tensions" ? <KnowledgePanel entries={project.tensions} empty="No tensions recorded yet." /> : null}
      {tab === "analogies" ? <KnowledgePanel entries={project.analogies} empty="No analogies recorded yet." /> : null}
      {tab === "dead_ends" ? <KnowledgePanel entries={project.dead_ends} empty="No dead ends recorded yet." /> : null}
      {tab === "discoveries" ? (
        <KnowledgePanel entries={project.discoveries} empty="No discoveries recorded yet." />
      ) : null}
      {tab === "report" ? <ReportPanel report={project.report} /> : null}
    </section>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function SearchesPanel({ searches }: { searches: SearchHit[] }) {
  if (searches.length === 0) {
    return <div className="empty">No searches recorded yet.</div>;
  }
  return (
    <div className="search-list">
      {searches.map((hit, index) => {
        const href = safeHttpUrl(hit.url);
        return (
          <article className="search-item" key={`${hit.cycle}-${hit.url}-${index}`}>
            <header>
              <strong>{hit.query || "Untitled query"}</strong>
              <span className="faint">
                Cycle {hit.cycle} · {hit.provider} · {formatTimestamp(hit.timestamp)}
              </span>
            </header>
            {href ? (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {hit.title || hostnameOf(href)}
              </a>
            ) : (
              <span className="muted">{hit.title || "No source URL"}</span>
            )}
            {href ? <div className="faint mono">{hostnameOf(href)}</div> : null}
          </article>
        );
      })}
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
            <ul>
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

function ReportPanel({ report }: { report: string }) {
  if (!report.trim()) {
    return <div className="empty">No report yet. The dossier appears after the loop writes one.</div>;
  }
  return <div className="panel markdown" dangerouslySetInnerHTML={{ __html: renderSafeMarkdown(report) }} />;
}
