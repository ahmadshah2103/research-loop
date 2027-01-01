use serde::Serialize;
use std::env;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};
use tauri::{Manager, RunEvent};

const DAEMON_HOST: &str = "127.0.0.1";
const DAEMON_PORT: u16 = 8765;
const HEALTH_PATH: &str = "/api/v1/health";

#[derive(Default)]
struct DaemonState {
    child: Mutex<Option<Child>>,
}

#[derive(Serialize, Clone)]
struct DaemonStatus {
    running: bool,
    spawned_by_app: bool,
    binary: Option<String>,
    message: String,
}

fn daemon_addr() -> SocketAddr {
    format!("{DAEMON_HOST}:{DAEMON_PORT}")
        .parse()
        .expect("valid daemon socket address")
}

fn health_ok() -> bool {
    let addr = daemon_addr();
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(250)) {
        Ok(stream) => stream,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(400)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(400)));
    let request = format!(
        "GET {HEALTH_PATH} HTTP/1.1\r\nHost: {DAEMON_HOST}:{DAEMON_PORT}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut body = String::new();
    if stream.read_to_string(&mut body).is_err() {
        return false;
    }
    body.contains("200") || body.contains("\"status\"")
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

fn resolve_launch() -> Result<(PathBuf, Vec<String>, String), String> {
    if let Ok(explicit) = env::var("RESEARCH_LOOP_BIN") {
        let path = PathBuf::from(explicit);
        if path.is_file() {
            return Ok((
                path.clone(),
                vec![
                    "serve".into(),
                    "--host".into(),
                    DAEMON_HOST.into(),
                    "--port".into(),
                    DAEMON_PORT.to_string(),
                ],
                path.display().to_string(),
            ));
        }
        return Err(format!(
            "RESEARCH_LOOP_BIN is set but {} is not a file.",
            path.display()
        ));
    }

    if let Some(path) = which("research-loop") {
        return Ok((
            path.clone(),
            vec![
                "serve".into(),
                "--host".into(),
                DAEMON_HOST.into(),
                "--port".into(),
                DAEMON_PORT.to_string(),
            ],
            path.display().to_string(),
        ));
    }

    for python in ["python3", "python"] {
        if let Some(path) = which(python) {
            let module_ok = Command::new(&path)
                .args(["-c", "import research_loop"])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()
                .map(|status| status.success())
                .unwrap_or(false);
            if module_ok {
                return Ok((
                    path.clone(),
                    vec![
                        "-m".into(),
                        "research_loop".into(),
                        "serve".into(),
                        "--host".into(),
                        DAEMON_HOST.into(),
                        "--port".into(),
                        DAEMON_PORT.to_string(),
                    ],
                    format!("{} -m research_loop", path.display()),
                ));
            }
        }
    }

    Err("Could not find `research-loop` on PATH. Install the Python package, then retry.".into())
}

fn spawn_daemon() -> Result<(Child, String), String> {
    let (program, args, label) = resolve_launch()?;
    let mut command = Command::new(&program);
    command
        .args(&args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }

    let child = command
        .spawn()
        .map_err(|err| format!("Failed to start {label}: {err}"))?;
    Ok((child, label))
}

fn wait_for_health(timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if health_ok() {
            return true;
        }
        thread::sleep(Duration::from_millis(150));
    }
    health_ok()
}

fn kill_child(child: &mut Child) {
    #[cfg(unix)]
    {
        let pid = child.id() as i32;
        libc_kill_group(pid);
    }
    let _ = child.kill();
    let _ = child.wait();
}

#[cfg(unix)]
fn libc_kill_group(pid: i32) {
    // Negative PID targets the process group created at spawn.
    let _ = Command::new("kill")
        .args(["-TERM", &format!("-{pid}")])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
}

fn current_status(state: &DaemonState) -> DaemonStatus {
    let spawned = state
        .child
        .lock()
        .map(|guard| guard.is_some())
        .unwrap_or(false);
    let running = health_ok();
    DaemonStatus {
        running,
        spawned_by_app: spawned,
        binary: None,
        message: if running {
            "Local daemon is reachable on 127.0.0.1:8765.".into()
        } else {
            "Local daemon is not reachable.".into()
        },
    }
}

#[tauri::command]
fn daemon_status(state: tauri::State<DaemonState>) -> DaemonStatus {
    current_status(&state)
}

#[tauri::command]
fn ensure_daemon(state: tauri::State<DaemonState>) -> Result<DaemonStatus, String> {
    if health_ok() {
        return Ok(current_status(&state));
    }

    {
        let mut guard = state
            .child
            .lock()
            .map_err(|_| "Daemon lock was poisoned.".to_string())?;
        if let Some(child) = guard.as_mut() {
            if child.try_wait().ok().flatten().is_none() {
                drop(guard);
                if wait_for_health(Duration::from_secs(4)) {
                    return Ok(current_status(&state));
                }
            } else {
                *guard = None;
            }
        }
    }

    let (child, label) = spawn_daemon()?;
    {
        let mut guard = state
            .child
            .lock()
            .map_err(|_| "Daemon lock was poisoned.".to_string())?;
        *guard = Some(child);
    }

    if wait_for_health(Duration::from_secs(8)) {
        let mut status = current_status(&state);
        status.message = format!("Started local daemon via {label}.");
        status.binary = Some(label);
        Ok(status)
    } else {
        Err(format!(
            "Started {label}, but /api/v1/health did not become ready on {DAEMON_HOST}:{DAEMON_PORT}."
        ))
    }
}

fn shutdown_spawned_daemon(state: &DaemonState) {
    if let Ok(mut guard) = state.child.lock() {
        if let Some(child) = guard.as_mut() {
            kill_child(child);
        }
        *guard = None;
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(DaemonState::default())
        .invoke_handler(tauri::generate_handler![daemon_status, ensure_daemon])
        .build(tauri::generate_context!())
        .expect("error while building Research Loop desktop")
        .run(|app, event| {
            if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
                if let Some(state) = app.try_state::<DaemonState>() {
                    shutdown_spawned_daemon(&state);
                }
            }
        });
}
