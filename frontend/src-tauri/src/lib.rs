#[cfg(debug_assertions)]
use std::path::PathBuf;
use std::{
    fs::File,
    io::Write,
    sync::{
        atomic::{AtomicU64, Ordering},
        Mutex,
    },
};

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
    // Counts engine starts, so the events of an engine that was replaced
    // cannot touch the one that took its place.
    generation: AtomicU64,
}

#[derive(Clone, Serialize)]
struct BackendConnection {
    port: u16,
    token: String,
}

/// The engine's port and token, or nothing while it is still starting.
#[tauri::command]
fn backend_connection(state: State<'_, BackendState>) -> Result<Option<BackendConnection>, String> {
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
        .map(|connection| connection.clone())
        .map_err(|error| error.to_string())
}

/// Replaces the engine, whether it stopped or never answered, so a crash or
/// a hang costs the current job instead of the whole session.
#[tauri::command]
fn restart_backend(app: AppHandle, state: State<'_, BackendState>) -> Result<(), String> {
    // Retire the old engine first, so its exit is not reported as a failure.
    state.generation.fetch_add(1, Ordering::SeqCst);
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

/// Shows an exported file in Finder or Explorer, selected.
#[tauri::command]
fn reveal_file(path: String) -> Result<(), String> {
    let path = std::path::PathBuf::from(path);
    if !path.is_file() {
        return Err("Il file non esiste più.".into());
    }
    #[cfg(target_os = "macos")]
    let mut command = std::process::Command::new("open");
    #[cfg(target_os = "macos")]
    command.arg("-R").arg(&path);
    #[cfg(target_os = "windows")]
    let mut command = std::process::Command::new("explorer");
    // Explorer wants the flag and the path as a single argument.
    #[cfg(target_os = "windows")]
    command.arg(format!("/select,{}", path.display()));
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    let mut command = std::process::Command::new("xdg-open");
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    command.arg(path.parent().unwrap_or(&path));
    command.spawn().map(drop).map_err(|error| error.to_string())
}

#[cfg(debug_assertions)]
fn backend_command(app: &AppHandle) -> tauri::Result<Command> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    #[cfg(target_os = "windows")]
    let python = manifest_dir.join("../../.venv/Scripts/python.exe");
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
) -> Result<(Receiver<CommandEvent>, CommandChild), String> {
    // The server binds a free loopback port itself and prints it; it also
    // requires a one-run secret supplied by this native process.
    let model_dir = app
        .path()
        .app_local_data_dir()
        .map_err(|error| format!("no app data folder: {error}"))?
        .join("models");
    let (events, child) = backend_command(app)
        .map_err(|error| error.to_string())?
        .env("KLIPP_API_TOKEN", token)
        .env("KLIPP_MODEL_DIR", model_dir)
        // A KLIPP_PORT inherited from the app's environment would pin the port.
        .env("KLIPP_PORT", "0")
        // Lets the backend exit on its own if this process dies.
        .env("KLIPP_EXIT_ON_STDIN_EOF", "1")
        .spawn()
        .map_err(|error| error.to_string())?;
    Ok((events, child))
}

fn start_backend(app: &AppHandle) {
    let state = app.state::<BackendState>();
    let mut log = open_backend_log(app);
    let token = Uuid::new_v4().to_string();
    let generation = state.generation.fetch_add(1, Ordering::SeqCst) + 1;
    if let (Ok(mut connection), Ok(mut failure)) = (state.connection.lock(), state.failure.lock()) {
        *connection = None;
        *failure = None;
    }
    // A missing or broken engine must not close the app without a word: the
    // window opens and says what happened.
    let (mut events, child) = match spawn_backend(app, &token) {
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
    if let Ok(mut running) = state.child.lock() {
        *running = Some(child);
    }

    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let current = || {
            handle
                .try_state::<BackendState>()
                .is_some_and(|state| state.generation.load(Ordering::SeqCst) == generation)
        };
        while let Some(event) = events.recv().await {
            let line = match event {
                CommandEvent::Stdout(bytes) | CommandEvent::Stderr(bytes) => {
                    String::from_utf8_lossy(&bytes).trim_end().to_owned()
                }
                CommandEvent::Error(error) => format!("error: {error}"),
                CommandEvent::Terminated(payload) => {
                    if current() {
                        record_backend_failure(&handle, "Il motore video si è arrestato.");
                    }
                    format!("stopped with code {:?}", payload.code)
                }
                _ => continue,
            };
            if let Some(port) = line
                .strip_prefix("KLIPP_PORT=")
                .and_then(|port| port.parse().ok())
            {
                if current() {
                    if let Ok(mut connection) = handle.state::<BackendState>().connection.lock() {
                        *connection = Some(BackendConnection {
                            port,
                            token: token.clone(),
                        });
                    }
                }
            }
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
            restart_backend,
            reveal_file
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
