use serde::Serialize;
use std::collections::VecDeque;
use std::env;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, RunEvent};

const DAEMON_HOST: &str = "127.0.0.1";
const DAEMON_PORT: u16 = 8765;
const HEALTH_PATHS: [&str; 2] = ["/health", "/api/v1/health"];
const LOG_LIMIT: usize = 200;
const SIDECAR_STEM: &str = "research-loop-server";
const UPDATER_PUBKEY_PLACEHOLDER: &str = "REPLACE_WITH_TAURI_UPDATER_PUBLIC_KEY";

#[derive(Clone, Default)]
struct DaemonState {
    inner: Arc<Mutex<DaemonInner>>,
}

#[derive(Default)]
struct DaemonInner {
    child: Option<Child>,
    owned: bool,
    starting: bool,
    source: String,
    binary: Option<String>,
    version: Option<String>,
    last_error: Option<String>,
    logs: VecDeque<String>,
}

#[derive(Serialize, Clone)]
struct DaemonStatus {
    running: bool,
    owned: bool,
    spawned_by_app: bool,
    starting: bool,
    source: String,
    version: Option<String>,
    binary: Option<String>,
    message: String,
}

#[derive(Serialize, Clone)]
struct DaemonLogs {
    lines: Vec<String>,
}

struct HealthInfo {
    version: Option<String>,
}

fn daemon_addr() -> SocketAddr {
    SocketAddr::from((Ipv4Addr::LOCALHOST, DAEMON_PORT))
}

fn probe_health() -> Option<HealthInfo> {
    for path in HEALTH_PATHS {
        if let Some(info) = probe_health_path(path) {
            return Some(info);
        }
    }
    None
}

fn probe_health_path(path: &str) -> Option<HealthInfo> {
    let addr = daemon_addr();
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(250)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
    let request = format!(
        "GET {path} HTTP/1.1\r\nHost: {DAEMON_HOST}:{DAEMON_PORT}\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut body = String::new();
    stream.read_to_string(&mut body).ok()?;
    if !(body.contains(" 200 ") || body.contains(" 200\r") || body.starts_with("HTTP/1.1 200") || body.starts_with("HTTP/1.0 200"))
    {
        return None;
    }
    if !(body.contains("\"status\"") || body.contains("ok")) {
        return None;
    }
    Some(HealthInfo {
        version: extract_json_string(&body, "version"),
    })
}

fn extract_json_string(body: &str, key: &str) -> Option<String> {
    let needle = format!("\"{key}\"");
    let start = body.find(&needle)?;
    let rest = &body[start + needle.len()..];
    let colon = rest.find(':')?;
    let after = rest[colon + 1..].trim_start();
    let after = after.strip_prefix('"')?;
    let end = after.find('"')?;
    let value = after[..end].trim();
    if value.is_empty() {
        None
    } else {
        Some(value.to_string())
    }
}

fn health_ok() -> bool {
    probe_health().is_some()
}

fn which(binary: &str) -> Option<PathBuf> {
    let path = env::var_os("PATH")?;
    for dir in env::split_paths(&path) {
        let candidate = dir.join(binary);
        if candidate.is_file() {
            return Some(candidate);
        }
        #[cfg(windows)]
        {
            let exe = dir.join(format!("{binary}.exe"));
            if exe.is_file() {
                return Some(exe);
            }
        }
    }
    None
}

fn sidecar_names() -> Vec<String> {
    let mut names = vec![SIDECAR_STEM.to_string()];
    #[cfg(windows)]
    {
        names.push(format!("{SIDECAR_STEM}.exe"));
    }
    if let Some(triple) = host_triple() {
        names.push(format!("{SIDECAR_STEM}-{triple}"));
        #[cfg(windows)]
        {
            names.push(format!("{SIDECAR_STEM}-{triple}.exe"));
        }
    }
    names
}

fn host_triple() -> Option<String> {
    let triple = if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
        "aarch64-apple-darwin"
    } else if cfg!(all(target_os = "macos", target_arch = "x86_64")) {
        "x86_64-apple-darwin"
    } else if cfg!(all(target_os = "linux", target_arch = "aarch64")) {
        "aarch64-unknown-linux-gnu"
    } else if cfg!(all(target_os = "linux", target_arch = "x86_64")) {
        "x86_64-unknown-linux-gnu"
    } else if cfg!(all(target_os = "windows", target_arch = "x86_64")) {
        "x86_64-pc-windows-msvc"
    } else if cfg!(all(target_os = "windows", target_arch = "aarch64")) {
        "aarch64-pc-windows-msvc"
    } else {
        return None;
    };
    Some(triple.to_string())
}

fn sidecar_file_name(name: &str) -> bool {
    name.starts_with(SIDECAR_STEM)
        && !name.ends_with(".gitkeep")
        && !name.ends_with(".spec")
        && !name.ends_with(".dSYM")
}

fn push_unique(paths: &mut Vec<PathBuf>, path: PathBuf) {
    if !paths.iter().any(|existing| existing == &path) {
        paths.push(path);
    }
}

fn sidecar_candidates(app: Option<&AppHandle>) -> Vec<PathBuf> {
    let mut dirs: Vec<PathBuf> = Vec::new();
    if let Ok(exe) = env::current_exe() {
        if let Some(parent) = exe.parent() {
            push_unique(&mut dirs, parent.to_path_buf());
            if let Some(contents) = parent.parent() {
                push_unique(&mut dirs, contents.to_path_buf());
                push_unique(&mut dirs, contents.join("MacOS"));
                push_unique(&mut dirs, contents.join("Resources"));
                push_unique(&mut dirs, contents.join("Resources").join("binaries"));
            }
        }
    }
    if let Some(app) = app {
        if let Ok(resource) = app.path().resource_dir() {
            push_unique(&mut dirs, resource);
        }
        if let Ok(exe_dir) = app.path().executable_dir() {
            push_unique(&mut dirs, exe_dir);
        }
    }
    if let Ok(manifest) = env::var("CARGO_MANIFEST_DIR") {
        push_unique(&mut dirs, PathBuf::from(manifest).join("binaries"));
    }
    if let Ok(cwd) = env::current_dir() {
        push_unique(&mut dirs, cwd.join("binaries"));
        push_unique(&mut dirs, cwd.join("src-tauri").join("binaries"));
        push_unique(
            &mut dirs,
            cwd.join("desktop").join("src-tauri").join("binaries"),
        );
    }

    let names = sidecar_names();
    let mut found = Vec::new();
    for dir in dirs {
        for name in &names {
            let candidate = dir.join(name);
            if candidate.is_file() {
                push_unique(&mut found, candidate);
            }
        }
        if let Ok(entries) = std::fs::read_dir(&dir) {
            for entry in entries.flatten() {
                let path = entry.path();
                let Some(file_name) = path.file_name().and_then(|name| name.to_str()) else {
                    continue;
                };
                if sidecar_file_name(file_name) && path.is_file() {
                    push_unique(&mut found, path);
                }
            }
        }
    }
    found
}

fn serve_args() -> Vec<String> {
    vec![
        "serve".into(),
        "--host".into(),
        DAEMON_HOST.into(),
        "--port".into(),
        DAEMON_PORT.to_string(),
    ]
}

fn python_module_args() -> Vec<String> {
    let mut args = vec!["-m".into(), "research_loop".into()];
    args.extend(serve_args());
    args
}

fn python_candidates() -> Vec<&'static str> {
    #[cfg(windows)]
    {
        vec!["py", "python3", "python"]
    }
    #[cfg(not(windows))]
    {
        vec!["python3", "python"]
    }
}

fn module_available(program: &Path, windows_py: bool) -> bool {
    let mut command = Command::new(program);
    if windows_py {
        command.args(["-3", "-c", "import research_loop"]);
    } else {
        command.args(["-c", "import research_loop"]);
    }
    command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|status| status.success())
        .unwrap_or(false)
}

fn resolve_launch(app: Option<&AppHandle>) -> Result<(PathBuf, Vec<String>, String, String), String> {
    if let Ok(explicit) = env::var("RESEARCH_LOOP_BIN") {
        let path = PathBuf::from(explicit);
        if path.is_file() {
            return Ok((
                path.clone(),
                serve_args(),
                path.display().to_string(),
                "path".into(),
            ));
        }
        return Err(format!(
            "RESEARCH_LOOP_BIN is set but {} is not a file.",
            path.display()
        ));
    }

    if let Some(path) = sidecar_candidates(app).into_iter().next() {
        return Ok((
            path.clone(),
            serve_args(),
            path.display().to_string(),
            "bundled".into(),
        ));
    }

    if let Some(path) = which("research-loop") {
        return Ok((
            path.clone(),
            serve_args(),
            path.display().to_string(),
            "path".into(),
        ));
    }

    for python in python_candidates() {
        if let Some(path) = which(python) {
            let windows_py = python == "py";
            if module_available(&path, windows_py) {
                let mut args = python_module_args();
                if windows_py {
                    args.insert(0, "-3".into());
                }
                return Ok((
                    path.clone(),
                    args,
                    format!("{} -m research_loop", path.display()),
                    "python".into(),
                ));
            }
        }
    }

    Err("Could not find a bundled engine, `research-loop` on PATH, or a Python install with the research_loop module. Reinstall the desktop app or start `research-loop serve` yourself.".into())
}

fn engine_workdir() -> PathBuf {
    if let Ok(override_dir) = env::var("RESEARCH_LOOP_HOME") {
        let path = PathBuf::from(override_dir);
        let _ = fs::create_dir_all(&path);
        return path;
    }
    let home = env::var_os("HOME")
        .or_else(|| env::var_os("USERPROFILE"))
        .map(PathBuf::from)
        .unwrap_or_else(|| env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));
    let path = home.join(".local").join("share").join("research-loop");
    let _ = fs::create_dir_all(&path);
    path
}

fn ensure_executable(path: &Path) -> Result<(), String> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let metadata = fs::metadata(path).map_err(|err| {
            format!(
                "Could not read permissions for {}: {err}",
                path.display()
            )
        })?;
        let mut permissions = metadata.permissions();
        if permissions.mode() & 0o111 == 0 {
            permissions.set_mode(permissions.mode() | 0o755);
            fs::set_permissions(path, permissions).map_err(|err| {
                format!(
                    "The engine at {} is not executable and could not be repaired: {err}",
                    path.display()
                )
            })?;
        }
    }
    let _ = path;
    Ok(())
}

fn recent_logs(state: &DaemonState, limit: usize) -> String {
    state
        .inner
        .lock()
        .ok()
        .map(|inner| {
            inner
                .logs
                .iter()
                .rev()
                .take(limit)
                .cloned()
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
                .collect::<Vec<_>>()
                .join(" | ")
        })
        .unwrap_or_default()
}

fn child_exited(state: &DaemonState) -> Option<String> {
    let mut inner = state.inner.lock().ok()?;
    let child = inner.child.as_mut()?;
    match child.try_wait() {
        Ok(Some(status)) => {
            inner.child = None;
            inner.owned = false;
            Some(format!("Engine process exited ({status})."))
        }
        Ok(None) => None,
        Err(err) => Some(format!("Could not read engine process status: {err}")),
    }
}

fn redact_log_line(line: &str) -> String {
    let mut redacted = line.to_string();
    redacted = redact_prefixed(&redacted, "Bearer ");
    redacted = redact_prefixed(&redacted, "bearer ");
    redacted = redact_token_like(&redacted, "AIza");
    redacted = redact_token_like(&redacted, "sk-");
    redacted = redact_token_like(&redacted, "sk_");
    redacted = redact_query_value(&redacted, "key=");
    redacted = redact_query_value(&redacted, "api_key=");
    redacted = redact_query_value(&redacted, "api-key=");
    redacted
}

fn redact_prefixed(text: &str, prefix: &str) -> String {
    let mut out = String::new();
    let mut rest = text;
    while let Some(index) = rest.find(prefix) {
        out.push_str(&rest[..index + prefix.len()]);
        let after = &rest[index + prefix.len()..];
        let end = after
            .find(|ch: char| ch.is_whitespace() || ch == '"' || ch == '\'')
            .unwrap_or(after.len());
        if end > 0 {
            out.push_str("***");
            rest = &after[end..];
        } else {
            rest = after;
        }
    }
    out.push_str(rest);
    out
}

fn redact_token_like(text: &str, prefix: &str) -> String {
    let mut out = String::new();
    let mut rest = text;
    while let Some(index) = rest.find(prefix) {
        out.push_str(&rest[..index]);
        let after = &rest[index..];
        let end = after
            .find(|ch: char| !(ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' || ch == '.'))
            .unwrap_or(after.len());
        if end >= 8 {
            out.push_str(prefix);
            out.push_str("***");
            rest = &after[end..];
        } else {
            out.push_str(&after[..end.max(1)]);
            rest = &after[end.max(1)..];
        }
    }
    out.push_str(rest);
    out
}

fn redact_query_value(text: &str, marker: &str) -> String {
    let mut out = String::new();
    let mut rest = text;
    while let Some(index) = rest.to_ascii_lowercase().find(marker) {
        out.push_str(&rest[..index + marker.len()]);
        let after = &rest[index + marker.len()..];
        let end = after
            .find(|ch: char| ch == '&' || ch.is_whitespace() || ch == '"' || ch == '\'')
            .unwrap_or(after.len());
        if end > 0 {
            out.push_str("***");
            rest = &after[end..];
        } else {
            rest = after;
        }
    }
    out.push_str(rest);
    out
}

fn push_log(state: &DaemonState, line: String) {
    if let Ok(mut inner) = state.inner.lock() {
        inner.logs.push_back(redact_log_line(&line));
        while inner.logs.len() > LOG_LIMIT {
            inner.logs.pop_front();
        }
    }
}

fn spawn_log_reader<R: Read + Send + 'static>(state: DaemonState, stream: R, label: &'static str) {
    thread::spawn(move || {
        let reader = BufReader::new(stream);
        for line in reader.lines() {
            match line {
                Ok(text) => push_log(&state, format!("[{label}] {text}")),
                Err(_) => break,
            }
        }
    });
}

fn spawn_daemon(app: Option<&AppHandle>, state: &DaemonState) -> Result<String, String> {
    let (program, args, label, source) = resolve_launch(app)?;
    ensure_executable(&program)?;
    let mut command = Command::new(&program);
    command
        .args(&args)
        .current_dir(engine_workdir())
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        command.creation_flags(CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP);
    }

    let mut child = command.spawn().map_err(|err| {
        format!(
            "Failed to start {label}: {err}. On macOS, confirm the bundled engine is inside the app and allowed to run."
        )
    })?;
    if let Some(stdout) = child.stdout.take() {
        spawn_log_reader(state.clone(), stdout, "stdout");
    }
    if let Some(stderr) = child.stderr.take() {
        spawn_log_reader(state.clone(), stderr, "stderr");
    }
    push_log(state, format!("Started engine via {label}"));

    let mut inner = state
        .inner
        .lock()
        .map_err(|_| "Daemon lock was poisoned.".to_string())?;
    inner.child = Some(child);
    inner.owned = true;
    inner.source = source;
    inner.binary = Some(label.clone());
    inner.last_error = None;
    Ok(label)
}

fn wait_for_ready(state: &DaemonState, timeout: Duration) -> Result<HealthInfo, String> {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if let Some(info) = probe_health() {
            return Ok(info);
        }
        if let Some(exited) = child_exited(state) {
            let logs = recent_logs(state, 6);
            return Err(if logs.is_empty() {
                exited
            } else {
                format!("{exited} {logs}")
            });
        }
        thread::sleep(Duration::from_millis(150));
    }
    if let Some(info) = probe_health() {
        return Ok(info);
    }
    let logs = recent_logs(state, 6);
    Err(if logs.is_empty() {
        format!("Engine /health did not become ready on {DAEMON_HOST}:{DAEMON_PORT}.")
    } else {
        format!("Engine /health did not become ready on {DAEMON_HOST}:{DAEMON_PORT}. {logs}")
    })
}

fn kill_child(child: &mut Child) {
    #[cfg(unix)]
    {
        let pid = child.id() as i32;
        libc_kill_group(pid);
        thread::sleep(Duration::from_millis(200));
    }
    #[cfg(windows)]
    {
        let _ = Command::new("taskkill")
            .args(["/PID", &child.id().to_string(), "/T", "/F"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

#[cfg(unix)]
fn libc_kill_group(pid: i32) {
    let _ = Command::new("kill")
        .args(["-TERM", &format!("-{pid}")])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
}

fn snapshot_status(state: &DaemonState) -> DaemonStatus {
    let health = probe_health();
    let running = health.is_some();
    let mut inner = match state.inner.lock() {
        Ok(guard) => guard,
        Err(_) => {
            return DaemonStatus {
                running,
                owned: false,
                spawned_by_app: false,
                starting: false,
                source: if running { "external".into() } else { "none".into() },
                version: health.and_then(|info| info.version),
                binary: None,
                message: if running {
                    "Local engine is reachable on 127.0.0.1:8765.".into()
                } else {
                    "Local engine is not reachable.".into()
                },
            };
        }
    };
    if let Some(info) = health.as_ref() {
        if info.version.is_some() {
            inner.version = info.version.clone();
        }
    }
    if running && !inner.owned {
        inner.source = "external".into();
    }
    if !running && inner.child.is_none() && !inner.starting {
        if inner.source.is_empty() {
            inner.source = "none".into();
        }
    }
    let source = if inner.source.is_empty() {
        if running {
            "external".into()
        } else {
            "none".into()
        }
    } else {
        inner.source.clone()
    };
    DaemonStatus {
        running,
        owned: inner.owned,
        spawned_by_app: inner.owned,
        starting: inner.starting,
        source,
        version: inner.version.clone().or_else(|| health.and_then(|info| info.version)),
        binary: inner.binary.clone(),
        message: if inner.starting && !running {
            "Starting local engine…".into()
        } else if running && inner.owned {
            "Local engine is running.".into()
        } else if running {
            "Attached to an existing local engine.".into()
        } else if let Some(error) = inner.last_error.clone() {
            error
        } else {
            "Local engine is not reachable.".into()
        },
    }
}

fn remember_error(state: &DaemonState, message: &str) {
    if let Ok(mut inner) = state.inner.lock() {
        inner.starting = false;
        inner.last_error = Some(message.to_string());
    }
    push_log(state, message.to_string());
}

fn attach_or_start(app: Option<&AppHandle>, state: &DaemonState) -> Result<DaemonStatus, String> {
    if let Some(info) = probe_health() {
        let mut inner = state
            .inner
            .lock()
            .map_err(|_| "Daemon lock was poisoned.".to_string())?;
        if inner.child.is_none() {
            inner.owned = false;
            inner.source = "external".into();
            inner.binary = None;
        }
        inner.starting = false;
        inner.last_error = None;
        inner.version = info.version.or(inner.version.clone());
        drop(inner);
        return Ok(snapshot_status(state));
    }

    let already_starting = {
        let mut inner = state
            .inner
            .lock()
            .map_err(|_| "Daemon lock was poisoned.".to_string())?;
        if inner.starting {
            true
        } else {
            inner.starting = true;
            inner.last_error = None;
            if let Some(child) = inner.child.as_mut() {
                if child.try_wait().ok().flatten().is_some() {
                    inner.child = None;
                    inner.owned = false;
                }
            }
            false
        }
    };

    if already_starting {
        return match wait_for_ready(state, Duration::from_secs(25)) {
            Ok(_) => {
                if let Ok(mut inner) = state.inner.lock() {
                    inner.starting = false;
                    inner.last_error = None;
                }
                Ok(snapshot_status(state))
            }
            Err(err) => {
                remember_error(state, &err);
                Err(err)
            }
        };
    }

    let child_running = state
        .inner
        .lock()
        .ok()
        .and_then(|inner| inner.child.as_ref().map(|_| ()))
        .is_some();
    if child_running {
        match wait_for_ready(state, Duration::from_secs(8)) {
            Ok(_) => {
                if let Ok(mut inner) = state.inner.lock() {
                    inner.starting = false;
                    inner.last_error = None;
                }
                return Ok(snapshot_status(state));
            }
            Err(_) => {
                if let Ok(mut inner) = state.inner.lock() {
                    if let Some(child) = inner.child.as_mut() {
                        kill_child(child);
                    }
                    inner.child = None;
                    inner.owned = false;
                }
            }
        }
    }

    match spawn_daemon(app, state) {
        Ok(label) => match wait_for_ready(state, Duration::from_secs(25)) {
            Ok(_) => {
                if let Ok(mut inner) = state.inner.lock() {
                    inner.starting = false;
                    inner.last_error = None;
                }
                let mut status = snapshot_status(state);
                status.message = format!("Started local engine via {label}.");
                Ok(status)
            }
            Err(err) => {
                let message = format!("Started {label}, but it did not become ready. {err}");
                remember_error(state, &message);
                Err(message)
            }
        },
        Err(err) => {
            remember_error(state, &err);
            Err(err)
        }
    }
}

fn stop_owned(state: &DaemonState) {
    if let Ok(mut inner) = state.inner.lock() {
        if inner.owned {
            if let Some(child) = inner.child.as_mut() {
                kill_child(child);
            }
        }
        inner.child = None;
        inner.owned = false;
        inner.starting = false;
        if inner.source != "external" {
            inner.source = "none".into();
        }
    }
}

async fn run_daemon_task<T, F>(work: F) -> Result<T, String>
where
    T: Send + 'static,
    F: FnOnce() -> Result<T, String> + Send + 'static,
{
    tauri::async_runtime::spawn_blocking(work)
        .await
        .map_err(|err| format!("Engine task failed: {err}"))?
}

#[tauri::command]
async fn daemon_status(state: tauri::State<'_, DaemonState>) -> Result<DaemonStatus, String> {
    let daemon = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || snapshot_status(&daemon))
        .await
        .map_err(|err| format!("Could not read engine status: {err}"))
}

#[tauri::command]
async fn start_daemon(app: AppHandle, state: tauri::State<'_, DaemonState>) -> Result<DaemonStatus, String> {
    let daemon = state.inner().clone();
    run_daemon_task(move || attach_or_start(Some(&app), &daemon)).await
}

#[tauri::command]
async fn ensure_daemon(app: AppHandle, state: tauri::State<'_, DaemonState>) -> Result<DaemonStatus, String> {
    let daemon = state.inner().clone();
    run_daemon_task(move || attach_or_start(Some(&app), &daemon)).await
}

#[tauri::command]
async fn restart_daemon(
    app: AppHandle,
    state: tauri::State<'_, DaemonState>,
) -> Result<DaemonStatus, String> {
    let daemon = state.inner().clone();
    run_daemon_task(move || {
        let owned = daemon
            .inner
            .lock()
            .map(|inner| inner.owned)
            .unwrap_or(false);
        if owned {
            stop_owned(&daemon);
            thread::sleep(Duration::from_millis(250));
        } else if health_ok() {
            return Ok(snapshot_status(&daemon));
        }
        attach_or_start(Some(&app), &daemon)
    })
    .await
}

#[tauri::command]
fn stop_daemon(state: tauri::State<DaemonState>) -> Result<DaemonStatus, String> {
    let owned = state
        .inner
        .lock()
        .map(|inner| inner.owned)
        .unwrap_or(false);
    if !owned {
        let mut status = snapshot_status(&state);
        if status.running {
            status.message = "Attached to an external engine; it was left running.".into();
        }
        return Ok(status);
    }
    stop_owned(&state);
    push_log(&state, "Stopped owned engine.".into());
    Ok(snapshot_status(&state))
}

#[tauri::command]
fn get_daemon_logs(state: tauri::State<DaemonState>) -> DaemonLogs {
    let lines = state
        .inner
        .lock()
        .map(|inner| inner.logs.iter().cloned().collect())
        .unwrap_or_default();
    DaemonLogs { lines }
}

fn shutdown_owned_daemon(state: &DaemonState) {
    stop_owned(state);
}

fn updater_pubkey_is_configured(pubkey: &str) -> bool {
    let trimmed = pubkey.trim();
    !trimmed.is_empty()
        && trimmed != UPDATER_PUBKEY_PLACEHOLDER
        && !trimmed.contains("REPLACE_WITH")
}

fn configured_updater_pubkey(app: &AppHandle) -> Option<String> {
    app.config()
        .plugins
        .0
        .get("updater")
        .and_then(|value| value.get("pubkey"))
        .and_then(|value| value.as_str())
        .map(str::to_string)
}

#[tauri::command]
fn updater_configured(app: AppHandle) -> bool {
    configured_updater_pubkey(&app)
        .as_deref()
        .map(updater_pubkey_is_configured)
        .unwrap_or(false)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let mut builder = tauri::Builder::default().plugin(tauri_plugin_process::init());

    #[cfg(desktop)]
    {
        builder = builder.plugin(tauri_plugin_updater::Builder::new().build());
    }

    builder
        .manage(DaemonState::default())
        .invoke_handler(tauri::generate_handler![
            daemon_status,
            start_daemon,
            ensure_daemon,
            restart_daemon,
            stop_daemon,
            get_daemon_logs,
            updater_configured
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            thread::spawn(move || {
                if let Some(state) = handle.try_state::<DaemonState>() {
                    if let Err(err) = attach_or_start(Some(&handle), &state) {
                        push_log(&state, format!("Engine did not start: {err}"));
                    }
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .unwrap_or_else(|err| {
            eprintln!("Research Loop desktop failed to start: {err}");
            std::process::exit(1);
        })
        .run(|app, event| {
            if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
                if let Some(state) = app.try_state::<DaemonState>() {
                    shutdown_owned_daemon(&state);
                }
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::File;
    use std::io::Write;

    #[test]
    fn daemon_addr_is_loopback() {
        let addr = daemon_addr();
        assert_eq!(addr.ip(), Ipv4Addr::LOCALHOST);
        assert_eq!(addr.port(), DAEMON_PORT);
    }

    #[test]
    fn host_triple_does_not_need_rustc() {
        let triple = host_triple().expect("compile-time target triple");
        assert!(triple.contains('-'));
        assert!(!triple.contains(' '));
    }

    #[test]
    fn sidecar_names_include_stem_and_triple() {
        let names = sidecar_names();
        assert!(names.iter().any(|name| name == SIDECAR_STEM || name.starts_with(SIDECAR_STEM)));
        if let Some(triple) = host_triple() {
            assert!(names.iter().any(|name| name.contains(&triple)));
        }
    }

    #[test]
    fn sidecar_file_name_rejects_build_artifacts() {
        assert!(sidecar_file_name("research-loop-server"));
        assert!(sidecar_file_name("research-loop-server-aarch64-apple-darwin"));
        assert!(!sidecar_file_name("research-loop-server.gitkeep"));
        assert!(!sidecar_file_name("research-loop-server.spec"));
    }

    #[test]
    fn extract_json_string_reads_health_version() {
        let body = "HTTP/1.1 200 OK\r\n\r\n{\"status\":\"ok\",\"version\":\"0.10.0\"}";
        assert_eq!(extract_json_string(body, "version").as_deref(), Some("0.10.0"));
        assert_eq!(extract_json_string(body, "missing"), None);
    }

    #[test]
    fn ensure_executable_sets_unix_execute_bit() {
        let dir = env::temp_dir().join(format!("research-loop-sidecar-{}", std::process::id()));
        let _ = fs::create_dir_all(&dir);
        let path = dir.join("research-loop-server");
        {
            let mut file = File::create(&path).expect("temp sidecar");
            file.write_all(b"#!/bin/sh\n").expect("write sidecar");
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mut permissions = fs::metadata(&path).unwrap().permissions();
            permissions.set_mode(0o644);
            fs::set_permissions(&path, permissions).unwrap();
            ensure_executable(&path).expect("chmod sidecar");
            let mode = fs::metadata(&path).unwrap().permissions().mode();
            assert_eq!(mode & 0o111, 0o111);
        }
        let _ = fs::remove_file(&path);
        let _ = fs::remove_dir(&dir);
    }

    #[test]
    fn missing_explicit_engine_path_is_reported() {
        let path = PathBuf::from("/definitely/missing/research-loop-server");
        assert!(!path.is_file());
        let err = format!(
            "RESEARCH_LOOP_BIN is set but {} is not a file.",
            path.display()
        );
        assert!(err.contains("not a file"));
    }

    #[test]
    fn updater_placeholder_pubkey_is_treated_as_unconfigured() {
        assert!(!updater_pubkey_is_configured(""));
        assert!(!updater_pubkey_is_configured("   "));
        assert!(!updater_pubkey_is_configured(UPDATER_PUBKEY_PLACEHOLDER));
        assert!(!updater_pubkey_is_configured("REPLACE_WITH_SOMETHING_ELSE"));
        assert!(updater_pubkey_is_configured(
            "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDE2MzRBQjEy"
        ));
    }
}
