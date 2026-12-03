//! Manova desktop shell: the main window (ui/index.html) and a transparent, click-through
//! overlay (ui/overlay.html) that draws the hand cursor over the whole primary screen.
//! The gesture engine itself runs separately (`horizonx run`) and is reached over WebSocket.

mod system_cursor;

use tauri::{path::BaseDirectory, Manager, PhysicalPosition, PhysicalSize, WindowEvent};

const OVERLAY_WINDOW: &str = "hand-cursor";
const MAIN_WINDOW: &str = "main";
const BLANK_CURSOR: &str = "blank.cur";

/// System cursor position, in CSS pixels of the calling window.
#[tauri::command]
fn cursor_position(window: tauri::WebviewWindow) -> Option<(f64, f64)> {
    let p = window.cursor_position().ok()?;
    let o = window.outer_position().ok()?;
    let k = window.scale_factor().ok()?;
    Some(((p.x - o.x as f64) / k, (p.y - o.y as f64) / k))
}

/// Hides the OS arrow while the engine is engaged, restores it otherwise.
#[tauri::command]
fn set_cursor_hidden(app: tauri::AppHandle, hidden: bool) {
    if !hidden {
        system_cursor::restore();
    } else if let Ok(path) = app.path().resolve(BLANK_CURSOR, BaseDirectory::Resource) {
        if let Some(path) = path.to_str() {
            system_cursor::hide(path);
        }
    }
}

/// Stretches the overlay over the primary monitor and lets clicks pass through it.
fn setup_overlay(app: &tauri::App) -> tauri::Result<()> {
    let Some(win) = app.get_webview_window(OVERLAY_WINDOW) else {
        return Ok(());
    };
    if let Some(monitor) = win.primary_monitor()? {
        let (pos, size) = (monitor.position(), monitor.size());
        win.set_position(PhysicalPosition::new(pos.x, pos.y))?;
        win.set_size(PhysicalSize::new(size.width, size.height))?;
    }
    win.set_ignore_cursor_events(true)?;
    win.show()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    system_cursor::restore_now_and_on_panic();

    tauri::Builder::default()
        .setup(|app| {
            if cfg!(debug_assertions) {
                app.handle().plugin(
                    tauri_plugin_log::Builder::default()
                        .level(log::LevelFilter::Info)
                        .build(),
                )?;
            }
            setup_overlay(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() != MAIN_WINDOW {
                return;
            }
            match event {
                WindowEvent::CloseRequested { .. } => system_cursor::restore(),
                // Without this, the invisible overlay would keep the app running.
                WindowEvent::Destroyed => {
                    system_cursor::restore();
                    window.app_handle().exit(0);
                }
                _ => {}
            }
        })
        .invoke_handler(tauri::generate_handler![cursor_position, set_cursor_hidden])
        .run(tauri::generate_context!())
        .expect("error while running the Manova application");
}
