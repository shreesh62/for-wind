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
//! Autostart and update checks are opt-in Settings
//! (shell.autostart / shell.update_check, served by the daemon
//! orb endpoint); the panel page syncs autostart and, when
//! update_check is on, asks the shell to check and PROMPTS
//! before installing. Nothing ever downloads or installs an
//! update silently, and a placeholder updater pubkey makes
//! the check fail honestly. JARVIS_SHELL_AUTOSTART=1 remains
//! an explicit env opt-in for autostart only.

use std::io::Read as _;
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use tauri::{AppHandle, Manager};

struct DaemonChild(Mutex<Option<Child>>>);

/// An update the user has been shown and not yet accepted.
/// Stored between check_for_update (prompt) and
/// install_pending_update (explicit click) so the thing
/// installed is the thing that was prompted about.
#[cfg(desktop)]
struct PendingUpdate(
    Mutex<Option<tauri_plugin_updater::Update>>);

#[derive(serde::Serialize)]
struct UpdateInfo {
    version: String,
    notes: String,
}

/// Custom commands are not capability-gated by window the
/// way plugin permissions are: any webview could invoke
/// them. Panel-only commands verify the caller window.
fn require_panel(
    window: &tauri::WebviewWindow,
) -> Result<(), String> {
    if window.label() == "panel" {
        Ok(())
    } else {
        Err("command is panel-only".into())
    }
}

/// Check only: never downloads. Returns the available
/// version for the panel prompt, or None when up to date.
/// Errors (placeholder pubkey, offline, bad manifest) are
/// returned as text for the panel to show honestly.
#[cfg(desktop)]
#[tauri::command]
async fn check_for_update(
    app: AppHandle,
    window: tauri::WebviewWindow,
) -> Result<Option<UpdateInfo>, String> {
    require_panel(&window)?;
    use tauri_plugin_updater::UpdaterExt;
    let updater = app.updater().map_err(|e| e.to_string())?;
    let found = match updater.check().await {
        Ok(found) => found,
        Err(check_error) => {
            // A failed recheck clears the stored pending
            // update like the up-to-date branch
            // (crazy346): the panel cleared its prompt,
            // so no stale pending install survives it.
            if let Some(state) =
                app.try_state::<PendingUpdate>()
            {
                if let Ok(mut guard) = state.0.lock() {
                    *guard = None;
                }
            }
            return Err(check_error.to_string());
        }
    };
    match found {
        Some(update) => {
            // Prompting for an update we failed to store would
            // make Install fail with "no update pending": the
            // prompt must only exist when install can honour it.
            let state = app
                .try_state::<PendingUpdate>()
                .ok_or("updater unavailable")?;
            let mut guard =
                state.0.lock().map_err(|_| "updater busy")?;
            // Consent bound (crazy293/310): a recheck
            // returning the same version with different
            // notes must not swap the pending update
            // under the prompt already shown; keep the
            // prompted one AND return its notes, never
            // the recheck's new notes for the old
            // pending install.
            let keep_prompted = matches!(
                guard.as_ref(),
                Some(existing)
                    if existing.version == update.version);
            let info = if keep_prompted {
                let existing = guard.as_ref().unwrap();
                UpdateInfo {
                    version: existing.version.clone(),
                    notes: existing
                        .body
                        .clone()
                        .unwrap_or_default(),
                }
            } else {
                let info = UpdateInfo {
                    version: update.version.clone(),
                    notes: update
                        .body
                        .clone()
                        .unwrap_or_default(),
                };
                *guard = Some(update);
                info
            };
            Ok(Some(info))
        }
        None => {
            // Up to date supersedes any earlier pending
            // update: Install must not install a version
            // that is no longer on offer.
            if let Some(state) =
                app.try_state::<PendingUpdate>()
            {
                if let Ok(mut guard) = state.0.lock() {
                    *guard = None;
                }
            }
            Ok(None)
        }
    }
}

/// Install the prompted update, then relaunch. Only reachable
/// from the panel's explicit Install click after
/// check_for_update; with nothing pending it refuses.
#[cfg(desktop)]
#[tauri::command]
async fn install_pending_update(
    app: AppHandle,
    window: tauri::WebviewWindow,
    expected_version: String,
) -> Result<(), String> {
    require_panel(&window)?;
    // Consent was for the prompted version: take and
    // verify under one lock, so a pending update swapped
    // by a concurrent check between verify and take can
    // never install under that click. A mismatch is put
    // back: it is still the update on offer.
    let update = {
        let state = app
            .try_state::<PendingUpdate>()
            .ok_or("updater unavailable")?;
        let mut guard = state.0.lock().map_err(|_| "updater busy")?;
        let taken = guard
            .take()
            .ok_or("no update pending; check first")?;
        if taken.version != expected_version {
            let pending_version = taken.version.clone();
            *guard = Some(taken);
            return Err(format!(
                "pending update {pending_version} is not \
                 the prompted {expected_version}; check again"));
        }
        taken
    };
    if let Err(e) = update
        .download_and_install(|_, _| {}, || {})
        .await
    {
        // Put the prompted update back: the panel re-enables
        // Install on failure, and that retry must not fail with
        // "no update pending" for an update still on offer.
        if let Some(state) = app.try_state::<PendingUpdate>() {
            if let Ok(mut guard) = state.0.lock() {
                if guard.is_none() {
                    *guard = Some(update);
                }
            }
        }
        return Err(e.to_string());
    }
    // Relaunch into the new version (on Windows the passive
    // installer may exit us first; restart is the contract
    // on every platform where we survive the install).
    app.restart();
}

#[cfg(not(desktop))]
#[tauri::command]
async fn check_for_update(
    _app: AppHandle,
    window: tauri::WebviewWindow,
) -> Result<Option<UpdateInfo>, String> {
    require_panel(&window)?;
    Err("updater is desktop-only".into())
}

#[cfg(not(desktop))]
#[tauri::command]
async fn install_pending_update(
    _app: AppHandle,
    window: tauri::WebviewWindow,
    _expected_version: String,
) -> Result<(), String> {
    require_panel(&window)?;
    Err("updater is desktop-only".into())
}

/// Sync per-user autostart with the shell.autostart setting.
/// The panel calls this after reading Settings; plugin
/// registration alone never enables it.
#[tauri::command]
fn set_autostart(
    app: AppHandle,
    window: tauri::WebviewWindow,
    enabled: bool,
) -> Result<(), String> {
    require_panel(&window)?;
    use tauri_plugin_autostart::ManagerExt;
    let manager = app.autolaunch();
    if enabled {
        manager.enable().map_err(|e| e.to_string())?;
    } else {
        manager.disable().map_err(|e| e.to_string())?;
    }
    // A toggle that reports success while the OS registration
    // disagrees is a fake toggle: verify before claiming sync.
    match manager.is_enabled() {
        Ok(actual) if actual == enabled => Ok(()),
        Ok(actual) => Err(format!(
            "autostart registration is {actual}, wanted {enabled}")),
        Err(e) => Err(format!(
            "autostart state unreadable after sync: {e}")),
    }
}

#[tauri::command]
fn open_panel(app: AppHandle) -> Result<(), String> {
    // Errors reach the orb, which shows them: a click that
    // silently does nothing reads as a dead shell.
    let panel = app
        .get_webview_window("panel")
        .ok_or("panel window missing")?;
    panel.show().map_err(|e| e.to_string())?;
    panel.set_focus().map_err(|e| e.to_string())
}

#[tauri::command]
fn hide_panel(
    app: AppHandle,
    window: tauri::WebviewWindow,
) -> Result<(), String> {
    require_panel(&window)?;
    let panel = app
        .get_webview_window("panel")
        .ok_or("panel window missing")?;
    panel.hide().map_err(|e| e.to_string())
}

/// Explicit quit: closing windows only hides them (panel is
/// re-shown by the orb; the orb must not vanish), so without
/// this the shell could only be killed from Task Manager.
/// ExitRequested handling below stops a shell-spawned daemon.
#[tauri::command]
fn quit_shell(app: AppHandle, window: tauri::WebviewWindow) {
    if require_panel(&window).is_err() {
        return;
    }
    app.exit(0);
}


/// Orb window position, persisted across shell restarts.
/// Dragging the orb somewhere and having it snap back to
/// the default corner on every launch makes the drag a
/// fake. Saved (debounced) on move, restored at setup,
/// validated against the actual monitors so a corrupt or
/// stale off-screen position can never strand the orb.
struct OrbPosition {
    path: PathBuf,
    pending: Arc<Mutex<Option<(i32, i32)>>>,
    generation: Arc<AtomicU64>,
}

fn parse_orb_position(text: &str) -> Option<(i32, i32)> {
    fn field(text: &str, key: &str) -> Option<i64> {
        let needle = format!("\"{key}\"");
        let rest = &text[text.find(&needle)? + needle.len()..];
        let rest = rest.trim_start().strip_prefix(':')?;
        let rest = rest.trim_start();
        let end = rest
            .find(|c: char| !(c == '-' || c.is_ascii_digit()))
            .unwrap_or(rest.len());
        if end == 0 {
            return None;
        }
        // 1.5 / 12abc are corrupt, not 1 / 12.
        match rest[end..].chars().next() {
            None | Some(',') | Some('}') => {}
            Some(c) if c.is_whitespace() => {}
            Some(_) => return None,
        }
        rest[..end].parse::<i64>().ok()
    }
    let x = field(text, "x")?;
    let y = field(text, "y")?;
    // Real multi-monitor coordinates are far inside this;
    // anything beyond is corrupt, not a place.
    if x.abs() > 100_000 || y.abs() > 100_000 {
        return None;
    }
    Some((x as i32, y as i32))
}

fn clamp_orb_position(
    pos: (i32, i32),
    monitors: &[(i32, i32, i32, i32)],
    size: (i32, i32),
) -> (i32, i32) {
    if monitors.is_empty() {
        return pos;
    }
    // Keep the position when a usable part of the orb is
    // visible on some monitor (edge-hugging is legitimate).
    let need = (size.0.min(48), size.1.min(48));
    for &(mx, my, mw, mh) in monitors {
        let overlap_x = (pos.0 + size.0).min(mx + mw)
            - pos.0.max(mx);
        let overlap_y = (pos.1 + size.1).min(my + mh)
            - pos.1.max(my);
        if overlap_x >= need.0 && overlap_y >= need.1 {
            return pos;
        }
    }
    // Off every monitor (display unplugged, corrupt file):
    // clamp fully onto the first monitor.
    let (mx, my, mw, mh) = monitors[0];
    let max_x = mx + (mw - size.0).max(0);
    let max_y = my + (mh - size.1).max(0);
    (pos.0.clamp(mx, max_x), pos.1.clamp(my, max_y))
}

fn write_orb_position(path: &PathBuf, pos: (i32, i32)) {
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let tmp = path.with_extension("json.tmp");
    let body = format!("{{\"x\":{},\"y\":{}}}\n", pos.0, pos.1);
    if std::fs::write(&tmp, body).is_ok() {
        let _ = std::fs::rename(&tmp, path);
    }
}

fn schedule_orb_position_save(state: &OrbPosition, pos: (i32, i32)) {
    if let Ok(mut pending) = state.pending.lock() {
        *pending = Some(pos);
    }
    let generation =
        state.generation.fetch_add(1, Ordering::SeqCst) + 1;
    let pending = Arc::clone(&state.pending);
    let counter = Arc::clone(&state.generation);
    let path = state.path.clone();
    // Debounce the drag's move-event stream: only the
    // position the orb settles at is written.
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        if counter.load(Ordering::SeqCst) != generation {
            return;
        }
        let settled = pending
            .lock()
            .ok()
            .and_then(|mut guard| guard.take());
        if let Some(pos) = settled {
            write_orb_position(&path, pos);
        }
    });
}

fn restore_orb_position(app: &AppHandle) -> Option<OrbPosition> {
    let dir = app.path().app_config_dir().ok()?;
    let path = dir.join("orb-position.json");
    let state = OrbPosition {
        path: path.clone(),
        pending: Arc::new(Mutex::new(None)),
        generation: Arc::new(AtomicU64::new(0)),
    };
    // Bounded read: a corrupt/huge file is ignored (default
    // position), never trusted or fatal.
    let text = std::fs::File::open(&path)
        .ok()
        .and_then(|file| {
            let mut buf = String::new();
            file.take(4096).read_to_string(&mut buf).ok()?;
            Some(buf)
        });
    if let Some(pos) = text.as_deref().and_then(parse_orb_position)
    {
        if let Some(orb) = app.get_webview_window("orb") {
            let monitors: Vec<(i32, i32, i32, i32)> = orb
                .available_monitors()
                .map(|list| {
                    list.iter()
                        .map(|m| {
                            let p = m.position();
                            let s = m.size();
                            (p.x, p.y, s.width as i32,
                             s.height as i32)
                        })
                        .collect()
                })
                .unwrap_or_default();
            let size = orb
                .outer_size()
                .map(|s| (s.width as i32, s.height as i32))
                .unwrap_or((96, 96));
            let clamped =
                clamp_orb_position(pos, &monitors, size);
            let _ = orb.set_position(tauri::PhysicalPosition::new(
                clamped.0, clamped.1,
            ));
        }
    }
    Some(state)
}

fn daemon_candidates(app: &AppHandle) -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(explicit) = std::env::var("JARVIS_DAEMON_EXE") {
        let path = PathBuf::from(explicit.trim());
        // Relative explicit paths resolve against the
        // caller's cwd: never spawn whatever sits there.
        if path.is_absolute() {
            out.push(path);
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
    // An explicit JARVIS_DAEMON_EXE that does not exist is a
    // configuration error, not a cue to silently spawn some
    // other binary found beside the shell.
    if let Ok(explicit) = std::env::var("JARVIS_DAEMON_EXE") {
        let explicit = explicit.trim();
        if !explicit.is_empty()
            && (!PathBuf::from(explicit).is_absolute()
                || !PathBuf::from(explicit).is_file())
        {
            eprintln!(
                "jarvis-shell: JARVIS_DAEMON_EXE={explicit} is                  not a file; face-only mode");
            return None;
        }
    }
    for candidate in daemon_candidates(app) {
        if candidate.is_file() {
            match Command::new(&candidate).spawn() {
                Ok(child) => return Some(child),
                Err(e) => eprintln!(
                    "jarvis-shell: daemon spawn {} failed: {e}",
                    candidate.display()),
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
        .setup(|app| {
            #[cfg(desktop)]
            app.handle()
                .plugin(tauri_plugin_updater::Builder::new().build())?;

            #[cfg(desktop)]
            app.manage(PendingUpdate(Mutex::new(None)));
            let child = spawn_daemon(app.handle());
            app.manage(DaemonChild(Mutex::new(child)));
            if let Some(orb_position) =
                restore_orb_position(app.handle())
            {
                app.manage(orb_position);
            }

            if std::env::var("JARVIS_SHELL_AUTOSTART")
                .map(|v| v == "1")
                .unwrap_or(false)
            {
                use tauri_plugin_autostart::ManagerExt;
                let manager = app.autolaunch();
                if let Err(e) = manager.enable() {
                    eprintln!(
                        "jarvis-shell: JARVIS_SHELL_AUTOSTART                          enable failed: {e}");
                } else if manager.is_enabled() != Ok(true) {
                    eprintln!(
                        "jarvis-shell: JARVIS_SHELL_AUTOSTART                          enable did not verify");
                }
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            // The panel is created once, hidden, and re-shown by
            // open_panel.  A native close would destroy it, after
            // which every orb click silently did nothing; hide
            // instead, matching the panel's own hide command.
            // The orb has no decorations, but Alt+F4 could
            // destroy/hide it and leave the shell running
            // invisibly with no way back (a hidden window also
            // stops its state polling). Refuse orb close
            // outright: Settings always_visible governs whether
            // the orb is drawn/clickable, and Quit shell in the
            // panel is the explicit exit.
            match event {
                tauri::WindowEvent::Moved(position)
                    if window.label() == "orb" =>
                {
                    if let Some(state) = window
                        .app_handle()
                        .try_state::<OrbPosition>()
                    {
                        schedule_orb_position_save(
                            &state,
                            (position.x, position.y),
                        );
                    }
                }
                tauri::WindowEvent::CloseRequested {
                    api, ..
                } => {
                    api.prevent_close();
                    if window.label() == "panel" {
                        let _ = window.hide();
                    }
                }
                _ => {}
            }
        })
        .invoke_handler(tauri::generate_handler![
            open_panel,
            hide_panel,
            quit_shell,
            set_autostart,
            check_for_update,
            install_pending_update
        ])
        .build(tauri::generate_context!())
        .expect("error while building JARVIS shell")
        .run(|app, event| {
            if matches!(
                event,
                tauri::RunEvent::ExitRequested { .. }
                    | tauri::RunEvent::Exit
            ) {
                if let Some(state) =
                    app.try_state::<OrbPosition>()
                {
                    let settled = state
                        .pending
                        .lock()
                        .ok()
                        .and_then(|mut guard| guard.take());
                    if let Some(pos) = settled {
                        write_orb_position(&state.path, pos);
                    }
                }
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

#[cfg(test)]
mod tests {
    use super::{clamp_orb_position, parse_orb_position};

    #[test]
    fn parse_orb_position_round_trip_and_negative() {
        assert_eq!(
            parse_orb_position("{\"x\":120,\"y\":-45}"),
            Some((120, -45))
        );
        assert_eq!(
            parse_orb_position("{ \"y\" : 7, \"x\" : -1920 }"),
            Some((-1920, 7))
        );
    }

    #[test]
    fn parse_orb_position_rejects_corrupt() {
        for bad in [
            "",
            "not json",
            "{\"x\":\"left\",\"y\":3}",
            "{\"x\":1}",
            "{\"x\":99999999999999999999,\"y\":0}",
            "{\"x\":200000,\"y\":0}",
            "{\"x\":1.5,\"y\":0}",
        ] {
            assert_eq!(parse_orb_position(bad), None, "{bad}");
        }
    }

    #[test]
    fn clamp_orb_position_keeps_visible_edge() {
        let monitors = [(0, 0, 1920, 1080), (-1920, 0, 1920, 1080)];
        assert_eq!(
            clamp_orb_position((1860, 100), &monitors, (96, 96)),
            (1860, 100)
        );
        // Only a sliver visible: rescued fully on-screen.
        assert_eq!(
            clamp_orb_position((1900, 100), &monitors, (96, 96)),
            (1824, 100)
        );
        assert_eq!(
            clamp_orb_position((-1800, 100), &monitors, (96, 96)),
            (-1800, 100)
        );
    }

    #[test]
    fn clamp_orb_position_rescues_offscreen() {
        let monitors = [(0, 0, 1920, 1080)];
        assert_eq!(
            clamp_orb_position((50000, -50000), &monitors, (96, 96)),
            (1824, 0)
        );
        assert_eq!(
            clamp_orb_position((10, 10), &[], (96, 96)),
            (10, 10)
        );
    }
}
