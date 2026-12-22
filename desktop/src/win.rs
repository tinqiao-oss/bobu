//! The few Win32 calls the island needs.
use std::ptr::{null, null_mut};
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Graphics::Gdi::*;
use windows_sys::Win32::System::Threading::*;
use windows_sys::Win32::UI::HiDpi::*;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::*;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

/// A window or event handle that may cross threads.
#[derive(Clone, Copy)]
pub struct Handle(pub HANDLE);
unsafe impl Send for Handle {}

#[derive(Clone, Copy)]
pub struct Screen {
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
    pub scale: f64,
}

impl Screen {
    pub fn center_x(&self) -> i32 {
        (self.left + self.right) / 2
    }
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

/// None when another instance is running; that one is told to open.
pub fn single_instance() -> Option<Handle> {
    unsafe {
        let event = CreateEventW(null(), 0, 0, wide("Local\\GlanceryDesktopToggle").as_ptr());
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

pub fn screen_at(x: i32, y: i32) -> Screen {
    unsafe {
        let m = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
        let mut info: MONITORINFO = std::mem::zeroed();
        info.cbSize = size_of::<MONITORINFO>() as u32;
        GetMonitorInfoW(m, &mut info);
        let (mut dx, mut dy) = (96, 96);
        GetDpiForMonitor(m, MDT_EFFECTIVE_DPI, &mut dx, &mut dy);
        let r = info.rcMonitor;
        Screen { left: r.left, top: r.top, right: r.right, bottom: r.bottom, scale: dx as f64 / 96.0 }
    }
}

pub fn primary_screen() -> Screen {
    screen_at(0, 0)
}

pub fn cursor() -> (i32, i32) {
    let mut p = POINT { x: i32::MIN / 2, y: i32::MIN / 2 };
    unsafe { GetCursorPos(&mut p) };
    (p.x, p.y)
}

pub fn button_down() -> bool {
    unsafe { [VK_LBUTTON, VK_RBUTTON].iter().any(|k| GetAsyncKeyState(*k as i32) < 0) }
}

/// Must run on the thread that later calls `hotkey_pressed`.
pub fn register_hotkey() -> bool {
    unsafe { RegisterHotKey(null_mut(), 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, b'G' as u32) != 0 }
}

pub fn hotkey_pressed() -> bool {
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
        let caption = GetWindowLongPtrW(w, GWL_STYLE) as u32 & WS_CAPTION == WS_CAPTION;
        !caption && r.left <= s.left && r.top <= s.top && r.right >= s.right && r.bottom >= s.bottom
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

pub fn click_through(hwnd: HWND, on: bool) {
    unsafe {
        let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
        let bit = WS_EX_TRANSPARENT as isize;
        SetWindowLongPtrW(hwnd, GWL_EXSTYLE, if on { ex | bit } else { ex & !bit });
    }
}

pub fn show(hwnd: HWND, s: &Screen, size: (f64, f64)) {
    let (w, h) = ((size.0 * s.scale) as i32, (size.1 * s.scale) as i32);
    unsafe {
        SetWindowPos(hwnd, HWND_TOPMOST, s.center_x() - w / 2, s.top, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW);
    }
}

pub fn hide(hwnd: HWND) {
    unsafe { ShowWindow(hwnd, SW_HIDE) };
}

/// Screen pixels behind the window at half size: u32 width, u32 height, RGBA.
pub fn backdrop(hwnd: HWND) -> Option<Vec<u8>> {
    unsafe {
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
    #[test]
    fn halve_averages_and_swaps_channels() {
        let px = |b, g, r| [b, g, r, 0u8];
        let src: Vec<u8> = [px(0, 10, 100), px(4, 10, 200), px(8, 10, 100), px(12, 10, 200)].concat();
        assert_eq!(super::halve(&src, 2, 2), [1, 0, 0, 0, 1, 0, 0, 0, 150, 10, 6, 255]);
    }
}
