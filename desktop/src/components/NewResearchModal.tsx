import { useEffect, useState, type FormEvent } from "react";
import type { CreateProjectRequest } from "../api/types";
import { Button } from "./geist/Button";
import { Dialog } from "./geist/Dialog";
import { InlineAlert } from "./geist/InlineAlert";

interface Props {
  open: boolean;
  busy: boolean;
  locked: boolean;
  onClose: () => void;
  onCreate: (input: CreateProjectRequest) => Promise<void>;
}

const EMPTY = {
  name: "",
  topic: "",
  goal: "",
  constraints: "",
  seed: "",
};

export function NewResearchModal({ open, busy, locked, onClose, onCreate }: Props) {
  const [form, setForm] = useState(EMPTY);

  useEffect(() => {
    if (!open) {
      setForm(EMPTY);
    }
  }, [open]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const seed_questions = form.seed
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    await onCreate({
      name: form.name.trim(),
      topic: form.topic.trim(),
      goal: form.goal.trim(),
      constraints: form.constraints.trim() || undefined,
      seed_questions: seed_questions.length ? seed_questions : undefined,
    });
  }

  const valid = Boolean(form.name.trim() && form.topic.trim() && form.goal.trim());

  return (
    <Dialog open={open} title="New research" labelledBy="new-research-title" onClose={onClose}>
      <form onSubmit={submit}>
        <p className="muted">Each project runs as its own 24/7 loop with living beliefs, tensions, and sources.</p>
        {locked ? (
          <InlineAlert variant="notice" heading="API key required">
            Save a Gemini or OpenAI-compatible key before starting a live run.
          </InlineAlert>
        ) : null}
        <div className="field">
          <label htmlFor="research-name">Name</label>
          <input
            id="research-name"
            value={form.name}
            onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="research-topic">Topic</label>
          <input
            id="research-topic"
            value={form.topic}
            onChange={(event) => setForm((current) => ({ ...current, topic: event.target.value }))}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="research-goal">Goal</label>
          <textarea
            id="research-goal"
            value={form.goal}
            onChange={(event) => setForm((current) => ({ ...current, goal: event.target.value }))}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="research-constraints">Constraints</label>
          <textarea
            id="research-constraints"
            value={form.constraints}
            onChange={(event) => setForm((current) => ({ ...current, constraints: event.target.value }))}
          />
        </div>
        <div className="field">
          <label htmlFor="research-seed">Seed questions (optional, one per line)</label>
          <textarea
            id="research-seed"
            value={form.seed}
            onChange={(event) => setForm((current) => ({ ...current, seed: event.target.value }))}
          />
        </div>
        <div className="actions">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" disabled={busy || !valid || locked}>
            Create project
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
