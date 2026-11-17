#[cfg(debug_assertions)]
use std::path::PathBuf;
use std::{fs::File, io::Write, net::TcpListener, sync::Mutex};

use serde::Serialize;
use tauri::{async_runtime::Receiver, AppHandle, Emitter, Manager, State};
use tauri_plugin_shell::{
    process::{Command, CommandChild, CommandEvent},
    ShellExt,
};
use uuid::Uuid;

#[derive(Default)]
struct BackendState {
    connection: Mutex<Option<BackendConnection>>,
    child: Mutex<Option<CommandChild>>,
    failure: Mutex<Option<String>>,
}

#[derive(Clone, Serialize)]
struct BackendConnection {
    port: u16,
    token: String,
}

#[tauri::command]
fn backend_connection(state: State<'_, BackendState>) -> Result<BackendConnection, String> {
    if let Some(failure) = state
        .failure
        .lock()
        .ok()
        .and_then(|failure| failure.clone())
    {
        return Err(failure);
    }
    state
        .connection
        .lock()
        .ok()
        .and_then(|connection| connection.clone())
        .ok_or_else(|| "Il motore video non è disponibile.".into())
}

/// Starts a new engine after the previous one stopped, so a crash costs the
/// current job instead of the whole session.
#[tauri::command]
fn restart_backend(app: AppHandle, state: State<'_, BackendState>) -> Result<(), String> {
    if state.failure.lock().map_err(|e| e.to_string())?.is_none() {
        return Ok(());
    }
    if let Some(child) = state.child.lock().map_err(|e| e.to_string())?.take() {
        let _ = child.kill();
    }
    start_backend(&app);
    match state.failure.lock().map_err(|e| e.to_string())?.clone() {
        Some(failure) => Err(failure),
        None => Ok(()),
    }
}

#[tauri::command]
fn allow_media_file(app: AppHandle, path: String) -> Result<(), String> {
    let path = std::path::PathBuf::from(path);
    let extension = path
        .extension()
        .and_then(|extension| extension.to_str())
        .unwrap_or_default()
        .to_ascii_lowercase();
    if !["mp4", "mov", "mkv"].contains(&extension.as_str()) || !path.is_file() {
        return Err("Seleziona un file video MP4, MOV o MKV valido.".into());
    }
    app.asset_protocol_scope()
        .allow_file(&path)
        .map_err(|error| error.to_string())
}

#[cfg(debug_assertions)]
fn backend_command(app: &AppHandle) -> tauri::Result<Command> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    #[cfg(target_os = "windows")]
    let python = PathBuf::from("python");
    #[cfg(not(target_os = "windows"))]
    let python = manifest_dir.join("../../.venv/bin/python");
    Ok(app
        .shell()
        .command(python)
        .arg(manifest_dir.join("../../backend/server.py")))
}

#[cfg(not(debug_assertions))]
fn backend_command(app: &AppHandle) -> tauri::Result<Command> {
    let executable = if cfg!(windows) {
        "server-backend.exe"
    } else {
        "server-backend"
    };
    let path = app
        .path()
        .resource_dir()?
        .join("server-backend")
        .join(executable);
    Ok(app.shell().command(path))
}

fn open_backend_log(app: &AppHandle) -> Option<File> {
    let directory = app.path().app_log_dir().ok()?;
    std::fs::create_dir_all(&directory).ok()?;
    let path = directory.join("backend.log");
    // Users reopen the app before reporting a problem: keep the run that had it.
    let _ = std::fs::rename(&path, directory.join("backend.previous.log"));
    let mut log = File::create(path).ok()?;
    let _ = writeln!(
        log,
        "Klipp {} on {} {}",
        app.package_info().version,
        std::env::consts::OS,
        std::env::consts::ARCH
    );
    Some(log)
}

fn log_backend(log: &mut Option<File>, line: &str) {
    eprintln!("Klipp backend: {line}");
    if let Some(log) = log.as_mut() {
        let _ = writeln!(log, "{line}");
    }
}

fn record_backend_failure(app: &AppHandle, message: &str) {
    if let Some(state) = app.try_state::<BackendState>() {
        if let Ok(mut failure) = state.failure.lock() {
            failure.get_or_insert_with(|| message.to_owned());
        }
    }
    let _ = app.emit("backend-terminated", message);
}

fn spawn_backend(
    app: &AppHandle,
    token: &str,
) -> Result<(u16, Receiver<CommandEvent>, CommandChild), String> {
    // Reserve an ephemeral loopback port instead of assuming port 8000 is
    // free. The server binds only to localhost and also requires a one-run
    // secret supplied by this native process.
    let port = TcpListener::bind(("127.0.0.1", 0))
        .and_then(|listener| listener.local_addr())
        .map_err(|error| format!("no free local port: {error}"))?
        .port();
    let model_dir = app
        .path()
        .app_local_data_dir()
        .map_err(|error| format!("no app data folder: {error}"))?
        .join("models");
    let (events, child) = backend_command(app)
        .map_err(|error| error.to_string())?
        .env("KLIPP_PORT", port.to_string())
        .env("KLIPP_API_TOKEN", token)
        .env("KLIPP_MODEL_DIR", model_dir)
        // Lets the backend exit on its own if this process dies.
        .env("KLIPP_EXIT_ON_STDIN_EOF", "1")
        .spawn()
        .map_err(|error| error.to_string())?;
    Ok((port, events, child))
}

fn start_backend(app: &AppHandle) {
    let state = app.state::<BackendState>();
    let mut log = open_backend_log(app);
    let token = Uuid::new_v4().to_string();
    // A missing or broken engine must not close the app without a word: the
    // window opens and says what happened.
    let (port, mut events, child) = match spawn_backend(app, &token) {
        Ok(spawned) => spawned,
        Err(error) => {
            log_backend(&mut log, &format!("failed to start: {error}"));
            if let Ok(mut failure) = state.failure.lock() {
                *failure = Some(
                    "Il motore video non si è avviato. Riavvia Klipp; se il problema resta, reinstallalo."
                        .into(),
                );
            }
            return;
        }
    };
    if let (Ok(mut connection), Ok(mut running), Ok(mut failure)) = (
        state.connection.lock(),
        state.child.lock(),
        state.failure.lock(),
    ) {
        *connection = Some(BackendConnection { port, token });
        *running = Some(child);
        *failure = None;
    }

    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        while let Some(event) = events.recv().await {
            let line = match event {
                CommandEvent::Stdout(bytes) | CommandEvent::Stderr(bytes) => {
                    String::from_utf8_lossy(&bytes).trim_end().to_owned()
                }
                CommandEvent::Error(error) => format!("error: {error}"),
                CommandEvent::Terminated(payload) => {
                    record_backend_failure(&handle, "Il motore video si è arrestato.");
                    format!("stopped with code {:?}", payload.code)
                }
                _ => continue,
            };
            log_backend(&mut log, &line);
        }
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            app.manage(BackendState::default());
            start_backend(app.handle());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            backend_connection,
            allow_media_file,
            restart_backend
        ])
        .build(tauri::generate_context!())
        .expect("failed to build Klipp")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(state) = app.try_state::<BackendState>() {
                    if let Ok(mut child) = state.child.lock() {
                        if let Some(child) = child.take() {
                            let _ = child.kill();
                        }
                    }
                }
            }
        });
}
