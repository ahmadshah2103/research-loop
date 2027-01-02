import { useEffect, useState } from "react";
import { KEY_PROVIDERS, type KeysResponse, type SaveKeysRequest } from "../api/types";
import { RELEASES_URL, type AppUpdaterState } from "../hooks/useAppUpdater";
import { maskSecret, splitApiKeys } from "../lib/format";
import { MCP_CLAUDE_CURSOR_SNIPPET, MCP_CODEX_SNIPPET, MCP_HTTP_SNIPPET } from "../lib/mcp";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { StatusLight } from "./ui/StatusLight";

interface Props {
  open: boolean;
  keys: KeysResponse | null;
  busy: boolean;
  preview: boolean;
  updater: AppUpdaterState;
  onClose: () => void;
  onSave: (input: SaveKeysRequest) => Promise<void>;
}

function updaterStatusCopy(updater: AppUpdaterState): string {
  switch (updater.status) {
    case "checking":
      return "Checking GitHub Releases…";
    case "available":
      return `Version ${updater.availableVersion} is ready to install.`;
    case "downloading":
      return `Downloading update… ${updater.progress}%`;
    case "ready":
      return "Update installed. Restarting…";
    case "up-to-date":
      return "This is the latest version.";
    case "unavailable":
      return updater.inDesktopRuntime
        ? "In-app updates are unavailable in this build. Download the latest installer from GitHub Releases."
        : "In-app updates run in the desktop app. Download the latest installer from GitHub Releases.";
    case "error":
      return updater.error ?? "Could not check for updates.";
    default:
      return "Check GitHub Releases for a newer desktop build.";
  }
}

async function copyText(value: string): Promise<void> {
  await navigator.clipboard.writeText(value);
}

export function SettingsDrawer({ open, keys, busy, preview, updater, onClose, onSave }: Props) {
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
        {preview ? " Preview mode cannot save keys for a live run." : ""}
      </p>
      {KEY_PROVIDERS.map((provider) => {
        const status = keys?.providers.find((item) => item.provider === provider.id);
        const draft = drafts[provider.id] ?? "";
        return (
          <section className="provider-card" key={provider.id}>
            <header>
              <strong>{provider.label}</strong>
              <StatusLight variant="neutral">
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
                variant="ghost"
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
        <header>
          <h2>Updates</h2>
          <StatusLight variant="neutral">v{updater.currentVersion.replace(/^v/, "")}</StatusLight>
        </header>
        <p className="muted">{updaterStatusCopy(updater)}</p>
        {updater.releaseNotes && (updater.status === "available" || updater.status === "ready") ? (
          <p className="detail">{updater.releaseNotes}</p>
        ) : null}
        {updater.status === "downloading" || updater.status === "ready" ? (
          <div
            className="update-progress"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={updater.progress}
            aria-label="Update download progress"
          >
            <span style={{ width: `${updater.progress}%` }} />
          </div>
        ) : null}
        <div className="actions">
          {!updater.inDesktopRuntime || !updater.updaterConfigured || updater.status === "unavailable" ? (
            <a className="rl-button rl-button--secondary" href={RELEASES_URL} target="_blank" rel="noreferrer">
              Open GitHub Releases
            </a>
          ) : null}
          <Button
            variant="secondary"
            disabled={updater.status === "checking" || updater.status === "downloading"}
            onClick={() => void updater.checkForUpdates()}
          >
            {updater.status === "checking" ? "Checking…" : "Check for updates"}
          </Button>
          {updater.status === "available" || updater.status === "ready" ? (
            <Button
              variant="primary"
              disabled={updater.status === "ready"}
              onClick={() => void updater.installAndRestart()}
            >
              Install & restart
            </Button>
          ) : null}
        </div>
      </section>

      <section className="provider-card">
        <h2>Connect via MCP (Claude Code / Codex)</h2>
        <p className="muted">
          Point Claude Code, Cursor, or Codex at the local research-loop MCP server. Destructive
          actions stay queued until you approve them on Home.
        </p>
        <p className="detail">Claude Code / Cursor</p>
        <pre className="rl-code">{MCP_CLAUDE_CURSOR_SNIPPET}</pre>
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
        <pre className="rl-code">{MCP_CODEX_SNIPPET}</pre>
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
        <pre className="rl-code">{MCP_HTTP_SNIPPET}</pre>
        <div className="actions">
          <Button
            variant="ghost"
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
