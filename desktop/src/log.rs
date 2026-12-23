//! What went wrong lately, for bug reports. Nothing else is written down.
use crate::win;
use std::io::Write;
use std::path::PathBuf;
use std::sync::Mutex;

const KEEP: usize = 100;
const LONGEST: usize = 500;

struct Log {
    file: Option<PathBuf>,
    /// The last entry, which is not repeated.
    last: String,
}

static LOG: Mutex<Log> = Mutex::new(Log { file: None, last: String::new() });

pub fn start(file: Option<PathBuf>) {
    LOG.lock().unwrap().file = file;
    std::panic::set_hook(Box::new(|info| note(&format!("panic: {info}"))));
}

pub fn note(text: &str) {
    // Not eprintln, which panics itself if nobody listens any more.
    let _ = writeln!(std::io::stderr(), "{text}");
    // Never waits: a panic may come from in here.
    if let Ok(mut log) = LOG.try_lock() {
        log.add(text);
    }
}

impl Log {
    fn add(&mut self, text: &str) {
        let text: String = text.chars().take(LONGEST).collect();
        let (Some(file), false) = (&self.file, self.last == text) else { return };
        let mut lines = last(file, KEEP - 1);
        lines.push(format!("{} {}", win::time(), text.replace('\n', " ")));
        let _ = std::fs::create_dir_all(file.parent().unwrap()).and_then(|_| std::fs::write(file, lines.join("\n") + "\n"));
        self.last = text;
    }
}

pub fn last(file: &PathBuf, n: usize) -> Vec<String> {
    let text = std::fs::read(file).unwrap_or_default();
    let lines: Vec<_> = String::from_utf8_lossy(&text).lines().map(String::from).collect();
    lines[lines.len().saturating_sub(n)..].to_vec()
}

/// Without the folder of the user, whose name is often a person's. Python writes backslashes twice.
pub fn anonymous(text: &str, home: &str) -> String {
    let mut text = text.to_string();
    for home in [home.replace('\\', "\\\\"), home.replace('\\', "/"), home.to_string()] {
        if !home.is_empty() {
            text = text.replace(&home, "~");
        }
    }
    text
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_keeps_the_last_lines_and_no_repetitions() {
        let dir = PathBuf::from(format!(".tmp-log-{}", std::process::id()));
        let file = dir.join("errors.txt");
        let mut log = Log { file: Some(file.clone()), last: String::new() };
        for i in 0..KEEP + 5 {
            log.add(&format!("error {i}\nmore"));
            log.add(&format!("error {i}\nmore"));
        }
        let lines = last(&file, 1000);
        std::fs::remove_dir_all(dir).unwrap();
        assert_eq!(lines.len(), KEEP);
        assert!(lines[0].ends_with("Z error 5 more") && lines[KEEP - 1].ends_with(&format!("error {} more", KEEP + 4)), "{lines:?}");
    }

    #[test]
    fn it_does_not_name_the_user() {
        let text = r#"C:\Users\Jo Doe\x 'C:\\Users\\Jo Doe\\y' C:/Users/Jo Doe/z"#;
        assert_eq!(anonymous(text, r"C:\Users\Jo Doe"), r#"~\x '~\\y' ~/z"#);
        assert_eq!(anonymous(text, ""), text);
    }
}
