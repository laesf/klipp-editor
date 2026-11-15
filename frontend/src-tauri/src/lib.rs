use std::{net::TcpListener, sync::Mutex};
#[cfg(debug_assertions)]
use std::path::PathBuf;

use serde::Serialize;
use tauri::{Manager, State};
use tauri_plugin_shell::{process::{CommandChild, CommandEvent}, ShellExt};
use uuid::Uuid;

struct BackendState {
    port: u16,
    token: String,
    child: Mutex<Option<CommandChild>>,
}

#[derive(Serialize)]
struct BackendConnection {
    port: u16,
    token: String,
}

#[tauri::command]
fn backend_connection(state: State<'_, BackendState>) -> BackendConnection {
    BackendConnection {
        port: state.port,
        token: state.token.clone(),
    }
}

#[tauri::command]
fn allow_media_file(app: tauri::AppHandle, path: String) -> Result<(), String> {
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

            #[cfg(debug_assertions)]
            let command = {
                let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
                let server_path = manifest_dir.join("../../backend/server.py");
                #[cfg(target_os = "windows")]
                let python = "python";
                #[cfg(not(target_os = "windows"))]
                let python = manifest_dir.join("../../.venv/bin/python");
                app.shell()
                    .command(python)
                    .arg(server_path)
                    .env("KLIPP_PORT", port.to_string())
                    .env("KLIPP_API_TOKEN", token.clone())
            };

            #[cfg(not(debug_assertions))]
            let command = app
                .shell()
                .sidecar("server-backend")?
                .env("KLIPP_PORT", port.to_string())
                .env("KLIPP_API_TOKEN", token.clone());

            let (mut events, child) = command.spawn()?;
            tauri::async_runtime::spawn(async move {
                while let Some(event) = events.recv().await {
                    match event {
                        CommandEvent::Stdout(bytes) => {
                            println!("Klipp backend: {}", String::from_utf8_lossy(&bytes).trim());
                        }
                        CommandEvent::Stderr(bytes) => {
                            eprintln!("Klipp backend: {}", String::from_utf8_lossy(&bytes).trim());
                        }
                        CommandEvent::Error(error) => {
                            eprintln!("Klipp backend error: {error}");
                        }
                        CommandEvent::Terminated(payload) => {
                            eprintln!("Klipp backend stopped: {:?}", payload.code);
                        }
                        _ => {}
                    }
                }
            });

            app.manage(BackendState {
                port,
                token,
                child: Mutex::new(Some(child)),
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![backend_connection, allow_media_file])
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
