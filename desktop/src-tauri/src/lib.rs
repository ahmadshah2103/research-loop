use serde::Serialize;
use std::collections::VecDeque;
use std::env;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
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
    format!("{DAEMON_HOST}:{DAEMON_PORT}")
        .parse()
        .expect("valid daemon socket address")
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
    if let Ok(output) = Command::new("rustc").args(["--print", "host-tuple"]).output() {
        if output.status.success() {
            let triple = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if !triple.is_empty() {
                return Some(triple);
            }
        }
    }
    if let Ok(output) = Command::new("rustc").args(["-Vv"]).output() {
        if output.status.success() {
            for line in String::from_utf8_lossy(&output.stdout).lines() {
                if let Some(triple) = line.strip_prefix("host:") {
                    let triple = triple.trim();
                    if !triple.is_empty() {
                        return Some(triple.to_string());
                    }
                }
            }
        }
    }
    None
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
            if let Some(grand) = parent.parent() {
                push_unique(&mut dirs, grand.to_path_buf());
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
                if file_name.starts_with(SIDECAR_STEM)
                    && path.is_file()
                    && !file_name.ends_with(".gitkeep")
                    && !file_name.ends_with(".spec")
                {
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

    Err("Could not find a bundled engine, `research-loop` on PATH, or a Python install with the research_loop module.".into())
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
    let mut command = Command::new(&program);
    command
        .args(&args)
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

    let mut child = command
        .spawn()
        .map_err(|err| format!("Failed to start {label}: {err}"))?;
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
    Ok(label)
}

fn wait_for_health(timeout: Duration) -> Option<HealthInfo> {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if let Some(info) = probe_health() {
            return Some(info);
        }
        thread::sleep(Duration::from_millis(150));
    }
    probe_health()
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
        } else {
            "Local engine is not reachable.".into()
        },
    }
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
        inner.version = info.version.or(inner.version.clone());
        drop(inner);
        return Ok(snapshot_status(state));
    }

    {
        let mut inner = state
            .inner
            .lock()
            .map_err(|_| "Daemon lock was poisoned.".to_string())?;
        inner.starting = true;
        if let Some(child) = inner.child.as_mut() {
            if child.try_wait().ok().flatten().is_none() {
                drop(inner);
                if wait_for_health(Duration::from_secs(8)).is_some() {
                    if let Ok(mut guard) = state.inner.lock() {
                        guard.starting = false;
                    }
                    return Ok(snapshot_status(state));
                }
            } else {
                inner.child = None;
                inner.owned = false;
            }
        }
    }

    let label = spawn_daemon(app, state)?;
    if wait_for_health(Duration::from_secs(25)).is_some() {
        if let Ok(mut inner) = state.inner.lock() {
            inner.starting = false;
        }
        let mut status = snapshot_status(state);
        status.message = format!("Started local engine via {label}.");
        Ok(status)
    } else {
        if let Ok(mut inner) = state.inner.lock() {
            inner.starting = false;
        }
        Err(format!(
            "Started {label}, but /health did not become ready on {DAEMON_HOST}:{DAEMON_PORT}."
        ))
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

#[tauri::command]
fn daemon_status(state: tauri::State<DaemonState>) -> DaemonStatus {
    snapshot_status(&state)
}

#[tauri::command]
fn start_daemon(app: AppHandle, state: tauri::State<DaemonState>) -> Result<DaemonStatus, String> {
    attach_or_start(Some(&app), &state)
}

#[tauri::command]
fn ensure_daemon(app: AppHandle, state: tauri::State<DaemonState>) -> Result<DaemonStatus, String> {
    attach_or_start(Some(&app), &state)
}

#[tauri::command]
fn restart_daemon(app: AppHandle, state: tauri::State<DaemonState>) -> Result<DaemonStatus, String> {
    let owned = state
        .inner
        .lock()
        .map(|inner| inner.owned)
        .unwrap_or(false);
    if owned {
        stop_owned(&state);
        thread::sleep(Duration::from_millis(250));
    } else if health_ok() {
        return Ok(snapshot_status(&state));
    }
    attach_or_start(Some(&app), &state)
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(DaemonState::default())
        .invoke_handler(tauri::generate_handler![
            daemon_status,
            start_daemon,
            ensure_daemon,
            restart_daemon,
            stop_daemon,
            get_daemon_logs
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            thread::spawn(move || {
                if let Some(state) = handle.try_state::<DaemonState>() {
                    let _ = attach_or_start(Some(&handle), &state);
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Research Loop desktop")
        .run(|app, event| {
            if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
                if let Some(state) = app.try_state::<DaemonState>() {
                    shutdown_owned_daemon(&state);
                }
            }
        });
}
