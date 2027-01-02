import { useState, type FormEvent } from "react";
import { ResearchLoopMark } from "./ResearchLoopMark";
import { Button } from "./geist/Button";
import { InlineAlert } from "./geist/InlineAlert";

interface Props {
  busy: boolean;
  error: string | null;
  onSave: (provider: "gemini" | "openai_compat", apiKey: string) => Promise<void>;
}

export function FirstRunSetup({ busy, error, onSave }: Props) {
  const [provider, setProvider] = useState<"gemini" | "openai_compat">("gemini");
  const [apiKey, setApiKey] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = apiKey.trim();
    if (!trimmed) {
      setLocalError("Paste a Gemini or OpenAI API key to continue.");
      return;
    }
    setLocalError(null);
    try {
      await onSave(provider, trimmed);
      setApiKey("");
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Could not save that key.");
    }
  }

  return (
    <section className="first-run">
      <ResearchLoopMark className="first-run-mark" size={40} title="Research Loop" />
      <p className="first-run-kicker">Welcome</p>
      <h1>Start your first research loop</h1>
      <p className="muted">
        The local engine is running and this install is empty. Paste a Gemini or OpenAI key once, then
        create your first project. Keys stay on this machine.
      </p>
      <form onSubmit={(event) => void submit(event)}>
        <div className="first-run-providers" role="radiogroup" aria-label="Provider">
          <button
            type="button"
            className={`first-run-provider ${provider === "gemini" ? "is-selected" : ""}`}
            onClick={() => setProvider("gemini")}
          >
            Gemini
          </button>
          <button
            type="button"
            className={`first-run-provider ${provider === "openai_compat" ? "is-selected" : ""}`}
            onClick={() => setProvider("openai_compat")}
          >
            OpenAI
          </button>
        </div>
        <div className="field">
          <label htmlFor="first-run-key">{provider === "gemini" ? "Gemini API key" : "OpenAI API key"}</label>
          <input
            id="first-run-key"
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder={provider === "gemini" ? "AIza…" : "sk-…"}
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
          />
        </div>
        {localError || error ? (
          <InlineAlert variant="negative" heading="Could not save the key">
            {localError || error}
          </InlineAlert>
        ) : null}
        <div className="actions first-run-actions">
          <Button variant="primary" type="submit" disabled={busy || !apiKey.trim()}>
            {busy ? "Testing…" : "Test & Save"}
          </Button>
        </div>
      </form>
    </section>
  );
}
