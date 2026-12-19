//! JARVIS shell: orb always-on-top + panel on demand.
//! All capability lives in the Python daemon (localhost panel API);
//! the shell only shows state, opens the panel, autostarts, updates,
//! and exposes the kill switch. Least-privilege capabilities: no
//! fs/shell/http permissions are granted to any window.

use tauri::{AppHandle, Manager};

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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // Autostart at logon (per-user, no admin). The daemon itself
        // is started by Task Scheduler in the interactive session;
        // the shell autostart toggle lives in Settings.
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .plugin(tauri_plugin_process::init())
        .setup(|app| {
            #[cfg(desktop)]
            app.handle()
                .plugin(tauri_plugin_updater::Builder::new().build())?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![open_panel, hide_panel])
        .run(tauri::generate_context!())
        .expect("error while running JARVIS shell");
}
