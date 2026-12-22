//! Runs `glancery feed` in the background and keeps its latest line.
use serde_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const RETRY: Duration = Duration::from_secs(10);

#[derive(Clone, Default)]
pub struct Feed {
    /// None while the feed is not running.
    latest: Arc<Mutex<Option<Value>>>,
    input: Arc<Mutex<Option<ChildStdin>>>,
}

/// `{"feed": ["C:/path/python.exe", "-m", "glancery", "feed"]}` overrides the command.
fn command(config: &Option<PathBuf>) -> Vec<String> {
    let read = || -> Option<Vec<String>> {
        let v: Value = serde_json::from_slice(&std::fs::read(config.as_ref()?).ok()?).ok()?;
        v["feed"].as_array()?.iter().map(|a| a.as_str().map(String::from)).collect()
    };
    read().filter(|c| !c.is_empty()).unwrap_or_else(|| vec!["glancery".into(), "feed".into()])
}

impl Feed {
    pub fn start(config: Option<PathBuf>) -> Feed {
        let feed = Feed::default();
        let own = feed.clone();
        let mut first = true;
        std::thread::spawn(move || loop {
            own.run(&command(&config), first);
            first = false;
            *own.latest.lock().unwrap() = None;
            *own.input.lock().unwrap() = None;
            std::thread::sleep(RETRY);
        });
        feed
    }

    fn run(&self, command: &[String], first: bool) {
        let child = Command::new(&command[0])
            .args(&command[1..])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .spawn();
        let mut child = match child {
            Ok(child) => child,
            Err(e) => return eprintln!("could not start {}: {e}", command[0]),
        };
        *self.input.lock().unwrap() = child.stdin.take();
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

    /// Ask for fresh quotas; the feed ignores this while they are recent.
    pub fn refresh(&self) {
        if let Some(input) = self.input.lock().unwrap().as_mut() {
            let _ = input.write_all(b"refresh\n").and_then(|_| input.flush());
        }
    }
}
