# research-loop

24/7 autonomous research engine for people without large local GPUs. It rotates Gemini API keys first, falls back across OpenAI-compatible providers, and sleeps cleanly until quota refill instead of crashing or busy-looping. The engine *discovers* — following surprise and prediction error — rather than turning into an infinite scraper.

## Vision

Most "autonomous research" agents either burn a single API key until it rate-limits, or they wander a topic graph forever. `research-loop` is built to run unattended:

- Stay within free-tier and multi-key budgets.
- Keep a compact living memory so day 30 looks like day 1.
- Prefer anomalies, contradictions, and failed predictions over popular topics.

Milestone 1 shipped the substrate: a resilient LLM key-pool router and a crash-safe research state store. Milestone 2 adds pluggable grounded search, the 4-stage cognitive loop, a CLI, and an auditable dossier.

## Design principles

1. **Follow surprise, not topics.** Living state stays in size-capped markdown: `beliefs.md`, `tensions.md`, `analogies.md`, `dead_ends.md`, `discoveries.md`, plus `archive/`.
2. **Separate generating from judging.** Distinct LLM passes per cycle so the same model is never asked to invent and then bless its own ideas.
3. **Aggressive compression (Day 30 = Day 1).** Hard item and byte caps on living files; overflow moves to `archive/` so nothing is lost.
4. **Dry-vein / stagnation breaker.** `state.json` tracks consecutive cycles without a belief shift or tension resolution (`dry_cycles`). After 3 dry cycles the next Target stage is a forced zoom-out or lateral pivot.
5. **Resilient 24/7 routing.** Rotate keys, fall back across providers, isolate revoked keys, and sleep until the earliest refill window.
6. **Ground every claim.** Search results and dossier citations carry verified `http`/`https` URLs.

## Milestone 1 components

### Key pool router (`research_loop.router`)

- Typed `LLMRequest` / `LLMResponse` / `ProviderAdapter` interface (system prompt, messages, temperature, max tokens, optional JSON mode).
- **Gemini adapter** over the Generative Language REST API (`httpx`, no vendor SDK). Parses `429`, `Retry-After` (seconds or HTTP-date), daily vs per-minute quota, `401`/`403`, and `5xx`.
- **OpenAI-compatible adapter** with arbitrary `base_url` and extra headers (OpenAI, OpenRouter, Groq, Cerebras, local Ollama, …), including `x-ratelimit-reset-*`.
- Multiple keys per provider, ordered provider fallback, sliding-window RPM, configurable RPD reset (`utc_midnight`, `pacific_midnight`, or `rolling_24h`), and per-key cooldowns. Gemini defaults to `gemini-2.5-flash` and Pacific midnight, matching Google AI Studio daily quota reset.
- Optional router state persistence (`export_state()` / `save_state()`) keyed by masked `key_id` so cooldowns, RPD counters, and disabled flags survive restarts without writing raw API keys.
- Hot-switch to the next eligible key on quota or transient errors. Bad keys are disabled without taking down the pool.
- When every key is exhausted, compute the earliest refill timestamp and sleep via injectable `clock_fn` / `sleep_fn`. A clear error is raised only if no keys are configured or every key is permanently disabled.

### State store (`research_loop.state`)

- Workspace with atomic `state.json` (`cycle_number`, `current_stage`, `dry_cycles`, `daily_counts`, `active_tension_id`, `last_updated`, metadata).
- Five living markdown files plus `archive/` for overflow.
- Every write goes to a same-directory temp file, `flush` + `os.fsync()`, then `os.replace()`.
- Deterministic markdown entries (id, timestamp, content, metadata) that round-trip through parse/render.
- Adding or updating entries enforces `max_items` and `max_bytes`; overflow is archived before the living file is replaced.
- Overflow eviction prefers unpinned `resolved` / `superseded` entries, then other unpinned entries, and only then pinned items. Default caps are ~15–20 items and ~4–8 KB per living file.
- `ResearchStateStore` is an alias of `StateStore`.

## Milestone 2 components

### Pluggable grounded search (`research_loop.search`)

- `SearchAdapter` protocol and typed `SearchResult` (`title`, `url`, `snippet`, `published_at`, `source`, `metadata`). Every result must carry a verified `http`/`https` URL.
- **Context.dev adapter** (`CONTEXT_DEV_API_KEY`): `POST /v1/search`, honors `429` / `Retry-After`, and falls back instead of crashing.
- **arXiv adapter**: free Atom API at `https://export.arxiv.org/api/query` with polite pacing. Parses title, abstract snippet, canonical abs URL, authors, and published date.
- **Open web fallback**: DuckDuckGo HTML/lite, then OpenAlex, then Wikipedia — no API key required.
- **URL fetcher**: `httpx` with timeout, byte-size cap, HTML-to-text extraction, and rejection of non-text responses.
- **SearchRouter**: ordered fallback, canonical-URL dedupe, and a strict per-cycle query budget (default 3).

### 4-stage cognitive loop (`research_loop.loop`)

Each cycle checkpoints after every stage in `state.json` so a crash resumes at the next stage without repeating completed work.

1. **Target** — read living state + `brief.md` and pick **one** falsifiable hypothesis or unresolved tension. If `dry_cycles >= 3`, force a zoom-out / lateral pivot.
2. **Explore / Associate** — bounded grounded search using Stage 1 keyword `search_queries` (default 2), optional page fetches, prediction errors, and structural analogies. Every analogy must include `where_it_breaks`.
3. **Cold Skeptic / Falsifier** — separate adversarial LLM call. Verdict is `survives`, `narrowed`, or `falsified`. Falsifications record *what killed it* (with URLs) in `dead_ends.md`. May spend one remaining query on `falsification_query`.
4. **Compress** — update living files (`status: resolved` / `superseded`, `pinned` as needed), track `dry_cycles`, advance `cycle_number`, reset stage to `idle`, and persist router state when configured.

LLM JSON is parsed defensively: markdown fences are stripped, required fields are validated, and malformed payloads are retried/repaired. Each stage uses its own temperature (`target=0.3`, `explore=0.7`, `falsify=0.1`, `repair=0.0`). URLs that never appeared in the cycle's search/fetch evidence are stripped before living-state writes and dossier rendering.

### CLI

```bash
research-loop init ./lab --topic "sparse coding and prediction error"
research-loop run ./lab --cycles 3
research-loop run ./lab --daemon
research-loop status ./lab
research-loop digest ./lab --output ./lab/dossier.md
```

- `init` creates the workspace, `brief.md`, starter `config.yaml` (if absent), `state.json`, and living markdown files.
- `run --cycles N` executes N cycles. `run --daemon` runs until SIGINT/SIGTERM. Rate-limit waits sleep until refill.
- `status` prints cycle, stage, `dry_cycles`, living-file usage vs caps, active tension, and daily counts.
- `digest` writes an auditable `dossier.md`: brief, metadata, belief shifts, analogies with `where_it_breaks`, dead ends, open tensions, experiment proposals, and a deduplicated citation index.

## Configuration

YAML supports `${ENV_VAR}` interpolation. Keys can also come from the environment.

```yaml
providers:
  - name: gemini
    type: gemini
    priority: 0
    model: gemini-2.5-flash
    api_keys:
      - ${GEMINI_API_KEY_1}
      - ${GEMINI_API_KEY_2}
    rpm: 15
    rpd: 1500
    rpd_reset: pacific_midnight   # or utc_midnight / rolling_24h
    timeout_seconds: 60

  - name: groq
    type: openai_compatible
    priority: 1
    base_url: https://api.groq.com/openai/v1
    model: llama-3.3-70b-versatile
    api_keys:
      - ${GROQ_API_KEY}
    extra_headers: {}
    rpm: 30
    rpd: 1000
    rpd_reset: utc_midnight

state:
  workspace_dir: ./workspace
  caps:
    beliefs: { max_items: 20, max_bytes: 6144 }
    tensions: { max_items: 16, max_bytes: 5120 }
    analogies: { max_items: 16, max_bytes: 4096 }
    dead_ends: { max_items: 16, max_bytes: 5120 }
    discoveries: { max_items: 20, max_bytes: 6144 }

router:
  default_cooldown_seconds: 60
  transient_cooldown_seconds: 5

search:
  adapters: [context_dev, arxiv, open_web]
  max_queries_per_cycle: 3
  max_results_per_query: 5
  fetch_top_pages: 2
  timeout_seconds: 20
  max_fetch_bytes: 500000
  arxiv_min_interval_seconds: 3.0

loop:
  dry_cycle_threshold: 3
  max_json_retries: 2
  explore_queries: 2
  falsify_queries: 1
  persist_router_state: true
  temperatures:
    target: 0.3
    explore: 0.7
    falsify: 0.1
    compress: 0.2
    repair: 0.0
```

Environment fallbacks (comma-separated keys):

- `GEMINI_API_KEYS`, `GEMINI_MODEL`
- `OPENAI_API_KEYS` or `OPENAI_COMPAT_API_KEYS`, `OPENAI_BASE_URL`, `OPENAI_MODEL`
- `CONTEXT_DEV_API_KEY` — optional grounded web search
- `RESEARCH_LOOP_CONFIG` — path to a YAML file

API keys are masked in logs, `repr()`, and error messages.

See [`config.example.yaml`](config.example.yaml).

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

export GEMINI_API_KEY_1=...
# optional:
export CONTEXT_DEV_API_KEY=...

research-loop init ./lab --topic "your research question"
research-loop run ./lab --cycles 1
research-loop status ./lab
research-loop digest ./lab
```

Search still works without `CONTEXT_DEV_API_KEY` via arXiv and the open-web fallback. An LLM provider key is required to run cycles.

## Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests
pytest
```

Python 3.11+ is required. Runtime dependencies are `httpx` and `pyyaml`. Tests mock LLM and HTTP; they make no live network calls.

## License

MIT. See [LICENSE](LICENSE).
