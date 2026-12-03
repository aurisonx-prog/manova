//! Hides the operating-system arrow while Manova is in control, and always gives it back.
//!
//! Windows: the system cursors are replaced by a transparent one (`blank.cur`), then
//! restored from the user's settings. Other platforms: no-op for now (docs/HAND_CURSOR.md).

#[cfg(windows)]
mod imp {
    use windows::core::HSTRING;
    use windows::Win32::UI::WindowsAndMessaging::{
        LoadCursorFromFileW, SetSystemCursor, SystemParametersInfoW, OCR_HAND, OCR_IBEAM,
        OCR_NORMAL, OCR_SIZEALL, OCR_SIZENS, OCR_SIZEWE, SPI_SETCURSORS, SYSTEM_CURSOR_ID,
        SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS,
    };

    const SYSTEM_CURSORS: [SYSTEM_CURSOR_ID; 6] =
        [OCR_NORMAL, OCR_HAND, OCR_IBEAM, OCR_SIZEALL, OCR_SIZEWE, OCR_SIZENS];

    pub fn hide(blank_cur_path: &str) {
        let path = HSTRING::from(blank_cur_path);
        for id in SYSTEM_CURSORS {
            // SetSystemCursor takes ownership of the handle: load one per cursor.
            unsafe {
                if let Ok(handle) = LoadCursorFromFileW(&path) {
                    let _ = SetSystemCursor(handle, id);
                }
            }
        }
    }

    pub fn restore() {
        unsafe {
            let _ = SystemParametersInfoW(SPI_SETCURSORS, 0, None, SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0));
        }
    }
}

#[cfg(not(windows))]
mod imp {
    pub fn hide(_blank_cur_path: &str) {}
    pub fn restore() {}
}

pub use imp::{hide, restore};

/// Restores the arrow now (a previous run may have crashed while it was hidden)
/// and on any later Rust panic.
pub fn restore_now_and_on_panic() {
    restore();
    let default_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        restore();
        default_hook(info);
    }));
}
