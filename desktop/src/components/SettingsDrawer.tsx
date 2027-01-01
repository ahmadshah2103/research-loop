import { useEffect, useState } from "react";
import { KEY_PROVIDERS, type KeysResponse, type SaveKeysRequest } from "../api/types";
import { maskSecret, splitApiKeys } from "../lib/format";
import { MCP_CLAUDE_CURSOR_SNIPPET, MCP_CODEX_SNIPPET, MCP_HTTP_SNIPPET } from "../lib/mcp";
import { Button } from "./spectrum/Button";
import { Dialog } from "./spectrum/Dialog";
import { StatusLight } from "./spectrum/StatusLight";

interface Props {
  open: boolean;
  keys: KeysResponse | null;
  busy: boolean;
  preview: boolean;
  onClose: () => void;
  onSave: (input: SaveKeysRequest) => Promise<void>;
}

async function copyText(value: string): Promise<void> {
  await navigator.clipboard.writeText(value);
}

export function SettingsDrawer({ open, keys, busy, preview, onClose, onSave }: Props) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [reveal, setReveal] = useState<Record<string, boolean>>({});
  const [copied, setCopied] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      setDrafts({});
      setReveal({});
      setCopied(null);
    }
  }, [open]);

  return (
    <Dialog open={open} title="Settings" labelledBy="settings-title" variant="drawer" onClose={onClose}>
      <p className="muted">
        Paste keys once. They are sent to the local daemon and never shown back in full.
        {preview ? " Preview mode keeps them in this session only." : ""}
      </p>
      {KEY_PROVIDERS.map((provider) => {
        const status = keys?.providers.find((item) => item.provider === provider.id);
        const draft = drafts[provider.id] ?? "";
        return (
          <section className="provider-card" key={provider.id}>
            <header>
              <strong>{provider.label}</strong>
              <StatusLight variant={status?.configured ? "positive" : "neutral"}>
                {status?.configured
                  ? `${status.key_count} saved · ${status.masked_preview ?? "configured"}`
                  : "Not configured"}
              </StatusLight>
            </header>
            <p className="muted">{provider.hint}</p>
            <div className="field">
              <label htmlFor={`key-${provider.id}`}>New key(s)</label>
              <input
                id={`key-${provider.id}`}
                type={reveal[provider.id] ? "text" : "password"}
                autoComplete="off"
                spellCheck={false}
                placeholder="Paste one key, or several separated by commas"
                value={draft}
                onChange={(event) =>
                  setDrafts((current) => ({ ...current, [provider.id]: event.target.value }))
                }
              />
            </div>
            <div className="actions">
              <Button
                variant="quiet"
                onClick={() => setReveal((current) => ({ ...current, [provider.id]: !current[provider.id] }))}
              >
                {reveal[provider.id] ? "Hide" : "Show"}
              </Button>
              <Button
                variant="primary"
                disabled={busy || splitApiKeys(draft).length === 0}
                onClick={async () => {
                  const api_keys = splitApiKeys(draft);
                  await onSave({ provider: provider.id, api_keys });
                  setDrafts((current) => ({ ...current, [provider.id]: "" }));
                  setReveal((current) => ({ ...current, [provider.id]: false }));
                }}
              >
                Save {provider.label}
              </Button>
            </div>
            {draft ? <p className="detail">Will save as {splitApiKeys(draft).map(maskSecret).join(", ")}</p> : null}
          </section>
        );
      })}

      <section className="provider-card">
        <h2>Connect via MCP (Claude Code / Codex)</h2>
        <p className="muted">
          Point Claude Code, Cursor, or Codex at the local research-loop MCP server. Destructive
          actions stay queued until you approve them on Home.
        </p>
        <p className="detail">Claude Code / Cursor</p>
        <pre className="s2-code">{MCP_CLAUDE_CURSOR_SNIPPET}</pre>
        <div className="actions">
          <Button
            variant="secondary"
            onClick={async () => {
              await copyText(MCP_CLAUDE_CURSOR_SNIPPET);
              setCopied("claude");
            }}
          >
            {copied === "claude" ? "Copied" : "Copy JSON config"}
          </Button>
        </div>
        <p className="detail">Codex</p>
        <pre className="s2-code">{MCP_CODEX_SNIPPET}</pre>
        <div className="actions">
          <Button
            variant="secondary"
            onClick={async () => {
              await copyText(MCP_CODEX_SNIPPET);
              setCopied("codex");
            }}
          >
            {copied === "codex" ? "Copied" : "Copy Codex config"}
          </Button>
        </div>
        <p className="detail">HTTP transport on the local daemon</p>
        <pre className="s2-code">{MCP_HTTP_SNIPPET}</pre>
        <div className="actions">
          <Button
            variant="quiet"
            onClick={async () => {
              await copyText(MCP_HTTP_SNIPPET);
              setCopied("http");
            }}
          >
            {copied === "http" ? "Copied" : "Copy HTTP config"}
          </Button>
        </div>
      </section>

      <div className="actions">
        <Button variant="secondary" onClick={onClose}>
          Done
        </Button>
      </div>
    </Dialog>
  );
}
