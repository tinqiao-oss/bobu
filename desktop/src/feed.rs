//! Runs `bobu feed` in the background and keeps its latest line.
use crate::log::note;
use crate::settings::Settings;
use serde_json::Value;
use std::io::{BufRead, BufReader, ErrorKind, Write};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const RETRY: Duration = Duration::from_secs(10);

#[derive(Clone)]
pub struct Feed {
    /// None while the feed is not running.
    latest: Arc<Mutex<Option<Value>>>,
    input: Arc<Mutex<Option<ChildStdin>>>,
    settings: Arc<Mutex<Settings>>,
}

/// The installer puts a Python runtime next to the program; otherwise `bobu` has to be on PATH.
fn standard() -> Vec<String> {
    let bundled = std::env::current_exe().ok().and_then(|exe| Some(exe.parent()?.join("runtime").join("python.exe")));
    match bundled.filter(|p| p.is_file()).and_then(|p| p.into_os_string().into_string().ok()) {
        Some(python) => vec![python, "-m".into(), "bobu".into(), "feed".into()],
        None => vec!["bobu".into(), "feed".into()],
    }
}

/// Without a window, and not to read the hidden agents, not even at the start.
fn quiet(command: &[String], hidden: &[&str]) -> Command {
    let mut quiet = Command::new(&command[0]);
    quiet.args(&command[1..]).env("BOBU_HIDDEN", hidden.join(" ")).creation_flags(CREATE_NO_WINDOW);
    quiet
}

/// `{"feed": ["C:/path/python.exe", "-m", "bobu", "feed"]}` overrides the command.
fn command(config: &Option<PathBuf>) -> Option<Vec<String>> {
    let default = || Some(standard());
    let Some(path) = config else { return default() };
    let bytes = match std::fs::read(path) {
        Ok(bytes) => bytes,
        Err(e) if e.kind() == ErrorKind::NotFound => return default(),
        Err(e) => {
            note(&format!("could not read the config file: {e}"));
            return None;
        }
    };
    // Windows PowerShell 5.1 starts its UTF-8 files with a byte order mark.
    let config: Value = match serde_json::from_slice(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes)) {
        Ok(value) => value,
        Err(e) => {
            note(&format!("invalid JSON in the config file: {e}"));
            return None;
        }
    };
    let args = || -> Option<Vec<String>> {
        config.get("feed")?.as_array()?.iter().map(|a| a.as_str().map(String::from)).collect()
    };
    let command = args().filter(|c| !c.is_empty() && c.iter().all(|s| !s.is_empty()));
    if command.is_none() {
        note("invalid config file: expected feed to be a non-empty array of non-empty strings");
    }
    command
}

/// What `bobu doctor` says, run the same way as the feed.
pub fn doctor(config: &Option<PathBuf>, hidden: &[&str]) -> String {
    let Some(mut command) = command(config) else { return "The command of the feed is invalid.".into() };
    let Some(action) = command.iter_mut().skip(1).find(|a| *a == "feed") else { return "The feed has a command of its own.".into() };
    *action = "doctor".into();
    match quiet(&command, hidden).stdin(Stdio::null()).output() {
        Ok(out) => String::from_utf8_lossy(if out.status.success() { &out.stdout } else { &out.stderr }).trim().replace('\r', ""),
        Err(e) => format!("It could not be started: {e}"),
    }
}

impl Feed {
    pub fn start(config: Option<PathBuf>, settings: Arc<Mutex<Settings>>) -> Feed {
        let feed = Feed { latest: Arc::default(), input: Arc::default(), settings };
        let own = feed.clone();
        let mut first = true;
        std::thread::spawn(move || loop {
            if let Some(args) = command(&config) {
                own.run(&args, first);
                first = false;
                *own.latest.lock().unwrap() = None;
                *own.input.lock().unwrap() = None;
            }
            std::thread::sleep(RETRY);
        });
        feed
    }

    fn run(&self, command: &[String], first: bool) {
        let hidden = self.settings.lock().unwrap().hidden.clone();
        let child = quiet(command, &hidden).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn();
        let mut child = match child {
            Ok(child) => child,
            Err(e) => return note(&format!("could not start the feed: {e}")),
        };
        *self.input.lock().unwrap() = child.stdin.take();
        let errors = BufReader::new(child.stderr.take().unwrap());
        std::thread::spawn(move || {
            for line in errors.split(b'\n').map_while(Result::ok) {
                note(&format!("feed: {}", String::from_utf8_lossy(&line).trim_end()));
            }
        });
        // A feed that keeps crashing must not keep asking the providers.
        if first {
            self.refresh();
        }
        for line in BufReader::new(child.stdout.take().unwrap()).lines() {
            let Ok(line) = line else { break };
            if let Ok(value) = serde_json::from_str(&line) {
                *self.latest.lock().unwrap() = Some(value);
            }
        }
        let _ = child.kill();
        let _ = child.wait();
    }

    pub fn latest(&self) -> Option<Value> {
        self.latest.lock().unwrap().clone()
    }

    /// Ask for fresh quotas of the agents that are shown; the feed ignores this while they are recent.
    pub fn refresh(&self) {
        self.tell("refresh\n");
    }

    /// Agents were switched on or off. One that is shown again may have an old quota.
    pub fn agents_changed(&self) {
        let hidden = self.settings.lock().unwrap().hidden.join(" ");
        self.tell(&format!("hide {hidden}\nrefresh\n"));
    }

    fn tell(&self, lines: &str) {
        if let Some(input) = self.input.lock().unwrap().as_mut() {
            let _ = input.write_all(lines.as_bytes()).and_then(|_| input.flush());
        }
    }
}

/// Take the titles out, those of subagents too. The page then never gets them.
pub fn drop_titles(rows: &mut Value) {
    for row in rows.as_array_mut().into_iter().flatten().filter_map(Value::as_object_mut) {
        row.remove("title");
        row.get_mut("subs").map(drop_titles);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn missing_config_uses_the_default() {
        let default = Some(vec!["bobu".into(), "feed".into()]);
        assert_eq!(command(&None), default);
        assert_eq!(command(&Some("target/missing-feed-config.json".into())), default);
    }

    #[test]
    fn titles_can_stay_away() {
        let mut data = serde_json::json!({"rows": [{"id": "a", "title": "secret", "subs": [{"title": "secret", "model": "M"}]}, 1, {"by": "GPT"}]});
        drop_titles(&mut data["rows"]);
        assert_eq!(data.to_string(), r#"{"rows":[{"id":"a","subs":[{"model":"M"}]},1,{"by":"GPT"}]}"#);
        drop_titles(&mut Value::Null);
    }

    #[test]
    fn only_a_valid_config_starts_a_feed() {
        let dir = PathBuf::from(format!(".tmp-feed-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path = dir.join("config.json");
        let config = Some(path.clone());
        assert_eq!(command(&Some(dir.clone())), None);
        for bad in ["{", "[]", "{}", r#"{"feed":"tool"}"#, r#"{"feed":[]}"#,
                    r#"{"feed":[""]}"#, r#"{"feed":["tool",""]}"#, r#"{"feed":["tool",1]}"#] {
            fs::write(&path, bad).unwrap();
            assert_eq!(command(&config), None, "{bad}");
        }
        fs::write(&path, r#"{"feed":["tool","feed","--config","settings.json"]}"#).unwrap();
        assert_eq!(command(&config).unwrap(), ["tool", "feed", "--config", "settings.json"]);
        fs::write(&path, "\u{feff}{\"feed\":[\"tool\"]}").unwrap();
        assert_eq!(command(&config).unwrap(), ["tool"]);
        fs::remove_file(path).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}
