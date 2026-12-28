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
fn quiet(command: &[String], hidden: &[&str], claude_quota: bool) -> Command {
    let mut quiet = Command::new(&command[0]);
    quiet.args(&command[1..]).env("BOBU_HIDDEN", hidden.join(" "))
        .env("BOBU_CLAUDE_QUOTA", if claude_quota { "1" } else { "0" }).creation_flags(CREATE_NO_WINDOW);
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

/// Keep the feed's interpreter and any required --config argument.
fn diagnostic(config: &Option<PathBuf>, action: &str, hidden: &[&str], claude_quota: bool) -> Result<Command, &'static str> {
    let mut args = command(config).ok_or("The command of the feed is invalid.")?;
    let name = args.iter_mut().skip(1).find(|a| *a == "feed").ok_or("The feed has a command of its own.")?;
    *name = action.into();
    let mut cmd = quiet(&args, hidden, claude_quota);
    cmd.stdin(Stdio::null());
    Ok(cmd)
}

pub fn claude_check(config: &Option<PathBuf>, hidden: &[&str], claude_quota: bool) -> Option<Value> {
    let out = diagnostic(config, "claude-check", hidden, claude_quota).ok()?.output().ok()?;
    if !out.status.success() {
        return None;
    }
    serde_json::from_slice(&out.stdout).ok()
}

pub fn doctor(config: &Option<PathBuf>, hidden: &[&str], claude_quota: bool) -> String {
    let mut cmd = match diagnostic(config, "doctor", hidden, claude_quota) {
        Ok(cmd) => cmd,
        Err(reason) => return reason.into(),
    };
    match cmd.output() {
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
        // A change made during startup must reach the new feed.
        let mut input = self.input.lock().unwrap();
        let settings = self.settings.lock().unwrap().clone();
        let child = quiet(command, &settings.hidden, settings.claude_quota)
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn();
        let mut child = match child {
            Ok(child) => child,
            Err(e) => return note(&format!("could not start the feed: {e}")),
        };
        *input = child.stdin.take();
        drop(input);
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

    pub fn claude_quota_changed(&self) {
        let enabled = self.settings.lock().unwrap().claude_quota;
        self.tell(if enabled { "claude-quota on\nrefresh\n" } else { "claude-quota off\n" });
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
    fn claude_check_uses_the_feed_config_or_stays_off() {
        let path = PathBuf::from(format!(".tmp-check-{}.json", std::process::id()));
        let config = Some(path.clone());
        for bad in ["{", r#"{"feed":["tool"]}"#, r#"{"feed":[]}"#] {
            fs::write(&path, bad).unwrap();
            assert_eq!(claude_check(&config, &[], false), None);
        }
        fs::write(&path, r#"{"feed":["python","-m","bobu","feed","--config","quota.json"]}"#).unwrap();
        for (enabled, flag) in [(false, "0"), (true, "1")] {
            let cmd = diagnostic(&config, "claude-check", &["grok"], enabled).unwrap();
            assert_eq!(cmd.get_program(), "python");
            assert_eq!(cmd.get_args().collect::<Vec<_>>(), ["-m", "bobu", "claude-check", "--config", "quota.json"]);
            let env: std::collections::HashMap<_, _> = cmd.get_envs().collect();
            assert_eq!(env[std::ffi::OsStr::new("BOBU_CLAUDE_QUOTA")].unwrap(), flag);
            assert_eq!(env[std::ffi::OsStr::new("BOBU_HIDDEN")].unwrap(), "grok");
        }
        fs::remove_file(path).unwrap();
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
