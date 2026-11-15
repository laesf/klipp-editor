#[cfg(debug_assertions)]
use std::path::PathBuf;
use std::{fs::File, io::Write, net::TcpListener, sync::Mutex};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_shell::{
    process::{Command, CommandChild, CommandEvent},
    ShellExt,
};
use uuid::Uuid;

struct BackendState {
    port: u16,
    token: String,
    child: Mutex<Option<CommandChild>>,
    failure: Mutex<Option<String>>,
}

#[derive(Serialize)]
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
    Ok(BackendConnection {
        port: state.port,
        token: state.token.clone(),
    })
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
    File::create(directory.join("backend.log")).ok()
}

fn record_backend_failure(app: &AppHandle, message: &str) {
    if let Some(state) = app.try_state::<BackendState>() {
        if let Ok(mut failure) = state.failure.lock() {
            failure.get_or_insert_with(|| message.to_owned());
        }
    }
    let _ = app.emit("backend-terminated", message);
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            // Reserve an ephemeral loopback port instead of assuming port 8000
            // is free. The server binds only to localhost and also requires a
            // one-run secret supplied by this native process.
            let listener = TcpListener::bind(("127.0.0.1", 0))?;
            let port = listener.local_addr()?.port();
            drop(listener);
            let token = Uuid::new_v4().to_string();
            let model_dir = app.path().app_local_data_dir()?.join("models");

            let (mut events, child) = backend_command(app.handle())?
                .env("KLIPP_PORT", port.to_string())
                .env("KLIPP_API_TOKEN", token.clone())
                .env("KLIPP_MODEL_DIR", model_dir)
                // Lets the backend exit on its own if this process dies.
                .env("KLIPP_EXIT_ON_STDIN_EOF", "1")
                .spawn()?;

            app.manage(BackendState {
                port,
                token,
                child: Mutex::new(Some(child)),
                failure: Mutex::new(None),
            });

            let handle = app.handle().clone();
            let mut log = open_backend_log(&handle);
            tauri::async_runtime::spawn(async move {
                while let Some(event) = events.recv().await {
                    let line = match event {
                        CommandEvent::Stdout(bytes) | CommandEvent::Stderr(bytes) => {
                            String::from_utf8_lossy(&bytes).trim_end().to_owned()
                        }
                        CommandEvent::Error(error) => format!("error: {error}"),
                        CommandEvent::Terminated(payload) => {
                            record_backend_failure(
                                &handle,
                                "Il motore video si è arrestato. Riavvia Klipp per continuare.",
                            );
                            format!("stopped with code {:?}", payload.code)
                        }
                        _ => continue,
                    };
                    eprintln!("Klipp backend: {line}");
                    if let Some(log) = log.as_mut() {
                        let _ = writeln!(log, "{line}");
                    }
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            backend_connection,
            allow_media_file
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
