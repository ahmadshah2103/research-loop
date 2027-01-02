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

## Releasing

Maintainers publish a GitHub Release by tagging the commit on `main`:

```bash
git tag v0.10.0
git push origin v0.10.0
```

That starts [`.github/workflows/release.yml`](.github/workflows/release.yml). It builds:

- Linux: `.deb`, `.rpm`, `.AppImage`
- Windows: NSIS `-setup.exe`
- macOS Apple Silicon and Intel: `.app`, `.dmg`, and `.app.tar.gz`
- Python: wheel and sdist

Desktop jobs build a PyInstaller sidecar with `python scripts/build_sidecar.py --target <triple>` and pass `desktop/src-tauri/tauri.release.conf.json` so the installer includes `research-loop-server`. Local `cargo check` does not require that binary.

When every build succeeds, the workflow writes `SHA256SUMS.txt` and creates the release `Research Loop <version>`. Notes come from the matching `CHANGELOG.md` heading, or from `--generate-notes` when that heading is absent.

To try the matrix without publishing, use **Actions → Release → Run workflow**. The boolean input **few** (`Only Linux and Apple Silicon Mac, faster/cheaper`) defaults to `false`. Manual runs upload artifacts on the workflow page and skip `gh release create`.

Keep `pyproject.toml`, `src/research_loop/__init__.py`, `desktop/package.json`, `desktop/src-tauri/Cargo.toml`, and `desktop/src-tauri/tauri.conf.json` on the same version as the tag.

Optional Tauri updater signing uses the `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` repository secrets plus a real `plugins.updater.pubkey` in `tauri.conf.json`. If neither half is set, signing is skipped and the unsigned installers still ship. Setup steps: [`docs/RELEASING.md`](docs/RELEASING.md).
