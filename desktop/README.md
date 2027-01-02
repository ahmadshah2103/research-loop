# Research Loop desktop

Native control surface for [`research-loop`](../README.md). Paste API keys, create research projects, and watch each 24/7 loop: status, cycle, tokens, error rate, blockers, searches, and living knowledge.

The UI is TypeScript + React. The window is a Tauri v2 app. Both talk to the local daemon at `http://127.0.0.1:8765/api/v1`.

## Prerequisites

- Node.js 20+
- Rust stable (`rustup`)
- Tauri system libraries for your OS ([official prerequisites](https://v2.tauri.app/start/prerequisites/))
- For local `tauri dev` without a sidecar: Python 3.11+ with `research-loop` installed, or `research-loop` on `PATH`

Linux (Debian/Ubuntu):

```bash
sudo apt install libwebkit2gtk-4.1-dev build-essential curl wget file \
  libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev
```

## Frontend only (browser)

Useful while iterating on the UI. If the daemon is not running, the app stays empty and asks you to connect the local engine. An explicit preview never loads sample projects or fake token counts.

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

On launch, the Tauri shell checks `http://127.0.0.1:8765/health`. If an engine is already running, the app attaches and leaves it alone on quit. Otherwise it starts one, preferring a bundled `research-loop-server` sidecar, then `research-loop serve --host 127.0.0.1 --port 8765` on `PATH`, then `python3 -m research_loop serve ...` (`py -m research_loop` on Windows). Override the binary with `RESEARCH_LOOP_BIN`. The app only stops an engine that it started.

Browser / Vite dev mode (`npm run dev`) skips Tauri commands and polls the HTTP health endpoint instead.

## Production build

```bash
python scripts/build_sidecar.py
cd desktop
npm ci
npx tauri build --config src-tauri/tauri.release.conf.json
```

`desktop-ci` and `cargo check` use the default Tauri config, so they stay green when the sidecar binary is absent. Release builds pass `tauri.release.conf.json` to bundle `externalBin`.

Bundles land in `desktop/src-tauri/target/release/bundle/`. GitHub can build the same packages for Linux, Windows, and macOS: see [Releasing](../docs/RELEASING.md).

The desktop app can install later GitHub Releases in place after the updater public key is configured. Until then, Settings links to the Releases page and local `tauri dev` / unsigned CI builds still start.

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

- `GET /health` and `GET /api/v1/health`
- `GET /api/v1/doctor`
- `GET /api/v1/keys`
- `PUT /api/v1/keys` with `{ provider, api_keys }`
- `POST /api/v1/keys/validate` with `{ provider, api_keys }`
- `GET /api/v1/projects`
- `POST /api/v1/projects`
- `GET /api/v1/projects/{id}`
- `POST /api/v1/projects/{id}/start`
- `POST /api/v1/projects/{id}/stop`
- `POST /api/v1/projects/{id}/continue`
- `GET /api/v1/escalations`
- `POST /api/v1/escalations/{id}/resolve` with `{ decision: "approve" | "deny" }`

Pending MCP safety-queue items appear on Home until a human approves or denies them. Settings includes copyable Claude Code / Codex MCP config.

The UI uses Inter, light and dark surfaces, 12px controls, 16px cards, and a rounded Research Loop mark. The dashboard keeps a persistent project sidebar, a quiet main canvas, and color reserved for running, blocked, and pending MCP signals.

Keys are write-only from the UI. The settings drawer shows the daemon's `masked_preview` and never echoes a full secret back.
