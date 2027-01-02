# Changelog

All notable changes to `research-loop` are documented here.

## Unreleased

- Add Tauri v2 in-app updates from GitHub Releases `latest.json`, with a Settings checker, a topbar install pill, and optional `TAURI_SIGNING_PRIVATE_KEY` signing that leaves unsigned local and CI builds working.

## 0.10.0 — 2027-01-02

- Redesign the desktop UI with Inter type, light and dark surfaces, 12px controls, 16px cards, and a rounded Research Loop mark for the app, favicon, and Tauri icons.
- Keep a fresh desktop install empty: no seeded preview projects, metrics, or fake API keys.
- Stop falling back to a mock run when the local engine is missing; starting without an API key is blocked and never ticks tokens.
- Make **Use live daemon** crash-safe on macOS with async sidecar startup, bundle path checks, executable-bit repair, ad-hoc sidecar signing, and on-screen diagnostics.

## 0.9.0 — 2027-01-02

- Redesign the desktop UI around Vercel’s Geist Design System, including Geist / Geist Mono type, light and dark tokens, and a geometric Research Loop mark for the app, favicon, and Tauri icons.
- Fix desktop UX: trap focus in Settings/Engine drawers, keep project rows keyboard-accessible, and stop narrow layouts from clipping sidebar projects, table actions, tabs, and 12px labels.
- Bundle a standalone `research-loop serve` sidecar in desktop releases so the Tauri app can start the local engine without a separate Python install.
- Auto-start or attach to the localhost engine on desktop launch, keep owned processes tied to the app lifetime, and add engine status, restart, and log UX.
- Add a first-run API key panel that validates keys, runs doctor, and then opens project creation.
- Expose `GET /health`, `POST /api/v1/keys/validate`, and `GET /api/v1/doctor` on the localhost API.
- Add a GitHub Releases workflow that builds Linux, Windows, and macOS desktop installers plus the Python wheel and sdist when a `v*` tag is pushed.

## 0.8.0 — 2027-01-01

24/7 Experimenter Half, closed-loop with the existing research cycle.

- Add `ExperimentSpec`, `MetricSpec`, and immutable `ExperimentRun` records with statuses `frontier`, `passed`, `falsified`, `error`, `timeout`, and `blocked_approval`.
- Run baseline and candidate commands in a detached git worktree or copied sandbox, never mutating the user's working tree.
- Strip host secrets from the experiment environment, enforce wall-clock timeout plus POSIX CPU/memory caps, and read metrics only from `RESEARCH_LOOP_RESULTS_PATH`.
- Block package installs, network fetches, and destructive shell patterns, queueing a pending `escalations.json` approval instead of executing.
- Persist an atomic `experiments/ledger.json` + `ledger.csv`, compute the Pareto frontier, and append falsified runs to `dead_ends.md`.
- Inject a compact frontier + last-five-falsified summary into Stage 1 (`explore`) context when a ledger exists.
- Add `research-loop experiment run|list|frontier`, localhost `GET/POST` experiment endpoints, and read-only MCP tools `list_experiments` and `get_experiment_frontier`.
- Add a calm monochrome Experiments tab to the desktop project view.
- Bump package, health, and desktop versions to `0.8.0`.

## 0.7.0 — 2027-01-01

Release-hardening for open-source launch.

- Accept singular `GEMINI_API_KEY` and `OPENAI_API_KEY` when plural env vars are unset, including YAML `${GEMINI_API_KEYS}` interpolation fallbacks.
- Add `research-loop doctor` for masked key checks, search readiness, `secrets.json` `0o600` permissions, workspace writeability, and localhost port `8765`.
- Clear recovered HTTP 429/503 transient blockers after a clean cycle while keeping lifetime `failed_requests` / `error_rate`.
- Compact Stage 4 compression with structured cycle deltas and bounded excerpts.
- Raise default `analogies.md` and `dead_ends.md` caps to 16 KB so cycle-1 entries survive later cycles, with archive rollover unchanged.
- Add `research-loop export <project> --format paper --output <dir>` for a literature synthesis, `references.bib`, dead-ends table, gaps, and telemetry bundle.
- Align localhost API payloads with the desktop TypeScript contract, including structured living knowledge and string constraints.
- Add integration coverage for `POST /start → /stop → /continue` and API/TypeScript field parity.
- Bump package, health, and desktop versions to `0.7.0`.

## 0.6.0 — desktop dashboard

- Linear-style sidebar dashboard for the Tauri desktop app.
- Project rows, telemetry, living knowledge tabs, and MCP escalation review against the localhost API.

## 0.5.0 — production engine

- Same-cycle prior-art evidence and a two-phase optimistic-then-skeptical loop.
- Crash-safe `telemetry.json`, localhost control API, MCP server, and security hardening.
- Live-run repairs for dossier refresh, token budgets, fetched-page excerpts, and router telemetry.

## 0.4.0 — prior art and frontier rotation

- Mandatory prior-art / literature-review gate.
- Frontier rotation so multi-cycle runs cover the brief instead of repeating one thread.

## 0.3.0 — grounding and constructive critique

- Verbatim-quote checks for numeric claims.
- Engineering-result preservation, compressor/dossier repairs, and a constructive critic with `repaired_mechanism`.

## 0.2.0 — live benchmark fixes

- Live-benchmark routing, merge search, compression, and citation repairs.

## 0.1.0 — milestones 1–3

- Milestone 1: multi-key router and crash-safe state store.
- Milestone 2: grounded search, 4-stage cognitive loop, CLI, and dossier.
- Milestone 3: Filtered ANN brief, 24/7 packaging, and opt-in live search smoke tests.
