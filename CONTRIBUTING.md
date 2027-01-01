# Contributing

Thanks for helping improve `research-loop`.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests
pytest
```

Python 3.11+ is required. Default tests are offline and mock LLM/search traffic. The `live` marker is excluded from CI.

## Pull requests

1. Fork the repository and create a focused branch.
2. Keep runtime dependencies minimal (`httpx`, `pyyaml`).
3. Do not commit API keys, `.env`, `config.yaml`, `secrets.json`, or workspace state.
4. Add or update tests for behavior changes, including security regressions when you touch fetch, paths, or the API.
5. Run `ruff check src tests` and `pytest` before opening the PR.
6. Describe the user-visible change and any contract impact on the localhost API (`/api/v1/...`).

## Code guidelines

- Prefer the standard library for the control API (`http.server`).
- Use `yaml.safe_load`, atomic writes, and secret redaction helpers already in the tree.
- Keep the cognitive loop two-phase: Stages 1–2 stay optimistic and divergent; Stage 3+ stays skeptical.
- The Prior-Art Gate must consider papers fetched earlier in the same cycle.
- Do not add destructive MCP tools. Sensitive actions go through the escalation queue.

## Desktop app

The Tauri desktop shell lives in a separate change set and talks to `research-loop serve`. Do not add a `desktop/` tree in engine PRs unless that work is explicitly in scope.
