# Releasing Research Loop

Push a version tag to build the desktop installers and Python package, then publish a GitHub Release after every job succeeds:

```bash
git tag v0.10.0
git push origin v0.10.0
```

That starts [`.github/workflows/release.yml`](../.github/workflows/release.yml). Unsigned installers still publish when the updater signing secret is absent.

Keep `pyproject.toml`, `src/research_loop/__init__.py`, `desktop/package.json`, `desktop/src-tauri/Cargo.toml`, and `desktop/src-tauri/tauri.conf.json` on the same version as the tag.

## One-time updater signing key (about 2 minutes)

Tauri will not install an update unless the artifact signature matches the public key baked into the app. Generate the key pair once, store the private half in GitHub, and paste the public half into the Tauri config. Never commit the private key.

1. From `desktop/`, generate the key pair:

```bash
npx @tauri-apps/cli signer generate -- -w ~/.tauri/research-loop.key
```

The command prints a public key and writes:

- `~/.tauri/research-loop.key` — private key
- `~/.tauri/research-loop.key.pub` — public key

2. In the GitHub repository, open **Settings → Secrets and variables → Actions** and add:

- `TAURI_SIGNING_PRIVATE_KEY`: the full contents of `~/.tauri/research-loop.key`
- `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`: the password you chose, if any

3. Paste the public key string into `plugins.updater.pubkey` in [`desktop/src-tauri/tauri.conf.json`](../desktop/src-tauri/tauri.conf.json), replacing `REPLACE_WITH_TAURI_UPDATER_PUBLIC_KEY`.

4. Commit only the public-key config change. Do not commit `*.key` files.

After that, a tagged release signs updater artifacts when `TAURI_SIGNING_PRIVATE_KEY` is non-empty, sets `bundle.createUpdaterArtifacts` for that build, and publishes `latest.json` to:

`https://github.com/ahmadshah2103/research-loop/releases/latest/download/latest.json`

Until both the secret and a real public key are present, local `cargo check`, `cargo test`, `npm run build`, and unsigned GitHub Releases keep working. The desktop Settings drawer falls back to the GitHub Releases page.

## Manual builds

To build artifacts without publishing, open **Actions → Release → Run workflow**. Leave **few** off to build Linux, Windows, Apple Silicon Mac, and Intel Mac. Turn **few** on for Linux and Apple Silicon Mac only.
