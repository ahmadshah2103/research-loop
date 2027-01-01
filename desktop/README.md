# Research Loop desktop

Native control surface for [`research-loop`](../README.md). Paste API keys, create research projects, and watch each 24/7 loop: status, cycle, tokens, error rate, blockers, searches, and living knowledge.

The UI is TypeScript + React. The window is a Tauri v2 app. Both talk to the local daemon at `http://127.0.0.1:8765/api/v1`.

## Prerequisites

- Node.js 20+
- Rust stable (`rustup`)
- Python 3.11+ with `research-loop` installed, including the `serve` command from the v0.7 backend
- Tauri system libraries for your OS ([official prerequisites](https://v2.tauri.app/start/prerequisites/))

Linux (Debian/Ubuntu):

```bash
sudo apt install libwebkit2gtk-4.1-dev build-essential curl wget file \
  libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev
```

## Frontend only (browser)

Useful while iterating on the UI. If the daemon is not running, the app opens **Preview with sample data**.

```bash
cd desktop
npm ci
npm run dev
```

Then open `http://localhost:1420`.

## Native app

Start the Python daemon yourself, or let the desktop app spawn it:

```bash
research-loop serve --host 127.0.0.1 --port 8765
```

```bash
cd desktop
npm ci
npm run tauri dev
```

On launch, the Tauri shell checks `127.0.0.1:8765`. If nothing is listening, it tries `research-loop serve --host 127.0.0.1 --port 8765` (or `python -m research_loop serve ...`). Override the binary with `RESEARCH_LOOP_BIN`. The app only stops a daemon that it started.

## Production build

```bash
cd desktop
npm ci
npm run tauri build
```

Bundles land in `desktop/src-tauri/target/release/bundle/`. GitHub can build the same packages for Linux, Windows, and macOS: see [Releasing](../CONTRIBUTING.md#releasing).

## Checks

```bash
cd desktop
npm ci
npm run typecheck
npm run build
npm test
```

Rust:

```bash
cd desktop/src-tauri
cargo check
```

## API contract

The desktop client expects:

- `GET /api/v1/health`
- `GET /api/v1/keys`
- `PUT /api/v1/keys` with `{ provider, api_keys }`
- `GET /api/v1/projects`
- `POST /api/v1/projects`
- `GET /api/v1/projects/{id}`
- `POST /api/v1/projects/{id}/start`
- `POST /api/v1/projects/{id}/stop`
- `POST /api/v1/projects/{id}/continue`
- `GET /api/v1/escalations`
- `POST /api/v1/escalations/{id}/resolve` with `{ decision: "approve" | "deny" }`

Pending MCP safety-queue items appear on Home until a human approves or denies them. Settings includes copyable Claude Code / Codex MCP config.

The UI follows Adobe Spectrum 2 foundations for tokens, spacing, and type, with a Linear-style dashboard: a persistent project sidebar, a quiet main canvas, tiny status dots, and color reserved for running/errored signals and pending MCP escalations.

Keys are write-only from the UI. The settings drawer shows the daemon's `masked_preview` and never echoes a full secret back.
