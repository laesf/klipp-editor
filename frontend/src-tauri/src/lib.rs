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

mod legacy_data;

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
    start_backend(&app, &[]);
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
        return Err("invalid_video".into());
    }
    app.asset_protocol_scope()
        .allow_file(&path)
        .map_err(|error| error.to_string())
}

/// Shows an exported file in Finder or Explorer, selected.
#[tauri::command]
fn reveal_file(path: String) -> Result<(), String> {
    reveal(&std::path::PathBuf::from(path))
}

/// Shows the engine log, which support asks for, in Finder or Explorer.
#[tauri::command]
fn reveal_log(app: AppHandle) -> Result<(), String> {
    let directory = app
        .path()
        .app_log_dir()
        .map_err(|error| error.to_string())?;
    reveal(&directory.join("backend.log"))
}

fn reveal(path: &std::path::Path) -> Result<(), String> {
    if !path.is_file() {
        return Err("file_missing".into());
    }
    #[cfg(target_os = "macos")]
    let mut command = std::process::Command::new("open");
    #[cfg(target_os = "macos")]
    command.arg("-R").arg(path);
    #[cfg(target_os = "windows")]
    let mut command = std::process::Command::new("explorer");
    // Explorer wants the flag and the path as a single argument.
    #[cfg(target_os = "windows")]
    command.arg(format!("/select,{}", path.display()));
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    let mut command = std::process::Command::new("xdg-open");
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    command.arg(path.parent().unwrap_or(path));
    spawn_reaped(command)
        .map(drop)
        .map_err(|error| error.to_string())
}

/// Starts a short-lived helper and returns its process id. A child that is
/// never waited for stays a zombie until Klipp quits, and waiting here would
/// block the main thread, so a thread of its own collects it.
fn spawn_reaped(mut command: std::process::Command) -> std::io::Result<u32> {
    let mut child = command.spawn()?;
    let pid = child.id();
    std::thread::spawn(move || child.wait());
    Ok(pid)
}

/// Rebuilds the macOS menu bar in the interface language; other systems have no menu bar.
#[tauri::command]
fn set_menu_language(app: AppHandle, language: String) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    app.set_menu(app_menu(&app, &language).map_err(|error| error.to_string())?)
        .map_err(|error| error.to_string())?;
    #[cfg(not(target_os = "macos"))]
    let _ = (app, language);
    Ok(())
}

/// Tauri's default macOS menu, worded as macOS words it in Italian or English.
#[cfg(target_os = "macos")]
fn app_menu(app: &AppHandle, language: &str) -> tauri::Result<tauri::menu::Menu<tauri::Wry>> {
    use tauri::menu::{
        AboutMetadata, Menu, PredefinedMenuItem as Item, Submenu, HELP_SUBMENU_ID,
        WINDOW_SUBMENU_ID,
    };
    let info = app.package_info();
    let name = &info.name;
    let italian = language == "it";
    let text = |it: &str, en: &str| {
        if italian {
            it.to_owned()
        } else {
            en.to_owned()
        }
    };
    let about = AboutMetadata {
        name: Some(name.clone()),
        version: Some(info.version.to_string()),
        copyright: app.config().bundle.copyright.clone(),
        authors: app.config().bundle.publisher.clone().map(|p| vec![p]),
        ..Default::default()
    };
    let close = text("Chiudi", "Close Window");
    Menu::with_items(
        app,
        &[
            &Submenu::with_items(
                app,
                name,
                true,
                &[
                    &Item::about(
                        app,
                        Some(&text(
                            &format!("Informazioni su {name}"),
                            &format!("About {name}"),
                        )),
                        Some(about),
                    )?,
                    &Item::separator(app)?,
                    &Item::services(app, Some(&text("Servizi", "Services")))?,
                    &Item::separator(app)?,
                    &Item::hide(
                        app,
                        Some(&text(&format!("Nascondi {name}"), &format!("Hide {name}"))),
                    )?,
                    &Item::hide_others(app, Some(&text("Nascondi altre", "Hide Others")))?,
                    &Item::separator(app)?,
                    &Item::quit(
                        app,
                        Some(&text(&format!("Esci da {name}"), &format!("Quit {name}"))),
                    )?,
                ],
            )?,
            &Submenu::with_items(
                app,
                "File",
                true,
                &[&Item::close_window(app, Some(&close))?],
            )?,
            &Submenu::with_items(
                app,
                text("Modifica", "Edit"),
                true,
                &[
                    &Item::undo(app, Some(&text("Annulla", "Undo")))?,
                    &Item::redo(app, Some(&text("Ripeti", "Redo")))?,
                    &Item::separator(app)?,
                    &Item::cut(app, Some(&text("Taglia", "Cut")))?,
                    &Item::copy(app, Some(&text("Copia", "Copy")))?,
                    &Item::paste(app, Some(&text("Incolla", "Paste")))?,
                    &Item::select_all(app, Some(&text("Seleziona tutto", "Select All")))?,
                ],
            )?,
            &Submenu::with_items(
                app,
                text("Vista", "View"),
                true,
                &[&Item::fullscreen(
                    app,
                    Some(&text(
                        "Attiva/disattiva modalità a tutto schermo",
                        "Toggle Full Screen",
                    )),
                )?],
            )?,
            // macOS lists the open windows in the submenu with this id.
            &Submenu::with_id_and_items(
                app,
                WINDOW_SUBMENU_ID,
                text("Finestra", "Window"),
                true,
                &[
                    &Item::minimize(app, Some(&text("Contrai", "Minimize")))?,
                    &Item::maximize(app, Some(&text("Ridimensiona", "Zoom")))?,
                    &Item::separator(app)?,
                    &Item::close_window(app, Some(&close))?,
                ],
            )?,
            &Submenu::with_id_and_items(app, HELP_SUBMENU_ID, text("Aiuto", "Help"), true, &[])?,
        ],
    )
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

/// Takes over the models and logs of builds with the old identifier, before
/// the engine or the log touch the new folders. Returns what to log.
fn adopt_legacy_data(app: &AppHandle) -> Vec<String> {
    let identifier = &app.config().identifier;
    let folders = [
        app.path()
            .app_local_data_dir()
            .map(|data| data.join("models")),
        app.path().app_log_dir(),
    ];
    folders
        .into_iter()
        .flatten()
        .filter_map(|new| {
            let old = legacy_data::legacy_folder(&new, identifier)?;
            match legacy_data::adopt(&old, &new) {
                Ok(true) => Some(format!(
                    "took over {} from {}",
                    new.display(),
                    old.display()
                )),
                Ok(false) => None,
                Err(error) => Some(format!("could not take over {}: {error}", old.display())),
            }
        })
        .collect()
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

fn start_backend(app: &AppHandle, notes: &[String]) {
    let state = app.state::<BackendState>();
    let mut log = open_backend_log(app);
    for note in notes {
        log_backend(&mut log, note);
    }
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
                *failure = Some("engine_not_started".into());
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
                        record_backend_failure(&handle, "engine_stopped");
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
            let notes = adopt_legacy_data(app.handle());
            start_backend(app.handle(), &notes);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            backend_connection,
            allow_media_file,
            restart_backend,
            reveal_file,
            reveal_log,
            set_menu_language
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

#[cfg(all(test, unix))]
mod tests {
    use super::spawn_reaped;
    use std::process::Command;
    use std::thread::sleep;
    use std::time::{Duration, Instant};

    fn listed(pid: u32) -> bool {
        let output = Command::new("ps")
            .args(["-o", "stat=", "-p", &pid.to_string()])
            .output()
            .expect("ps runs");
        !String::from_utf8_lossy(&output.stdout).trim().is_empty()
    }

    #[test]
    fn a_finished_helper_leaves_no_zombie_behind() {
        let pid = spawn_reaped(Command::new("true")).expect("true starts");
        let deadline = Instant::now() + Duration::from_secs(5);
        while listed(pid) {
            assert!(
                Instant::now() < deadline,
                "process {pid} is still listed, as a zombie"
            );
            sleep(Duration::from_millis(50));
        }
    }
}
