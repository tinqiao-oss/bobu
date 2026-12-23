//! The few Win32 calls the island needs.
use std::ptr::{null, null_mut};
use crate::island::{Rect, Screen};
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Graphics::Dwm::DwmFlush;
use windows_sys::Win32::Graphics::Gdi::*;
use windows_sys::Win32::Globalization::*;
use windows_sys::Win32::System::Registry::*;
use windows_sys::Win32::System::Threading::*;
use windows_sys::Win32::UI::HiDpi::*;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::*;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

/// A window or event handle that may cross threads.
#[derive(Clone, Copy)]
pub struct Handle(pub HANDLE);
unsafe impl Send for Handle {}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

const QUIT: &str = "Local\\BobuDesktopQuit";

/// Signalled when an installer wants this instance to end.
pub fn quit_event() -> Handle {
    unsafe { Handle(CreateEventW(null(), 0, 0, wide(QUIT).as_ptr())) }
}

/// Ask the running instance to end and wait until it has.
pub fn quit_running() {
    let open = || unsafe { OpenEventW(EVENT_MODIFY_STATE, 0, wide(QUIT).as_ptr()) };
    for _ in 0..50 {
        let event = open();
        if event.is_null() {
            break;
        }
        unsafe {
            SetEvent(event);
            CloseHandle(event);
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    // Its feed ends right after it and still holds the runtime files for a moment.
    std::thread::sleep(std::time::Duration::from_millis(700));
}

/// Chinese when either the display language or the region is.
pub fn speaks_chinese() -> bool {
    let mut name = [0u16; 85];
    let region = unsafe { GetUserDefaultLocaleName(name.as_mut_ptr(), name.len() as i32) } > 2
        && String::from_utf16_lossy(&name[..2]).eq_ignore_ascii_case("zh");
    region || unsafe { GetUserDefaultUILanguage() } & 0x3ff == 4
}

const RUN: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";

/// Whether this very program starts when the user signs in.
pub fn starts_with_windows(name: &str) -> bool {
    let mut value = [0u16; 1024];
    let mut size = size_of_val(&value) as u32;
    let found = unsafe {
        RegGetValueW(HKEY_CURRENT_USER, wide(RUN).as_ptr(), wide(name).as_ptr(), RRF_RT_REG_SZ, null_mut(),
                     value.as_mut_ptr().cast(), &mut size)
    };
    let end = value.iter().position(|c| *c == 0).unwrap_or(0);
    found == ERROR_SUCCESS && command_line().is_some_and(|c| c.eq_ignore_ascii_case(&String::from_utf16_lossy(&value[..end])))
}

pub fn start_with_windows(name: &str, on: bool) -> bool {
    unsafe {
        if !on {
            return RegDeleteKeyValueW(HKEY_CURRENT_USER, wide(RUN).as_ptr(), wide(name).as_ptr()) == ERROR_SUCCESS;
        }
        let Some(command) = command_line().map(|c| wide(&c)) else { return false };
        RegSetKeyValueW(HKEY_CURRENT_USER, wide(RUN).as_ptr(), wide(name).as_ptr(), REG_SZ, command.as_ptr().cast(),
                        (command.len() * 2) as u32) == ERROR_SUCCESS
    }
}

fn command_line() -> Option<String> {
    Some(format!("\"{}\"", std::env::current_exe().ok()?.to_str()?))
}

/// None when another instance is running; that one is told to open.
pub fn single_instance() -> Option<Handle> {
    unsafe {
        let event = CreateEventW(null(), 0, 0, wide("Local\\BobuDesktopToggle").as_ptr());
        if GetLastError() == ERROR_ALREADY_EXISTS {
            SetEvent(event);
            return None;
        }
        Some(Handle(event))
    }
}

pub fn signalled(event: HANDLE) -> bool {
    !event.is_null() && unsafe { WaitForSingleObject(event, 0) == WAIT_OBJECT_0 }
}

/// The screen at this point, for an island of this size.
pub fn screen_at(x: i32, y: i32, size: f64) -> Screen {
    unsafe {
        let m = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
        let mut info: MONITORINFO = std::mem::zeroed();
        info.cbSize = size_of::<MONITORINFO>() as u32;
        GetMonitorInfoW(m, &mut info);
        let (mut dx, mut dy) = (96, 96);
        GetDpiForMonitor(m, MDT_EFFECTIVE_DPI, &mut dx, &mut dy);
        let r = info.rcMonitor;
        let rect = |r: RECT| Rect { left: r.left as f64, top: r.top as f64, right: r.right as f64, bottom: r.bottom as f64 };
        let work = rect(info.rcWork);
        let dpi = dx as f64 / 96.0;
        let zoom = Screen::zoom_to_fit(dpi, &work, size);
        Screen {
            area: rect(r),
            work,
            scale: dpi * zoom,
            zoom,
        }
    }
}

pub fn cursor() -> (i32, i32) {
    let mut p = POINT { x: i32::MIN / 2, y: i32::MIN / 2 };
    unsafe { GetCursorPos(&mut p) };
    (p.x, p.y)
}

/// Whether the left and the right button are down.
pub fn buttons() -> (bool, bool) {
    let down = |k: u16| unsafe { GetAsyncKeyState(k as i32) } < 0;
    (down(VK_LBUTTON), down(VK_RBUTTON))
}

/// Replaces the last shortcut with these keys, such as "Ctrl+Alt+G". False when another program has them.
/// Must run on the thread that later calls `shortcut_pressed`.
pub fn set_shortcut(keys: Option<&str>) -> bool {
    unsafe {
        UnregisterHotKey(null_mut(), 1);
        let Some(keys) = keys else { return true };
        let shift = if keys.contains("Shift") { MOD_SHIFT } else { 0 };
        let letter = keys.as_bytes()[keys.len() - 1] as u32;
        RegisterHotKey(null_mut(), 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT | shift, letter) != 0
    }
}

pub fn shortcut_pressed() -> bool {
    let mut hit = false;
    unsafe {
        let mut msg: MSG = std::mem::zeroed();
        while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
            hit |= msg.message == WM_HOTKEY;
        }
    }
    hit
}

/// Does a borderless window (video, game, slideshow) cover this screen?
pub fn fullscreen(s: &Screen, own: HWND) -> bool {
    unsafe {
        let w = GetForegroundWindow();
        if w.is_null() || w == own || w == GetShellWindow() || w == GetDesktopWindow() {
            return false;
        }
        let mut name = [0u16; 32];
        let n = GetClassNameW(w, name.as_mut_ptr(), 32).max(0) as usize;
        if ["WorkerW", "Progman"].contains(&String::from_utf16_lossy(&name[..n]).as_str()) {
            return false;
        }
        let mut r: RECT = std::mem::zeroed();
        GetWindowRect(w, &mut r);
        let a = s.area;
        let caption = GetWindowLongPtrW(w, GWL_STYLE) as u32 & WS_CAPTION == WS_CAPTION;
        !caption && r.left as f64 <= a.left && r.top as f64 <= a.top && r.right as f64 >= a.right && r.bottom as f64 >= a.bottom
    }
}

pub fn prepare(hwnd: HWND) {
    unsafe {
        let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
        let add = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW;
        SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | add as isize);
        SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA);
        // Keeps our own pixels out of `backdrop`; screenshots and recordings skip the island too.
        if SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) == 0 {
            eprintln!("capture exclusion failed: {}", GetLastError());
        }
    }
}

/// The window that has the keyboard.
pub fn in_front() -> Handle {
    unsafe { Handle(GetForegroundWindow()) }
}

/// Give the keyboard back to this window if ours still has it.
pub fn bring_back(window: Handle, own: HWND) {
    unsafe {
        if GetForegroundWindow() == own {
            SetForegroundWindow(window.0);
        }
    }
}

pub fn click_through(hwnd: HWND, on: bool) {
    unsafe {
        let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
        let bit = WS_EX_TRANSPARENT as isize;
        SetWindowLongPtrW(hwnd, GWL_EXSTYLE, if on { ex | bit } else { ex & !bit });
    }
}

/// Is the island the topmost window at this point?
pub fn hits(hwnd: HWND, x: i32, y: i32) -> bool {
    unsafe { GetAncestor(WindowFromPoint(POINT { x, y }), GA_ROOT) == hwnd }
}

/// Centre the window on a point and show it without activating it.
pub fn show(hwnd: HWND, center: (f64, f64), size: (f64, f64), scale: f64) {
    let (w, h) = (size.0 * scale, size.1 * scale);
    let (x, y) = (center.0 - w / 2.0, center.1 - h / 2.0);
    unsafe {
        SetWindowPos(hwnd, HWND_TOPMOST, x.round() as i32, y.round() as i32, w.round() as i32, h.round() as i32, SWP_NOACTIVATE | SWP_SHOWWINDOW);
    }
}

/// Wait for the next screen refresh, for smooth movement.
pub fn next_frame() {
    if unsafe { DwmFlush() } != 0 {
        std::thread::sleep(std::time::Duration::from_millis(8));
    }
}

pub fn hide(hwnd: HWND) {
    unsafe { ShowWindow(hwnd, SW_HIDE) };
}

/// Screen pixels behind the window at half size: u32 width, u32 height, RGBA.
pub fn backdrop(hwnd: HWND) -> Option<Vec<u8>> {
    unsafe {
        if IsWindowVisible(hwnd) == 0 {
            return None;
        }
        // Without the exclusion we would film ourselves.
        let mut affinity = 0;
        if GetWindowDisplayAffinity(hwnd, &mut affinity) == 0 || affinity != WDA_EXCLUDEFROMCAPTURE {
            return None;
        }
        let mut r: RECT = std::mem::zeroed();
        GetWindowRect(hwnd, &mut r);
        let (w, h) = ((r.right - r.left) & !1, (r.bottom - r.top) & !1);
        if w <= 0 || h <= 0 {
            return None;
        }
        let mut info: BITMAPINFO = std::mem::zeroed();
        info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
        info.bmiHeader.biWidth = w;
        info.bmiHeader.biHeight = -h;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;

        let screen = GetDC(null_mut());
        let dc = CreateCompatibleDC(screen);
        let mut bits = null_mut();
        let bmp = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
        let mut out = None;
        if !bmp.is_null() {
            let old = SelectObject(dc, bmp);
            if BitBlt(dc, 0, 0, w, h, screen, r.left, r.top, SRCCOPY) != 0 {
                GdiFlush();
                let src = std::slice::from_raw_parts(bits as *const u8, (w * h * 4) as usize);
                out = Some(halve(src, w as usize, h as usize));
            }
            SelectObject(dc, old);
            DeleteObject(bmp);
        }
        DeleteDC(dc);
        ReleaseDC(null_mut(), screen);
        out
    }
}

/// BGRA in, half-size opaque RGBA with a size header out.
fn halve(src: &[u8], w: usize, h: usize) -> Vec<u8> {
    let (hw, hh) = (w / 2, h / 2);
    let mut out = Vec::with_capacity(8 + hw * hh * 4);
    out.extend((hw as u32).to_le_bytes());
    out.extend((hh as u32).to_le_bytes());
    for y in 0..hh {
        for x in 0..hw {
            let i = (y * 2 * w + x * 2) * 4;
            let avg = |c: usize| {
                let sum = src[i + c] as u16 + src[i + 4 + c] as u16 + src[i + w * 4 + c] as u16 + src[i + w * 4 + 4 + c] as u16;
                (sum / 4) as u8
            };
            out.extend([avg(2), avg(1), avg(0), 255]);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn autostart_can_be_switched() {
        let name = format!("BobuTest{}", std::process::id());
        assert!(!starts_with_windows(&name));
        assert!(start_with_windows(&name, true) && starts_with_windows(&name));
        assert!(start_with_windows(&name, false) && !starts_with_windows(&name));
    }

    #[test]
    fn halve_averages_and_swaps_channels() {
        let px = |b, g, r| [b, g, r, 0u8];
        let src: Vec<u8> = [px(0, 10, 100), px(4, 10, 200), px(8, 10, 100), px(12, 10, 200)].concat();
        assert_eq!(halve(&src, 2, 2), [1, 0, 0, 0, 1, 0, 0, 0, 150, 10, 6, 255]);
    }
}
