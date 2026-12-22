//! Glancery desktop island (prototype, Windows only, demo data).
//! Push the cursor against the top centre of a screen, or press Ctrl+Alt+G, to open it.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod win;

use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering::Relaxed};
use std::time::{Duration, Instant};
use tauri::menu::{CheckMenuItem, Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder};

// Logical size of the window; it leaves room around the glass for its shadow.
const WIN: (f64, f64) = (720.0, 300.0);
const PANEL: (f64, f64) = (580.0, 210.0);
const PILL: (f64, f64) = (238.0, 58.0);
const PUSH_DWELL: Duration = Duration::from_millis(160);
const PILL_DWELL: Duration = Duration::from_millis(260);
const LEAVE_DELAY: Duration = Duration::from_millis(450);
const HIDE_ANIMATION: Duration = Duration::from_millis(600);
/// Opened by shortcut and never touched: close by itself.
const UNTOUCHED: Duration = Duration::from_secs(8);

#[derive(Clone, Copy, PartialEq, Debug)]
#[repr(u8)]
enum View {
    Hidden,
    Pill,
    Open,
}

impl View {
    fn name(self) -> &'static str {
        match self {
            View::Hidden => "hidden",
            View::Pill => "pill",
            View::Open => "open",
        }
    }
}

struct Shared {
    view: AtomicU8,
    waiting: AtomicBool,
}

fn payload(app: &AppHandle) -> Value {
    let s = app.state::<Shared>();
    let view = [View::Hidden, View::Pill, View::Open][s.view.load(Relaxed) as usize];
    let waiting = s.waiting.load(Relaxed);
        json!({
        "view": view.name(),
        "waiting": waiting.then(|| json!({"title": "官网首页改版", "minutes": 6})),
        "running": [{"title": "发版前审计", "minutes": 24}, {"title": "第 53 期口播稿", "minutes": 18}],
        "quota": [["Claude", 29], ["Codex", 47], ["Gemini", 73]],
    })
}

#[tauri::command]
fn state(app: AppHandle) -> Value {
    payload(&app)
}

/// Half-size RGBA pixels of what is behind the window, after an 8-byte size header.
/// They only feed the glass shader in our own page and are never stored.
#[tauri::command(async)]
fn backdrop(app: AppHandle) -> tauri::ipc::Response {
    let hwnd = app.get_webview_window("main").and_then(|w| w.hwnd().ok());
    let bytes = hwnd.and_then(|h| win::backdrop(h.0 as _)).unwrap_or_default();
    tauri::ipc::Response::new(bytes)
}

fn run_loop(app: AppHandle, hwnd: win::Handle, toggle: win::Handle) {
    let hwnd = hwnd.0;
    let hotkey = win::register_hotkey();
    if !hotkey {
        eprintln!("Ctrl+Alt+G is taken by another program; the shortcut is off");
    }
    let shared = app.state::<Shared>();
    let mut view = View::Hidden;
    let mut screen = win::primary_screen();
    let mut dwell: Option<Instant> = None;
    let mut left: Option<Instant> = None;
    let mut entered = false;
    let mut opened = Instant::now();
    let mut hide_at: Option<Instant> = None;
    let mut last_waiting = shared.waiting.load(Relaxed);

    loop {
        std::thread::sleep(Duration::from_millis(if view == View::Open { 16 } else { 33 }));
        let now = Instant::now();
        let (x, y) = win::cursor();
        let toggled = win::hotkey_pressed() | win::signalled(toggle.0);
        let waiting = shared.waiting.load(Relaxed);
        let here = win::screen_at(x, y);
        let busy = win::button_down();

        // Is the cursor within `size`, measured from the top centre of the screen?
        let within = |s: &win::Screen, size: (f64, f64)| {
            let half = (size.0 * s.scale / 2.0) as i32;
            (x - s.center_x()).abs() <= half && y >= s.top && y <= s.top + (size.1 * s.scale) as i32
        };

        let mut next = view;
        if view == View::Open {
            let inside = within(&screen, PANEL);
            entered |= inside;
            if inside {
                left = None;
            } else if entered {
                let since = *left.get_or_insert(now);
                if now - since >= LEAVE_DELAY && !busy {
                    next = View::Hidden;
                }
            } else if now - opened >= UNTOUCHED {
                next = View::Hidden;
            }
            if toggled {
                next = View::Hidden;
            }
        } else {
            let pushing = y <= here.top && within(&here, PANEL);
            let on_pill = view == View::Pill && within(&screen, PILL);
            let need = if pushing { PUSH_DWELL } else { PILL_DWELL };
            // Dragging a window to the top edge must not open it.
            if (pushing || on_pill) && !busy && !win::fullscreen(&here, hwnd) {
                if now - *dwell.get_or_insert(now) >= need {
                    next = View::Open;
                }
            } else {
                dwell = None;
            }
            if toggled {
                next = View::Open;
            }
            if next == View::Open {
                screen = here;
            }
        }
        if next != View::Open {
            let show = waiting && !win::fullscreen(&screen, hwnd);
            next = if show { View::Pill } else { View::Hidden };
        }

        if next != view || waiting != last_waiting {
            last_waiting = waiting;
            if next == View::Open && view != View::Open {
                (dwell, left, entered, opened) = (None, None, false, now);
            }
            view = next;
            shared.view.store(view as u8, Relaxed);
            if view == View::Hidden {
                hide_at = Some(now + HIDE_ANIMATION);
            } else {
                hide_at = None;
                win::show(hwnd, &screen, WIN);
            }
            // Clicks pass through unless the panel is open.
            win::click_through(hwnd, view != View::Open);
            let _ = app.emit("view", payload(&app));
        }
        if hide_at.is_some_and(|t| now >= t) {
            hide_at = None;
            win::hide(hwnd);
        }
    }
}

fn main() {
    // A second start opens the running one and exits.
    let Some(toggle) = win::single_instance() else { return };
    // `--calm` starts the demo with nobody waiting, so the island stays out of sight.
    let waiting = !std::env::args().any(|a| a == "--calm");

    tauri::Builder::default()
        .manage(Shared { view: AtomicU8::new(0), waiting: AtomicBool::new(waiting) })
        .invoke_handler(tauri::generate_handler![state, backdrop])
        .setup(move |app| {
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title("Glancery")
                .inner_size(WIN.0, WIN.1)
                .transparent(true)
                .decorations(false)
                .shadow(false)
                .resizable(false)
                .always_on_top(true)
                .skip_taskbar(true)
                .focused(false)
                .focusable(false)
                .visible(false)
                .build()?;
            let hwnd = win::Handle(window.hwnd()?.0 as _);
            win::prepare(hwnd.0);

            let wait = CheckMenuItem::with_id(app, "wait", "演示：有人等你批准", true, waiting, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&wait, &quit])?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().expect("bundled icon").clone())
                .tooltip("Glancery（演示数据）")
                .menu(&menu)
                .on_menu_event(move |app, e| match e.id().as_ref() {
                    "wait" => {
                        let on = wait.is_checked().unwrap_or(true);
                        app.state::<Shared>().waiting.store(on, Relaxed);
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;

            let handle = app.handle().clone();
            std::thread::spawn(move || run_loop(handle, hwnd, toggle));
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("failed to start Glancery");
}
