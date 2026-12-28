//! What the menu can change. It is kept in settings.json.
use crate::island::GAP;
use crate::sound::Sound;
use serde_json::{json, Value};

/// In English and in Chinese.
pub type Text = [&'static str; 2];

pub struct Choice {
    pub key: &'static str,
    /// None for one that goes under the choice before it.
    pub title: Option<Text>,
    /// Each as it is written in the file and in the menu.
    pub options: &'static [(&'static str, Text)],
    usual: usize,
}

const LOOK: usize = 0;
pub const THEME: usize = 1;
const SIZE: usize = 2;
const SHOW: usize = 3;
const SOUND: usize = 4;
const SHORTCUT: usize = 5;
pub const CHOICES: [Choice; 6] = [
    Choice {
        key: "look",
        title: Some(["Style", "画面风格"]),
        options: &[("plain", ["Plain", "简洁"]), ("dial", ["Dial", "仪表"]), ("notch", ["Notch", "刘海"]), ("discs", ["Discs", "圆片"])],
        usual: 0,
    },
    Choice {
        key: "theme",
        title: None,
        options: &[("auto", ["Follow Windows", "跟随系统"]), ("dark", ["Dark", "深色"]), ("light", ["Light", "浅色"])],
        usual: 0,
    },
    Choice {
        key: "size",
        title: Some(["Size", "大小"]),
        options: &[("small", ["Small", "小"]), ("normal", ["Normal", "标准"]), ("large", ["Large", "大"])],
        usual: 1,
    },
    Choice {
        key: "show",
        title: Some(["Show", "平时显示"]),
        options: &[("always", ["Always", "一直显示"]), ("busy", ["Only when something is going on", "有事才出现"])],
        usual: 0,
    },
    Choice {
        key: "sound",
        title: Some(["Sounds", "提示音"]),
        options: &[("off", ["Off", "关闭"]), ("waiting", ["When I am needed", "只在等我时"]),
                   ("all", ["When I am needed or a task is finished", "等我和做完时"])],
        usual: 0,
    },
    Choice {
        key: "shortcut",
        title: Some(["Shortcut", "快捷键"]),
        options: &[("ctrl+alt+g", ["Ctrl+Alt+G"; 2]), ("ctrl+alt+b", ["Ctrl+Alt+B"; 2]),
                   ("ctrl+shift+alt+b", ["Ctrl+Shift+Alt+B"; 2]), ("off", ["Off", "关闭"])],
        usual: 0,
    },
];

/// Named as in the feed, and in the menu.
pub const AGENTS: [(&str, &str); 4] =
    [("claude", "Claude"), ("codex", "Codex"), ("antigravity", "Antigravity"), ("grok", "Grok")];

#[derive(Clone, PartialEq, Debug)]
pub struct Settings {
    pub chinese: bool,
    /// Which option of each of the `CHOICES`.
    pub picked: [usize; CHOICES.len()],
    /// The agents that are switched off, never all of them.
    pub hidden: Vec<&'static str>,
    pub claude_quota: bool,
    /// Whether the titles of the tasks stay away, for example while the screen is recorded.
    pub untitled: bool,
}

impl Settings {
    /// Whatever is missing or unknown stays as usual.
    pub fn read(saved: &Value, speaks_chinese: bool) -> Settings {
        let mut hidden: Vec<_> = AGENTS.iter().map(|a| a.0).collect();
        hidden.retain(|a| saved["hidden"].as_array().is_some_and(|off| off.iter().any(|v| v == a)));
        if hidden.len() == AGENTS.len() {
            hidden.clear();
        }
        Settings {
            chinese: saved["language"].as_str().map_or(speaks_chinese, |l| l == "zh"),
            picked: CHOICES.map(|c| c.options.iter().position(|o| saved[c.key] == o.0).unwrap_or(c.usual)),
            hidden,
            claude_quota: saved["claude_quota"] == true,
            untitled: saved["untitled"] == true,
        }
    }

    pub fn write(&self) -> Value {
        let mut v = json!({"language": if self.chinese { "zh" } else { "en" }, "hidden": self.hidden,
                           "untitled": self.untitled, "claude_quota": self.claude_quota});
        for (c, n) in CHOICES.iter().zip(self.picked) {
            v[c.key] = c.options[n].0.into();
        }
        v
    }

    /// Apply a menu entry: "language", "untitled", "agent:grok" to switch it on or off, or "size:small".
    pub fn change(&mut self, id: &str) {
        let (key, value) = id.split_once(':').unwrap_or((id, ""));
        if key == "language" {
            self.chinese = !self.chinese;
        } else if key == "untitled" {
            self.untitled = !self.untitled;
        } else if let Some(agent) = AGENTS.iter().find(|a| key == "agent" && a.0 == value) {
            if self.hidden.contains(&agent.0) {
                self.hidden.retain(|a| *a != agent.0);
            } else if self.hidden.len() + 1 < AGENTS.len() {
                self.hidden.push(agent.0);
            }
        } else if let Some(i) = CHOICES.iter().position(|c| c.key == key) {
            self.picked[i] = CHOICES[i].options.iter().position(|o| o.0 == value).unwrap_or(self.picked[i]);
        }
    }

    pub fn look(&self) -> &'static str {
        CHOICES[LOOK].options[self.picked[LOOK]].0
    }

    pub fn theme(&self) -> &'static str {
        CHOICES[THEME].options[self.picked[THEME]].0
    }

    /// How large it is, and its distance from the edge of the screen: the notch grows out of it.
    pub fn size(&self) -> (f64, f64) {
        ([0.85, 1.0, 1.2][self.picked[SIZE]], if self.look() == "notch" { 0.0 } else { GAP })
    }

    pub fn only_when_busy(&self) -> bool {
        self.picked[SHOW] == 1
    }

    pub fn plays(&self, sound: Sound) -> bool {
        self.picked[SOUND] >= if sound == Sound::Waiting { 1 } else { 2 }
    }

    /// The keys as they are shown, or None when it is off.
    pub fn shortcut(&self) -> Option<&'static str> {
        let (name, text) = CHOICES[SHORTCUT].options[self.picked[SHORTCUT]];
        (name != "off").then_some(text[0])
    }

}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_damaged_file_changes_nothing() {
        let usual = Settings { chinese: true, picked: [0, 0, 1, 0, 0, 0], hidden: vec![], claude_quota: false, untitled: false };
        for saved in [Value::Null, json!([1]), json!({"size": "huge", "show": 1, "shortcut": null, "hidden": "grok", "untitled": "yes"}),
                      json!({"hidden": ["claude", "codex", "antigravity", "grok"]})] {
            assert_eq!(Settings::read(&saved, true), usual, "{saved}");
        }
        // As written before there was more than the language.
        assert_eq!(Settings::read(&json!({"language": "en"}), true), Settings { chinese: false, ..usual });
    }

    #[test]
    fn claude_quota_needs_explicit_consent() {
        for saved in [json!({}), json!({"claude_quota": "true"}), json!({"claude_quota": 1})] {
            let mut s = Settings::read(&saved, false);
            s.change("claude_quota");
            assert!(!s.claude_quota);
            for enabled in [true, false] {
                s.claude_quota = enabled;
                assert_eq!(s.write()["claude_quota"], enabled);
                assert_eq!(Settings::read(&s.write(), false), s);
            }
        }
    }

    #[test]
    fn every_menu_entry_is_kept() {
        for (i, c) in CHOICES.iter().enumerate() {
            for (n, o) in c.options.iter().enumerate() {
                let mut s = Settings::read(&Value::Null, false);
                s.change(&format!("{}:{}", c.key, o.0));
                s.change("language");
                s.change("agent:grok");
                s.change("untitled");
                assert_eq!((s.picked[i], s.chinese, &s.hidden, s.untitled), (n, true, &vec!["grok"], true));
                assert_eq!(Settings::read(&s.write(), false), s);
            }
        }
    }

    #[test]
    fn one_agent_always_stays() {
        let mut s = Settings::read(&Value::Null, false);
        for name in ["codex", "grok", "claude", "antigravity"] {
            s.change(&format!("agent:{name}"));
        }
        assert_eq!(s.hidden, ["codex", "grok", "claude"]);
        s.change("agent:codex");
        assert_eq!(s.hidden, ["grok", "claude"]);
    }

    #[test]
    fn sounds_are_off_until_they_are_wanted() {
        let mut s = Settings::read(&Value::Null, false);
        let mut heard = vec![(s.plays(Sound::Waiting), s.plays(Sound::Done))];
        for id in ["sound:waiting", "sound:all"] {
            s.change(id);
            heard.push((s.plays(Sound::Waiting), s.plays(Sound::Done)));
        }
        assert_eq!(heard, [(false, false), (true, false), (true, true)]);
    }

    #[test]
    fn the_shortcut_can_be_off() {
        let mut s = Settings::read(&Value::Null, false);
        assert_eq!(s.shortcut(), Some("Ctrl+Alt+G"));
        s.change("shortcut:off");
        assert_eq!(s.shortcut(), None);
    }
}
