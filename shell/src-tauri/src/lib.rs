//! JARVIS shell: orb always-on-top + panel on demand.
//! All capability lives in the Python daemon (localhost panel API);
//! the shell only shows state, opens the panel, autostarts, updates,
//! and exposes the kill switch. Least-privilege capabilities: no
//! fs/shell/http permissions are granted to any window.
//!
//! Daemon lifecycle: if a daemon binary is found (env
//! JARVIS_DAEMON_EXE, or jarvis-daemon[.exe] beside the shell
//! executable / in the resource dir), the shell spawns it and
//! kills it on exit. The daemon's own port probe + instance
//! lock make a duplicate spawn exit harmlessly, so an already
//! running daemon (Task Scheduler / manual start) is never
//! disturbed. No binary found = face-only mode against an
//! externally started daemon, reported in the panel page.
//!
//! Autostart and update checks are opt-in via environment
//! (JARVIS_SHELL_AUTOSTART=1 / JARVIS_SHELL_UPDATE_CHECK=1)
//! until the Settings toggle is wired through the panel API;
//! plugin registration alone never enables either.

use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;

use tauri::{AppHandle, Manager};

struct DaemonChild(Mutex<Option<Child>>);

#[tauri::command]
fn open_panel(app: AppHandle) {
    if let Some(panel) = app.get_webview_window("panel") {
        let _ = panel.show();
        let _ = panel.set_focus();
    }
}

#[tauri::command]
fn hide_panel(app: AppHandle) {
    if let Some(panel) = app.get_webview_window("panel") {
        let _ = panel.hide();
    }
}

fn daemon_candidates(app: &AppHandle) -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(explicit) = std::env::var("JARVIS_DAEMON_EXE") {
        if !explicit.trim().is_empty() {
            out.push(PathBuf::from(explicit));
        }
    }
    let names = ["jarvis-daemon.exe", "jarvis-daemon"];
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            for name in names {
                out.push(dir.join(name));
                out.push(dir.join("jarvis-daemon").join(name));
            }
        }
    }
    if let Ok(resource) = app.path().resource_dir() {
        for name in names {
            out.push(resource.join(name));
            out.push(resource.join("jarvis-daemon").join(name));
        }
    }
    out
}

fn spawn_daemon(app: &AppHandle) -> Option<Child> {
    for candidate in daemon_candidates(app) {
        if candidate.is_file() {
            match Command::new(&candidate).spawn() {
                Ok(child) => return Some(child),
                Err(_) => continue,
            }
        }
    }
    None
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // Autostart at logon (per-user, no admin), enabled only
        // on explicit opt-in below.
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .plugin(tauri_plugin_process::init())
        .setup(|app| {
            #[cfg(desktop)]
            app.handle()
                .plugin(tauri_plugin_updater::Builder::new().build())?;

            let child = spawn_daemon(app.handle());
            app.manage(DaemonChild(Mutex::new(child)));

            if std::env::var("JARVIS_SHELL_AUTOSTART")
                .map(|v| v == "1")
                .unwrap_or(false)
            {
                use tauri_plugin_autostart::ManagerExt;
                let _ = app.autolaunch().enable();
            }

            #[cfg(desktop)]
            if std::env::var("JARVIS_SHELL_UPDATE_CHECK")
                .map(|v| v == "1")
                .unwrap_or(false)
            {
                // Placeholder pubkey in tauri.conf.json makes
                // the check fail honestly; it never installs
                // an unverified update.
                let handle = app.handle().clone();
                tauri::async_runtime::spawn(async move {
                    use tauri_plugin_updater::UpdaterExt;
                    if let Ok(updater) = handle.updater() {
                        if let Ok(Some(update)) = updater.check().await {
                            let _ = update
                                .download_and_install(|_, _| {}, || {})
                                .await;
                        }
                    }
                });
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![open_panel, hide_panel])
        .build(tauri::generate_context!())
        .expect("error while building JARVIS shell")
        .run(|app, event| {
            if let tauri::RunEvent::ExitRequested { .. } = event {
                if let Some(state) = app.try_state::<DaemonChild>() {
                    if let Ok(mut guard) = state.0.lock() {
                        if let Some(mut child) = guard.take() {
                            let _ = child.kill();
                            let _ = child.wait();
                        }
                    }
                }
            }
        });
}
