//! Glancery desktop island (Windows only).
//! Push the cursor against its screen edge, or press Ctrl+Alt+G, to open it; drag it anywhere.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod feed;
mod island;
mod win;

use feed::Feed;
use island::{Edge, Input, Island, Place, View, MARGIN, PANEL};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering::Relaxed};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder};

const WINDOW: (f64, f64) = (PANEL.0 + 2.0 * MARGIN, PANEL.1 + 2.0 * MARGIN);
const HIDE_ANIMATION: Duration = Duration::from_millis(600);
/// The pill always shows quotas, so they are asked for now and then without being opened.
const REFRESH_EVERY: Duration = Duration::from_secs(30 * 60);

struct Shared {
    feed: Feed,
    reset: AtomicBool,
    pill_length: AtomicU32,
    /// Last payload sent to the page, for when it loads later than the first event.
    payload: Mutex<Value>,
}

fn payload(isl: &Island, data: &Option<Value>) -> Value {
    let view = match isl.view {
        View::Hidden => "hidden",
        View::Pill => "pill",
        View::Open => "open",
    };
    // Screen bounds in window coordinates: nothing may be drawn on a neighbouring screen.
    // At the bottom it slides behind the taskbar.
    let (a, s) = (isl.screen.area, isl.screen.scale);
    let bottom = if isl.place.edge == Edge::Bottom { isl.screen.work_bottom } else { a.bottom };
    let x = |v: f64| (v - isl.center.0) / s + WINDOW.0 / 2.0;
    let y = |v: f64| (v - isl.center.1) / s + WINDOW.1 / 2.0;
    json!({
        "view": view,
        "edge": isl.place.edge.name(),
        "pill": isl.place.pill(isl.length),
        "dragging": isl.dragging(),
        "bounds": (!isl.moving()).then(|| [x(a.left), y(a.top), x(a.right), y(bottom)]),
        "data": data,
    })
}

fn place_file(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join("place.json"))
}

/// The saved place and a point on the screen it belongs to.
fn load_place(app: &AppHandle) -> Option<(Place, (i32, i32))> {
    let v: Value = serde_json::from_slice(&std::fs::read(place_file(app)?).ok()?).ok()?;
    let edge = Edge::ALL.iter().find(|e| v["edge"] == e.1)?.0;
    let part = |k: &str| v[k].as_f64().filter(|n| (0.0..=1.0).contains(n));
    let on = (v["screen"][0].as_i64()? as i32, v["screen"][1].as_i64()? as i32);
    Some((Place { edge, x: part("x")?, y: part("y")? }, on))
}

fn save_place(app: &AppHandle, isl: &Island) {
    let on = isl.screen.middle();
    let v = json!({"edge": isl.place.edge.name(), "x": isl.place.x, "y": isl.place.y, "screen": on});
    let Some(file) = place_file(app) else { return };
    let done = std::fs::create_dir_all(file.parent().unwrap()).and_then(|_| std::fs::write(&file, v.to_string()));
    if let Err(e) = done {
        eprintln!("could not save the position: {e}");
    }
}

#[tauri::command]
fn state(app: AppHandle) -> Value {
    app.state::<Shared>().payload.lock().unwrap().clone()
}

/// The page tells how long the pill has to be for what it shows.
#[tauri::command]
fn fit(app: AppHandle, length: u32) {
    app.state::<Shared>().pill_length.store(length.clamp(44, 300), Relaxed);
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
    let (place, on) = load_place(&app).unwrap_or((Place::default(), (0, 0)));
    let mut isl = Island::new(place, win::screen_at(on.0, on.1), Instant::now());
    let mut home = on;
    let mut refreshed = Instant::now();
    let mut hide_at: Option<Instant> = None;
    let mut sent = Value::Null;
    let mut shown_at = (f64::NAN, f64::NAN);

    loop {
        if isl.moving() {
            win::next_frame();
        } else {
            std::thread::sleep(Duration::from_millis(if isl.view == View::Open { 16 } else { 33 }));
        }
        let now = Instant::now();
        let (x, y) = win::cursor();
        let here = win::screen_at(x, y);
        let data = shared.feed.latest();
        isl.length = shared.pill_length.load(Relaxed) as f64;
        if shared.reset.swap(false, Relaxed) {
            home = (0, 0);
            isl.move_to(Place::default(), win::screen_at(0, 0));
            save_place(&app, &isl);
        }
        // Screens come and go, change size or are not ready yet right after signing in.
        if isl.view == View::Open {
            home = isl.screen.middle();
        } else {
            let screen = win::screen_at(home.0, home.1);
            if screen != isl.screen {
                isl.move_to(isl.place, screen);
            }
        }
        if now - refreshed >= REFRESH_EVERY {
            refreshed = now;
            shared.feed.refresh();
        }
        let here_covered = win::fullscreen(&here, hwnd);
        let dropped = isl.step(now, &Input {
            cursor: (x as f64, y as f64),
            here,
            here_covered,
            home_covered: win::fullscreen(&isl.screen, hwnd),
            button: win::button_down(),
            on_island: win::hits(hwnd, x, y),
            toggled: win::hotkey_pressed() | win::signalled(toggle.0),
        });
        if dropped {
            save_place(&app, &isl);
        }

        if isl.view != View::Hidden && isl.center != shown_at {
            shown_at = isl.center;
            win::show(hwnd, isl.center, WINDOW, isl.screen.scale);
        }
        let next = payload(&isl, &data);
        if next != sent {
            if next["view"] != sent["view"] {
                if isl.view == View::Hidden {
                    hide_at = Some(now + HIDE_ANIMATION);
                } else {
                    if isl.view == View::Open {
                        shared.feed.refresh();
                    }
                    hide_at = None;
                    win::show(hwnd, isl.center, WINDOW, isl.screen.scale);
                }
                // Clicks pass through unless the panel is open.
                win::click_through(hwnd, isl.view != View::Open);
            }
            *shared.payload.lock().unwrap() = next.clone();
            let _ = app.emit("view", &next);
            sent = next;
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

    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![state, backdrop, fit])
        .setup(move |app| {
            let config = app.path().app_config_dir().ok().map(|d| d.join("config.json"));
            app.manage(Shared {
                feed: Feed::start(config),
                reset: AtomicBool::new(false),
                pill_length: AtomicU32::new(120),
                payload: Mutex::new(Value::Null),
            });
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title("Glancery")
                .inner_size(WINDOW.0, WINDOW.1)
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

            let reset = MenuItem::with_id(app, "reset", "回到屏幕顶部中间", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&reset, &quit])?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().expect("bundled icon").clone())
                .tooltip("Glancery")
                .menu(&menu)
                .on_menu_event(move |app, e| match e.id().as_ref() {
                    "reset" => app.state::<Shared>().reset.store(true, Relaxed),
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
