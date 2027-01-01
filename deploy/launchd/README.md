# macOS launchd

Keep `research-loop run --daemon` alive across logins and crashes.

1. Install the package into a virtualenv and note the absolute binary path (`which research-loop`).
2. Create the workspace and logs directory.
3. Copy `com.research-loop.daemon.plist` and replace every `REPLACE_WITH_*` placeholder:
   - `REPLACE_WITH_RESEARCH_LOOP_BIN` — absolute path to the `research-loop` executable
   - `REPLACE_WITH_WORKSPACE` — absolute workspace path
   - `REPLACE_WITH_VENV_BIN` — directory that contains the executable
   - `REPLACE_WITH_LOG_DIR` — writable log directory
   - `REPLACE_WITH_GEMINI_API_KEYS` — comma-separated Gemini keys
   - optional Context.dev / OpenAI placeholders may be left empty
4. Initialize once:

```bash
research-loop init /absolute/workspace \
  --topic "Filtered ANN Search" \
  --brief /absolute/repo/examples/filtered-ann/brief.md
```

5. Install and start:

```bash
mkdir -p ~/Library/LaunchAgents /absolute/logs
cp deploy/launchd/com.research-loop.daemon.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.research-loop.daemon.plist
```

`RunAtLoad` starts the daemon at login. `KeepAlive` restarts it if the process exits. Stdout and stderr go to the log paths in the plist.

Stop with:

```bash
launchctl unload ~/Library/LaunchAgents/com.research-loop.daemon.plist
```
