# research-loop

24/7 autonomous research engine for people without large local GPUs. It rotates Gemini API keys first, falls back across OpenAI-compatible providers, and sleeps cleanly until quota refill instead of crashing or busy-looping. The engine *discovers* — following surprise and prediction error — rather than turning into an infinite scraper.

v0.8 adds the 24/7 Experimenter Half: sandboxed baseline/candidate runs, an immutable ledger, Pareto frontier, auto-falsifier writeback to `dead_ends.md`, and Stage 1 injection of measured results. History from v0.1 through v0.10 is in [`CHANGELOG.md`](CHANGELOG.md).

## 60-second quickstart

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .

export GEMINI_API_KEY=your-key          # GEMINI_API_KEYS also works
research-loop doctor                    # masked keys, search, secrets perms, port 8765
research-loop init ./workspace --topic "Filtered ANN Search" --brief examples/filtered-ann/brief.md
research-loop run ./workspace --cycles 3
research-loop export ./workspace --format paper --output ./paper
research-loop experiment run ./workspace --spec ./experiment.json
```

`research-loop doctor` never prints raw secrets. Search still works with zero search keys via arXiv, OpenAlex, and DuckDuckGo.

### Desktop app

```bash
cd desktop && npm ci && npm run tauri dev
```

The desktop app starts the local engine on launch when nothing is already listening on `127.0.0.1:8765`. Release builds bundle a standalone sidecar, so end users can double-click the installer without opening a terminal. For local `tauri dev` without a sidecar, keep `research-loop` installed or on `PATH`. The Tauri UI talks to `http://127.0.0.1:8765/api/v1`. Details: [`desktop/README.md`](desktop/README.md).

### Claude Code / Codex MCP

```bash
research-loop serve --host 127.0.0.1 --port 8765
research-loop mcp
```

Claude Code / Cursor:

```json
{ "mcpServers": { "research-loop": { "command": "research-loop", "args": ["mcp"] } } }
```

Codex:

```toml
[mcp_servers.research-loop]
command = "research-loop"
args = ["mcp"]
```

Leave a workspace running:

```bash
research-loop run ./workspace --daemon
```

## Local control API

Paste provider keys once, then drive projects from the localhost API (the Tauri desktop app uses this contract):

```bash
research-loop serve --host 127.0.0.1 --port 8765
```

The server binds to loopback only. Non-loopback binds are refused unless you pass `--allow-non-loopback`. CORS allows `http://localhost:*`, `http://127.0.0.1:*`, `tauri://localhost`, and `https://tauri.localhost`. Mutating requests also require a loopback `Host` header, and a matching `Origin` when the browser sends one, so a remote page cannot CSRF or DNS-rebind the local API.

```bash
curl -s http://127.0.0.1:8765/api/v1/health
curl -s -X PUT http://127.0.0.1:8765/api/v1/keys \
  -H 'Content-Type: application/json' \
  -d '{"provider":"gemini","api_keys":["YOUR_KEY"]}'
curl -s -X POST http://127.0.0.1:8765/api/v1/projects \
  -H 'Content-Type: application/json' \
  -d '{"name":"Sparse coding","topic":"sparse coding","goal":"Test inhibition","max_cycles":3}'
```

`GET /api/v1/keys` never returns raw secrets. Keys are stored in `~/.config/research-loop/secrets.json` with `0o600` permissions. Projects live under `~/.local/share/research-loop/projects` by default. Use `POST /api/v1/projects/{id}/start`, `/stop`, and `/continue` to run, halt, and resume a background worker. Project detail includes telemetry, search history, blockers, and the living Markdown files.

A separate Tauri desktop shell can compile a TypeScript UI against this API: paste a key, see each research project as a row, open it for cycle/stage/sources/tokens/errors, and start, stop, or continue the run.

## MCP server for local agents

Claude Code, Codex, and Cursor can attach to the same local projects through stdio MCP:

```bash
research-loop serve --host 127.0.0.1 --port 8765
research-loop mcp
```

Ready-to-paste config:

```json
{
  "mcpServers": {
    "research-loop": {
      "command": "research-loop",
      "args": ["mcp"]
    }
  }
}
```

Claude Code (`~/.claude.json` or project `.mcp.json`) and Cursor (`.cursor/mcp.json`) use that `mcpServers` shape. Codex uses the same command in its MCP server list:

```toml
[mcp_servers.research-loop]
command = "research-loop"
args = ["mcp"]
```

Safe tools: `list_projects`, `get_project_status`, `get_project_results`, `create_project`, `start_project`, `stop_project`, `continue_project`, `request_escalation`, `list_experiments`, `get_experiment_frontier`. MCP never exposes delete, wipe, shell, file overwrite, experiment execution, or API-key read/write. Sensitive requests are refused, written to `escalations.json` as `pending`, and must be approved by a human:

```bash
research-loop escalations
research-loop escalations --resolve esc_... --decision approve
# or deny
curl -s http://127.0.0.1:8765/api/v1/escalations
curl -s -X POST http://127.0.0.1:8765/api/v1/escalations/esc_.../resolve \
  -H 'Content-Type: application/json' \
  -d '{"decision":"deny"}'
```

Each completed cycle regenerates `dossier.md` and is copied to `snapshots/cycle_XXXX/` (including per-stage summaries) and is never overwritten. Fetched pages are excerpted to `max_fetched_page_chars` (default 10,000) before they enter LLM prompts, and `max_tokens_per_cycle` / `max_tokens_per_run` cap token burn. Router retries, HTTP 429/503 cooldowns, and provider errors are written to `telemetry.json` as they happen.

## Other domains

The loop is domain-agnostic. Example briefs:

- [`examples/filtered-ann/brief.md`](examples/filtered-ann/brief.md)
- [`examples/algorithms/brief.md`](examples/algorithms/brief.md)
- [`examples/biotech/brief.md`](examples/biotech/brief.md)
- [`examples/product-strategy/brief.md`](examples/product-strategy/brief.md)

Search still works with **zero search API keys** via arXiv, OpenAlex, and DuckDuckGo. An LLM key is required to run cycles.

## Keys and fallbacks

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEYS` / `GEMINI_API_KEY` | Comma-separated Gemini keys, or a single key. Free-tier multi-key rotation is the default path. |
| `GEMINI_MODEL` | Optional. Defaults to `gemini-3.5-flash-lite`. |
| `CONTEXT_DEV_API_KEY` | Optional Context.dev grounded web search. |
| `OPENAI_API_KEYS` / `OPENAI_API_KEY` / `OPENAI_COMPAT_API_KEYS` | Optional OpenAI-compatible fallback. Singular `OPENAI_API_KEY` is accepted. |
| `OPENAI_BASE_URL`, `OPENAI_MODEL` | Fallback provider endpoint and model. |
| `GROQ_API_KEY` | Optional Groq fallback when `config.yaml` names a `groq` provider. |
| `OPENALEX_MAILTO` | Optional email for the OpenAlex polite pool. |
| `RESEARCH_LOOP_CONFIG` | Optional path to YAML config. |

Without `CONTEXT_DEV_API_KEY`, the search router still queries arXiv and the open-web adapters (DuckDuckGo HTML/lite → OpenAlex → Wikipedia). Default `search.mode` is `merge`: results from academic and web adapters are canonical-URL deduped and interleaved so one source cannot crowd out the others. Set `mode: fallback` to restore first-hit routing. DuckDuckGo sometimes answers cloud IPs with HTTP 202/403 challenge pages; that miss is ignored and OpenAlex still runs.

On repeated Gemini HTTP 503 / transient errors the router retries with exponential backoff (base 5s, cap 60s, optional jitter) up to `max_transient_retries` (default 3), then cools that key down and fails over to the next healthy key or provider.

YAML `${ENV_VAR}` interpolation is supported. See [`config.example.yaml`](config.example.yaml) and [`examples/filtered-ann/config.example.yaml`](examples/filtered-ann/config.example.yaml).

## Filtered ANN benchmark

The ready-to-run brief is [`examples/filtered-ann/brief.md`](examples/filtered-ann/brief.md). It covers predicate- and permission-filtered ANN search, selectivity cliffs across HNSW / IVF / DiskANN, ACORN, Filtered-DiskANN, CAPS, HQANN, pgvector iterative scans, Qdrant, Milvus, HoneyBee, and hierarchical path/ACL grants.

```bash
research-loop init ./workspace \
  --topic "Filtered ANN Search" \
  --brief examples/filtered-ann/brief.md
research-loop run ./workspace --cycles 3
research-loop run ./workspace --daemon
research-loop status ./workspace
research-loop digest ./workspace --output ./workspace/dossier.md
```

## 24/7 deployment

### Docker Compose

```bash
cp .env.example .env   # put GEMINI_API_KEYS=... in .env
mkdir -p workspace
docker compose run --rm research-loop init /workspace \
  --topic "Filtered ANN Search" \
  --brief /app/examples/filtered-ann/brief.md
docker compose up -d --build
docker compose logs -f
```

The image is Python 3.12-slim, runs as a non-root user, and uses `ENTRYPOINT ["research-loop"]`. Compose sets `restart: unless-stopped`, mounts `./workspace:/workspace`, and starts `run /workspace --daemon`. `GEMINI_API_KEYS` or `GEMINI_API_KEY` is required; `CONTEXT_DEV_API_KEY` and fallback provider keys are optional.

If the container cannot write the bind mount, make `./workspace` writable by uid 10001.

### macOS launchd

Template: [`deploy/launchd/com.research-loop.daemon.plist`](deploy/launchd/com.research-loop.daemon.plist). Replace every `REPLACE_WITH_*` placeholder, initialize the workspace once, then:

```bash
cp deploy/launchd/com.research-loop.daemon.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.research-loop.daemon.plist
```

`RunAtLoad` and `KeepAlive` keep the daemon up. Stdout/stderr paths are in the plist. Full steps: [`deploy/launchd/README.md`](deploy/launchd/README.md).

## Live search smoke test (opt-in, not CI)

Default `pytest` is offline and excludes the `live` marker.

```bash
pytest -m live -s
python scripts/smoke_live_search.py
```

The smoke run queries live arXiv, OpenAlex, and DuckDuckGo with short Filtered ANN keywords, checks deduped `http(s)` URLs, and fetches one abstract/page. DuckDuckGo blocking must not crash the run.

## Design principles

1. **Follow surprise, not topics.** Living state stays in size-capped markdown: `beliefs.md`, `tensions.md`, `analogies.md`, `dead_ends.md`, `discoveries.md`, plus `archive/`.
2. **Separate generating from judging.** Distinct LLM passes per cycle so the same model is never asked to invent and then bless its own ideas.
3. **Aggressive compression (Day 30 = Day 1).** Hard item and byte caps on living files; overflow moves to `archive/`.
4. **Dry-vein / stagnation breaker.** After 3 dry cycles the next Target stage is a forced zoom-out or lateral pivot.
5. **Frontier rotation.** After `max_consecutive_same_frontier` cycles (default 2) on the same sub-question or tension cluster, Stage 1 must rotate to an under-explored open tension or a different sub-question from `brief.md`, even when `dry_cycles == 0`. Dry-cycle pivots stay independent.
6. **Mandatory prior-art gate.** After Falsify, a cold literature-review pass classifies each surviving, narrowed, or repaired mechanism as `already_exists`, `incremental_variant`, or `genuinely_open_gap`. The gate sees both its dedicated literature search and papers already fetched earlier in the same cycle, so a mechanism cannot be marked novel when that evidence already covers it. Mechanisms that already exist cannot claim novelty or emit experiment proposals.
6b. **Two-phase cognition.** Stages 1–2 stay 100% optimistic, divergent, and associative. Stage 3 and later switch to skeptical falsification, prior-art auditing, and compression.
7. **Resilient 24/7 routing.** Rotate keys, fall back across providers, isolate revoked keys, and sleep until the earliest refill window.
8. **Ground every claim.** Search results and dossier citations carry verified `http`/`https` URLs. Beliefs and discoveries with zero grounded URLs stay in `tensions.md` as unverified. Quantitative claims also need a verbatim `evidence_quote` that appears in the cited source text. Prior-art citations are URL-grounded the same way.
9. **Compress with a separate LLM pass.** Stage 4 merges beliefs, drops near-duplicate analogies, updates matching tensions in place, and writes concrete experiment proposals, with a deterministic fallback if the compressor JSON is invalid. Experiment proposals are emitted only for `incremental_variant` and `genuinely_open_gap` mechanisms.
10. **Keep engineering evidence in view.** Merged search returns 8 hits by default and reserves slots for non-academic web/docs results. arXiv fetches prefer HTML full text, already-fetched URLs are skipped on later cycles, and DuckDuckGo cools down after repeated HTTP 202 challenges.

## Components

### Key pool router (`research_loop.router`)

Typed Gemini and OpenAI-compatible adapters, multi-key rotation, RPM/RPD windows, `Retry-After` parsing, hot-switch on quota errors, and sleep-until-refill when every key is exhausted. Optional router state persistence never writes raw API keys.

### State store (`research_loop.state`)

Atomic `state.json` checkpoints, `telemetry.json` (status, tokens, error rate, search history, blockers), five living markdown files, archive overflow, and crash-safe writes (`flush` + `fsync` + `os.replace`).

### Grounded search (`research_loop.search`)

Context.dev (optional), arXiv Atom API with AND-token queries, DuckDuckGo / OpenAlex / Wikipedia fallback, URL fetcher (arXiv HTML preferred), canonical dedupe, merge routing with reserved engineering/web slots, cross-cycle fetch dedupe, and a per-cycle query budget.

### Cognitive loop (`research_loop.loop`)

Target → Explore → Falsify → Prior-Art → Compress, with per-stage temperatures, keyword `search_queries`, mandatory `where_it_breaks`, quantitative Stage 3 falsification plus `repaired_mechanism`, a mandatory prior-art gate (`prior_art_enabled`, default on) with a dedicated literature-search budget plus same-cycle evidence, frontier rotation (`max_consecutive_same_frontier`, default 2), an LLM compressor, a hard citation gate, verbatim-quote checks for numeric claims, and a code-level URL grounding filter. Mid-cycle crashes resume at `prior_art` or `compress` from `state.json`. Per-project telemetry is persisted atomically in `telemetry.json`.

### Experimenter (`research_loop.experiments`)

Sandboxed baseline/candidate runs, secret-stripped environments, timeout and memory caps, an immutable ledger, Pareto frontier, and automatic `dead_ends.md` writeback when a measured hypothesis is falsified. Stage 1 reads a compact ledger summary so later cycles do not revive disproven ideas.

### CLI

```bash
research-loop init ./workspace --topic "Filtered ANN Search" --brief examples/filtered-ann/brief.md
research-loop run ./workspace --cycles 3
research-loop run ./workspace --daemon
research-loop status ./workspace
research-loop digest ./workspace
research-loop doctor
research-loop serve --host 127.0.0.1 --port 8765
research-loop mcp
research-loop escalations
research-loop export ./workspace --format paper --output ./paper
research-loop experiment run ./workspace --spec ./experiment.json
research-loop experiment list ./workspace
research-loop experiment frontier ./workspace
```

Experiment specs name a local `target_dir`, `baseline_cmd`, `candidate_cmd`, and metric directions. Commands that install packages, fetch the network, or match destructive shell patterns are queued for human approval instead of running. Measured numbers come only from `results.json`. See [SECURITY.md](SECURITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests
pytest
```

Python 3.11+ is required. Runtime dependencies are `httpx` and `pyyaml`. Default tests mock LLM and HTTP.

## Releasing

Push a version tag to build the desktop installers and Python package, then publish a GitHub Release after every job succeeds:

```bash
git tag v0.10.0
git push origin v0.10.0
```

The workflow reads the matching `CHANGELOG.md` section for that version. If the section is missing, GitHub generates the notes.

To build artifacts without publishing, open **Actions → Release → Run workflow**. Leave **few** off to build Linux, Windows, Apple Silicon Mac, and Intel Mac. Turn **few** on for Linux and Apple Silicon Mac only. Download the files from the workflow run page.

Updater signatures are optional. Until `TAURI_SIGNING_PRIVATE_KEY` and a real `plugins.updater.pubkey` in `desktop/src-tauri/tauri.conf.json` are both set, the release still publishes unsigned installers. After the key is configured, tagged releases also publish `latest.json` for in-app updates. See [`docs/RELEASING.md`](docs/RELEASING.md).

## License

MIT. See [LICENSE](LICENSE).
