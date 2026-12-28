//! Bobu desktop island (Windows only).
//! Rest the cursor on the pill or press the shortcut to open it; drag the pill or the panel anywhere.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod feed;
mod island;
mod log;
mod settings;
mod sound;
mod win;

use feed::{drop_titles, Feed};
use island::{Edge, Input, Island, Place, View, WINDOW};
use serde_json::{json, Value};
use settings::{Settings, AGENTS, CHOICES};
use sound::Sounds;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering::Relaxed};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::image::Image;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::tray::TrayIconBuilder;
use tauri::{include_image, AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder, Wry};

/// Of the entry in the list of programs that start with Windows.
const NAME: &str = "Bobu";
const HOME: &str = "https://github.com/tinqiao-oss/bobu";
const ERRORS: &str = "errors.txt";
const HIDE_ANIMATION: Duration = Duration::from_millis(600);
/// The pill always shows quotas, so they are asked for now and then without being opened.
const REFRESH_EVERY: Duration = Duration::from_secs(30 * 60);
/// How often to look whether the taskbar went from dark to light.
const LOOK_EVERY: Duration = Duration::from_secs(5);
/// How often to ask again for a shortcut that another program has.
const SHORTCUT_EVERY: Duration = Duration::from_secs(10);

struct Shared {
    feed: Feed,
    settings: Arc<Mutex<Settings>>,
    confirming_claude: AtomicBool,
    reset: AtomicBool,
    /// Its menu is open over the panel.
    menu: AtomicBool,
    /// How long and how thick the pill is.
    pill: [AtomicU32; 2],
    /// The page has something to tell.
    busy: AtomicBool,
    /// Last payload sent to the page, for when it loads later than the first event.
    payload: Mutex<Value>,
}

/// `taken` is the shortcut if another program has it.
fn payload(isl: &Island, data: &Option<Value>, settings: &Settings, taken: Option<&str>) -> Value {
    let view = match isl.view {
        View::Hidden => "hidden",
        View::Pill => "pill",
        View::Open => "open",
    };
    // Screen bounds in window coordinates: nothing may be drawn on a neighbouring screen.
    // At its own edge it slides behind the taskbar.
    let (mut a, work, s) = (isl.screen.area, isl.screen.work, isl.screen.scale);
    match isl.place.edge {
        Edge::Top => a.top = work.top,
        Edge::Bottom => a.bottom = work.bottom,
        Edge::Left => a.left = work.left,
        Edge::Right => a.right = work.right,
        Edge::Free => {}
    }
    let x = |v: f64| (v - isl.center.0) / s + WINDOW.0 / 2.0;
    let y = |v: f64| (v - isl.center.1) / s + WINDOW.1 / 2.0;
    json!({
        "view": view,
        "edge": isl.place.edge.name(),
        "pill": isl.place.pill(isl.pill),
        "panel": isl.panel,
        "dragging": isl.dragging(),
        "bounds": (!isl.moving()).then(|| [x(a.left), y(a.top), x(a.right), y(a.bottom)]),
        "data": data,
        "lang": if settings.chinese { "zh" } else { "en" },
        "look": settings.look(),
        "theme": settings.theme(),
        "hidden": settings.hidden,
        "claude_quota": settings.claude_quota,
        "taken": taken,
    })
}

fn file(app: &AppHandle, name: &str) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join(name))
}

fn load(app: &AppHandle, name: &str) -> Option<Value> {
    serde_json::from_slice(&std::fs::read(file(app, name)?).ok()?).ok()
}

fn save(app: &AppHandle, name: &str, v: &Value) {
    let Some(file) = file(app, name) else { return };
    let done = std::fs::create_dir_all(file.parent().unwrap()).and_then(|_| std::fs::write(&file, v.to_string()));
    if let Err(e) = done {
        log::note(&format!("could not save {name}: {e}"));
    }
}

/// The saved place and a point on the screen it belongs to.
fn load_place(app: &AppHandle) -> Option<(Place, (i32, i32))> {
    let v = load(app, "place.json")?;
    let edge = Edge::ALL.iter().find(|e| v["edge"] == e.1)?.0;
    let part = |k: &str| v[k].as_f64().filter(|n| (0.0..=1.0).contains(n));
    let on = (v["screen"][0].as_i64()? as i32, v["screen"][1].as_i64()? as i32);
    Some((Place { edge, x: part("x")?, y: part("y")? }, on))
}

fn save_place(app: &AppHandle, isl: &Island) {
    let on = isl.screen.middle();
    save(app, "place.json", &json!({"edge": isl.place.edge.name(), "x": isl.place.x, "y": isl.place.y, "screen": on}));
}

/// The icon for the tray, white on a dark taskbar and black on a light one.
fn tray_icon(light: bool) -> Image<'static> {
    let [white, black] = match win::tray_icon_size() {
        ..=16 => [include_image!("icons/tray-white-16.png"), include_image!("icons/tray-black-16.png")],
        17..=20 => [include_image!("icons/tray-white-20.png"), include_image!("icons/tray-black-20.png")],
        21..=24 => [include_image!("icons/tray-white-24.png"), include_image!("icons/tray-black-24.png")],
        _ => [include_image!("icons/tray-white-32.png"), include_image!("icons/tray-black-32.png")],
    };
    if light { black } else { white }
}

/// The menu of the tray icon and of the open panel. Every change builds it anew.
fn menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let settings = app.state::<Shared>().settings.lock().unwrap().clone();
    let l = settings.chinese as usize;
    let check = |id: &str, text: [&str; 2], on: bool| CheckMenuItem::with_id(app, id, text[l], true, on, None::<&str>);
    let plain = |id: &str, text: [&str; 2]| MenuItem::with_id(app, id, text[l], true, None::<&str>);
    let line = || PredefinedMenuItem::separator(app);
    // What can be chosen for each of these, one under the other.
    let pick = |title: [&str; 2], keys: &[&str]| {
        let sub = Submenu::new(app, title[l], true)?;
        for (i, c) in CHOICES.iter().enumerate().filter(|(_, c)| keys.contains(&c.key)) {
            if c.key != keys[0] {
                sub.append(&line()?)?;
            }
            for (n, (value, text)) in c.options.iter().enumerate() {
                let item = check(&format!("{}:{value}", c.key), *text, n == settings.picked[i])?;
                // The notch is black in every theme.
                item.set_enabled(c.key != "theme" || settings.look() != "notch")?;
                sub.append(&item)?;
            }
        }
        tauri::Result::Ok(sub)
    };

    // What has a tick here is shown.
    let show = Submenu::new(app, ["Show", "显示"][l], true)?;
    for (id, name) in AGENTS {
        show.append(&check(&format!("agent:{id}"), [name; 2], !settings.hidden.contains(&id))?)?;
    }
    show.append(&line()?)?;
    show.append(&check("untitled", ["Task titles", "任务标题"], !settings.untitled)?)?;
    let idle = !settings.only_when_busy();
    show.append(&check(if idle { "show:busy" } else { "show:always" }, ["Also when idle", "空闲时也显示"], idle)?)?;

    let more = Submenu::with_items(app, ["More", "更多"][l], true, &[
        &check("start", ["Start with Windows", "开机启动"], win::starts_with_windows(NAME))?,
        &plain("reset", ["Move to top", "回到顶部"])?,
        &plain("language", ["中文", "English"])?,
        &line()?,
        &plain("update", ["Check for updates", "检查更新"])?,
        &plain("report", ["Report a problem", "反馈问题"])?,
        &MenuItem::new(app, concat!("Bobu ", env!("CARGO_PKG_VERSION")), false, None::<&str>)?,
    ])?;
    Menu::with_items(app, &[
        &pick(["Appearance", "外观"], &["look", "theme", "size"])?,
        &show,
        &pick(["Sounds", "提示音"], &["sound"])?,
        &pick(["Shortcut", "快捷键"], &["shortcut"])?,
        // The panel sends people here, so it must not be further down.
        &check("claude_quota", ["Claude quota", "Claude 额度"], settings.claude_quota)?,
        &line()?,
        &more,
        &plain("quit", ["Quit", "退出"])?,
    ])
}

/// Write down what helps with a bug report and open it, so that the user sees all of it before sending it.
fn report(app: &AppHandle) {
    let shared = app.state::<Shared>();
    let settings = shared.settings.lock().unwrap().clone();
    let shown = shared.payload.lock().unwrap().clone();
    let intro = ["Please add this to your report. It should hold no titles, folders or names; have a look before you send it.",
                 "反馈问题时请附上这些内容。里面不应该有任务标题、文件夹或名字，发送前请先看一眼。"][settings.chinese as usize];
    let errors = file(app, ERRORS).map(|f| log::last(&f, 40)).unwrap_or_default().join("\n");
    let text = format!(
        "{intro}\n{HOME}/issues/new\n\nBobu {}, WebView2 {}\nsettings {}\nedge {}, pill {}, taken {}\n{:?}\n\n{}\n\n{}\n",
        env!("CARGO_PKG_VERSION"), tauri::webview_version().unwrap_or_else(|e| e.to_string()), settings.write(), shown["edge"], shown["pill"],
        shown["taken"], win::screen_at(0, 0, settings.size()),
        feed::doctor(&file(app, "config.json"), &settings.hidden, settings.claude_quota),
        if errors.is_empty() { "No errors." } else { &errors },
    );
    let home = std::env::var("USERPROFILE").unwrap_or_default();
    let Some(file) = file(app, "report.txt") else { return };
    // Older editors take a file without this mark for something else than UTF-8.
    match std::fs::create_dir_all(file.parent().unwrap())
        .and_then(|_| std::fs::write(&file, format!("\u{feff}{}", log::anonymous(&text, &home).replace('\n', "\r\n")))) {
        Ok(()) => win::open(&file.to_string_lossy()),
        Err(e) => log::note(&format!("could not save the report: {e}")),
    }
}

/// Only fixed phrases reach the dialog, even with a custom feed.
fn claude_warning(check: &Value, chinese: bool) -> Option<String> {
    let l = chinese as usize;
    let command = match check["command"].as_str()? {
        "config" => ["Custom command in config.json", "使用 config.json 中的自定义命令"],
        "default" => ["Default lookup found claude", "按默认方式找到了 claude"],
        "missing" => ["claude was not found", "没有找到 claude"],
        _ => return None,
    }[l];
    let proxy = match check["proxy"].as_str()? {
        "http" => ["HTTP/HTTPS proxy detected", "检测到 HTTP/HTTPS 代理"],
        "socks" => ["SOCKS proxy detected (unsupported by Claude Code)", "检测到 SOCKS 代理（Claude Code 不支持）"],
        "none" => ["No proxy detected", "未检测到代理"],
        _ => return None,
    }[l];
    let bypass = if check["no_proxy_bypass"].as_bool()? {
        ["\nNO_PROXY may bypass the proxy for Anthropic.", "\nNO_PROXY 可能让访问 Anthropic 的请求绕过代理。"][l]
    } else {
        ""
    };
    Some(if chinese {
        format!("Bobu 会在后台运行 Claude Code 查询额度，期间可能会连接 Anthropic。\n\
                 只在终端里设置的代理和 Windows 系统代理通常不起作用。Bobu 无法验证实际出口 IP。\n\n\
                 命令来源：{command}\n继承的环境变量：{proxy}{bypass}\n\
                 更改 Windows 环境变量后，请重启 Bobu 使其生效。\n\n开启 Claude 额度查询吗？")
    } else {
        format!("Bobu will run Claude Code in the background to check quota. It may contact Anthropic.\n\
                 Terminal-only proxies and the Windows system proxy usually don't apply. Bobu can't verify your actual exit IP.\n\n\
                 Command: {command}\nInherited environment: {proxy}{bypass}\n\
                 Restart Bobu after changing Windows environment variables.\n\nEnable Claude quota checks?")
    })
}

fn set_claude_quota(app: &AppHandle, enabled: bool) {
    let shared = app.state::<Shared>();
    let mut settings = shared.settings.lock().unwrap();
    settings.claude_quota = enabled;
    save(app, "settings.json", &settings.write());
    drop(settings);
    shared.feed.claude_quota_changed();
    renew_menu(app);
}

fn confirm_claude(app: &AppHandle) {
    struct Reset<'a>(&'a AtomicBool);
    impl Drop for Reset<'_> {
        fn drop(&mut self) {
            self.0.store(false, Relaxed);
        }
    }

    let shared = app.state::<Shared>();
    let _reset = Reset(&shared.confirming_claude);
    let settings = shared.settings.lock().unwrap().clone();
    let l = settings.chinese as usize;
    let title = ["Bobu — Claude quota", "Bobu — 查询 Claude 额度"][l];
    let check = || feed::claude_check(&file(app, "config.json"), &settings.hidden, settings.claude_quota).unwrap_or_default();
    let result = check();
    if result["command"] == "disabled" {
        win::alert(title, ["Claude quota is disabled by \"claude\": null in config.json. Edit the file first.",
                           "config.json 中的 \"claude\": null 已禁用 Claude 额度查询。请先修改配置文件。"][l], false);
        return;
    }
    if let Some(text) = claude_warning(&result, settings.chinese) {
        if !win::confirm_warning(title, &text) {
            return;
        }
        // The file may have changed while the dialog was open.
        if check() == result {
            return set_claude_quota(app, true);
        }
    }
    win::alert(title, ["config.json is invalid, unreadable or has changed. Claude quota checks remain off.",
                       "config.json 无效、无法读取或已更改。Claude 额度查询仍然关闭。"][l], true);
}

fn chosen(app: &AppHandle, id: &str) {
    let shared = app.state::<Shared>();
    match id {
        "claude_quota" => {
            if shared.settings.lock().unwrap().claude_quota {
                return set_claude_quota(app, false);
            }
            let pending = shared.confirming_claude.swap(true, Relaxed);
            renew_menu(app);
            if pending {
                return;
            }
            let app = app.clone();
            if std::thread::Builder::new().spawn(move || confirm_claude(&app)).is_err() {
                shared.confirming_claude.store(false, Relaxed);
                log::note("could not start Claude quota confirmation");
            }
            return;
        }
        "start" => {
            if !win::start_with_windows(NAME, !win::starts_with_windows(NAME)) {
                log::note("could not change the start with Windows");
            }
        }
        "reset" => shared.reset.store(true, Relaxed),
        // Bobu itself asks nobody. The page compares what follows the #, which stays in the browser.
        "update" => win::open(concat!("https://bobu.tools/#", env!("CARGO_PKG_VERSION"))),
        "report" => {
            let app = app.clone();
            std::thread::spawn(move || report(&app));
        }
        "quit" => app.exit(0),
        _ => {
            let mut settings = shared.settings.lock().unwrap();
            settings.change(id);
            save(app, "settings.json", &settings.write());
            drop(settings);
            if id.starts_with("agent:") {
                shared.feed.agents_changed();
            }
        }
    }
    renew_menu(app);
}

fn renew_menu(app: &AppHandle) {
    let done = menu(app).and_then(|m| app.tray_by_id("main").map_or(Ok(()), |tray| tray.set_menu(Some(m))));
    if let Err(e) = done {
        log::note(&format!("could not renew the menu: {e}"));
    }
}

#[tauri::command]
fn state(app: AppHandle) -> Value {
    app.state::<Shared>().payload.lock().unwrap().clone()
}

/// The page tells how large the pill has to be for what it shows, and whether that is anything but quotas.
#[tauri::command]
fn fit(app: AppHandle, length: u32, thick: u32, busy: bool) {
    let shared = app.state::<Shared>();
    shared.pill[0].store(length, Relaxed);
    shared.pill[1].store(thick, Relaxed);
    shared.busy.store(busy, Relaxed);
}

/// Show the menu at the cursor and wait until it is closed.
#[tauri::command(async)]
fn open_menu(app: AppHandle) {
    let shared = app.state::<Shared>();
    let Some(window) = app.get_webview_window("main") else { return };
    let (Ok(own), Ok(menu)) = (window.hwnd().map(|h| win::Handle(h.0 as _)), menu(&app)) else { return };
    // The menu needs the keyboard, or a click elsewhere would not close it.
    let before = win::in_front();
    shared.menu.store(true, Relaxed);
    let _ = window.popup_menu(&menu);
    shared.menu.store(false, Relaxed);
    win::bring_back(before, own.0);
}

fn run_loop(app: AppHandle, hwnd: win::Handle, toggle: win::Handle) {
    let hwnd = hwnd.0;
    let shared = app.state::<Shared>();
    let mut settings = shared.settings.lock().unwrap().clone();
    let mut taken = !win::set_shortcut(settings.shortcut());
    let mut asked = Instant::now();
    let (place, on) = load_place(&app).unwrap_or((Place::default(), (0, 0)));
    let mut isl = Island::new(place, win::screen_at(on.0, on.1, settings.size()), Instant::now());
    let mut home = on;
    let mut refreshed = Instant::now();
    let (mut looked, mut light_taskbar) = (Instant::now(), win::light_taskbar());
    let mut hide_at: Option<Instant> = None;
    let mut sent = Value::Null;
    let mut shown_at = ((f64::NAN, f64::NAN), 0.0);
    let mut through = true;
    let mut zoom = 1.0;
    let mut sounds = Sounds::default();
    let quit = win::quit_event();

    loop {
        if isl.moving() || isl.pressed() {
            win::next_frame();
        } else {
            std::thread::sleep(Duration::from_millis(if isl.view == View::Open || !through { 16 } else { 33 }));
        }
        if win::signalled(quit.0) {
            return app.exit(0);
        }
        let now = Instant::now();
        let before = std::mem::replace(&mut settings, shared.settings.lock().unwrap().clone());
        if settings.shortcut() != before.shortcut() || taken && now - asked >= SHORTCUT_EVERY {
            asked = now;
            taken = !win::set_shortcut(settings.shortcut());
        }
        let size = settings.size();
        let (x, y) = win::cursor();
        let here = win::screen_at(x, y, size);
        let mut data = shared.feed.latest();
        if settings.untitled {
            data.as_mut().and_then(|d| d.get_mut("rows")).map(drop_titles);
        }
        let due = data.as_ref().and_then(|d| sounds.step(now, d, &settings.hidden));
        if let Some(sound) = due.filter(|s| settings.plays(*s) && !win::fullscreen_in_front(hwnd)) {
            win::play(sound.wav());
        }
        isl.pill = (shared.pill[0].load(Relaxed) as f64, shared.pill[1].load(Relaxed) as f64);
        if shared.reset.swap(false, Relaxed) {
            home = (0, 0);
            isl.move_to(Place::default(), win::screen_at(0, 0, size));
            save_place(&app, &isl);
        }
        // Screens come and go, change size or are not ready yet right after signing in.
        if isl.view == View::Open || isl.moving() {
            home = isl.screen.middle();
        }
        if !isl.moving() {
            let screen = win::screen_at(home.0, home.1, size);
            if screen != isl.screen {
                isl.move_to(isl.place, screen);
            }
        }
        if now - looked >= LOOK_EVERY {
            looked = now;
            let light = win::light_taskbar();
            if std::mem::replace(&mut light_taskbar, light) != light {
                if let Some(Err(e)) = app.tray_by_id("main").map(|tray| tray.set_icon(Some(tray_icon(light)))) {
                    log::note(&format!("could not change the tray icon: {e}"));
                }
            }
        }
        if now - refreshed >= REFRESH_EVERY {
            refreshed = now;
            shared.feed.refresh();
        }
        let (left, right) = win::buttons();
        let dropped = isl.step(now, &Input {
            cursor: (x as f64, y as f64),
            here,
            home_covered: win::fullscreen(&isl.screen, hwnd),
            idle: settings.only_when_busy() && !shared.busy.load(Relaxed),
            button: left || right,
            left_button: left,
            menu: shared.menu.load(Relaxed),
            on_island: win::hits(hwnd, x, y),
            toggled: win::shortcut_pressed() | win::signalled(toggle.0),
        });
        if dropped {
            save_place(&app, &isl);
        }

        if isl.view != View::Hidden && (isl.center, isl.screen.scale) != shown_at {
            shown_at = (isl.center, isl.screen.scale);
            win::show(hwnd, isl.center, WINDOW, isl.screen.scale);
        }
        let needed = isl.screen.scale / win::scale_of(hwnd);
        if needed != zoom {
            zoom = needed;
            let _ = app.get_webview_window("main").map(|w| w.set_zoom(zoom));
        }
        let next = payload(&isl, &data, &settings, settings.shortcut().filter(|_| taken));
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
            }
            *shared.payload.lock().unwrap() = next.clone();
            let _ = app.emit("view", &next);
            sent = next;
        }
        // Clicks pass through everywhere but on the island.
        let wanted = !isl.takes((x as f64, y as f64), left || right);
        if wanted != through {
            through = wanted;
            win::click_through(hwnd, through);
        }
        if hide_at.is_some_and(|t| now >= t) {
            hide_at = None;
            win::hide(hwnd);
        }
    }
}

fn main() {
    // For the installer, which cannot replace a running program.
    if std::env::args().nth(1).as_deref() == Some("--quit") {
        return win::quit_running();
    }
    // A second start opens the running one and exits.
    let Some(toggle) = win::single_instance() else { return };

    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![state, fit, open_menu])
        .setup(move |app| {
            log::start(file(app.handle(), ERRORS));
            let saved = load(app.handle(), "settings.json").unwrap_or_default();
            let settings = Arc::new(Mutex::new(Settings::read(&saved, win::speaks_chinese())));
            app.manage(Shared {
                feed: Feed::start(file(app.handle(), "config.json"), settings.clone()),
                settings,
                confirming_claude: AtomicBool::new(false),
                reset: AtomicBool::new(false),
                menu: AtomicBool::new(false),
                pill: [AtomicU32::new(120), AtomicU32::new(44)],
                busy: AtomicBool::new(false),
                payload: Mutex::new(Value::Null),
            });
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title("Bobu")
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
                // Drawing this little page without the graphics card saves its own process, about 65 MB, and no
                // processor time. Setting these replaces the defaults of wry, so its first part is theirs.
                .additional_browser_args("--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --disable-gpu")
                .build()?;
            let hwnd = win::Handle(window.hwnd()?.0 as _);
            win::prepare(hwnd.0);

            TrayIconBuilder::with_id("main")
                .icon(tray_icon(win::light_taskbar()))
                .tooltip(concat!("Bobu ", env!("CARGO_PKG_VERSION")))
                .menu(&menu(app.handle())?)
                .on_menu_event(|app, e| chosen(app, e.id().as_ref()))
                .build(app)?;

            let handle = app.handle().clone();
            std::thread::spawn(move || run_loop(handle, hwnd, toggle));
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("failed to start Bobu");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn claude_confirmation_uses_only_known_phrases() {
        for chinese in [false, true] {
            let l = chinese as usize;
            for (command, source) in [("config", ["Custom command", "自定义命令"]),
                                      ("default", ["Default lookup", "默认方式"]), ("missing", ["not found", "没有找到"])] {
                for (proxy, kind) in [("none", ["No proxy", "未检测到代理"]), ("http", ["HTTP/HTTPS"; 2]),
                                      ("socks", ["unsupported", "不支持"])] {
                    for bypass in [true, false] {
                        let check = json!({"command": command, "proxy": proxy, "no_proxy_bypass": bypass,
                                           "extra": "https://user:secret@proxy C:/private"});
                        let text = claude_warning(&check, chinese).unwrap();
                        for part in [source[l], kind[l], "Anthropic", "Windows", "IP", ["Restart", "重启"][l]] {
                            assert!(text.contains(part), "{text}");
                        }
                        assert_eq!(text.contains("NO_PROXY"), bypass);
                        assert!(text.ends_with(["Enable Claude quota checks?", "开启 Claude 额度查询吗？"][l]));
                        for private in ["://", "user", "secret", "private"] {
                            assert!(!text.contains(private));
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn no_confirmation_for_disabled_or_invalid_checks() {
        for command in ["disabled", "invalid", "unknown", "https://user:secret@proxy"] {
            let check = json!({"command": command, "proxy": "none", "no_proxy_bypass": false});
            assert_eq!(claude_warning(&check, false), None);
        }
        for bad in [Value::Null, json!({"command": "config", "proxy": "none"}),
                    json!({"command": "default", "proxy": "secret", "no_proxy_bypass": false})] {
            assert_eq!(claude_warning(&bad, true), None);
        }
    }
}
