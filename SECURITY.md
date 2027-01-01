# Security Policy

## Supported versions

Security fixes land on the latest `0.5.x` release of `research-loop`.

## Reporting a vulnerability

Please report security issues privately to the repository owner rather than opening a public GitHub issue. Include:

- A description of the issue and its impact
- Steps to reproduce
- Affected versions
- Any suggested fix, if you have one

You should receive an acknowledgement within a few days. Please give us a reasonable window to ship a fix before any public disclosure.

## Scope and hardening notes

`research-loop` is a local research engine. The control API is designed to run on loopback only.

- API keys are never returned by `GET /api/v1/keys`. Responses include only `configured`, `key_count`, and a `masked_preview`.
- Keys pasted through the API are stored in `~/.config/research-loop/secrets.json` with `0o600` permissions, outside any git repository.
- Logs, exceptions, and CLI errors redact known secrets, bearer tokens, and `api_key` query parameters.
- YAML configuration is loaded with `yaml.safe_load` only.
- Project identifiers are strict slugs (`[a-z0-9][a-z0-9-]{0,62}`). Path separators, `..`, and encoded traversal are rejected.
- URL fetches allow only `http`/`https` and refuse loopback, private, link-local, metadata, multicast, and credentialed URLs.
- Workspace files, telemetry, and the key store are written atomically (`flush` + `fsync` + `os.replace`).
- `SIGINT` / `SIGTERM` request a graceful stop of running loops and the API server.
- The MCP server exposes only non-destructive tools. Delete, wipe, shell, file overwrite, and API-key access are refused and queued for human approval.
- Completed cycles are snapshotted under `snapshots/cycle_XXXX/` and are not overwritten.
- Mutating API requests (`POST`/`PUT`/`PATCH`/`DELETE`) are accepted only when `Host` is `127.0.0.1`, `localhost`, or `::1`. If an `Origin` header is present, it must be `http://localhost:*`, `http://127.0.0.1:*`, `tauri://localhost`, or `https://tauri.localhost`. This blocks cross-site browser CSRF and DNS-rebinding attempts against the local control plane.

## Out of scope

- Binding the API to a public interface (`--allow-non-loopback`) without additional authentication is unsupported.
- Compromise of the local user account that can already read `secrets.json`.
