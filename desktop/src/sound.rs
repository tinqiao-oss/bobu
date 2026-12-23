//! Which changes are worth a sound.
use serde_json::Value;
use std::collections::HashMap;
use std::time::{Duration, Instant};

/// The more urgent one comes last.
#[derive(Clone, Copy, PartialEq, PartialOrd, Debug)]
pub enum Sound {
    /// Something that took a while is finished.
    Done,
    /// An agent waits for the user, or a run has failed.
    Waiting,
}

impl Sound {
    pub fn wav(self) -> &'static [u8] {
        match self {
            Sound::Done => include_bytes!("../sounds/done.wav"),
            Sound::Waiting => include_bytes!("../sounds/waiting.wav"),
        }
    }
}

/// A state counts once it has lasted this long, because one may be misread for a moment.
const HOLD: Duration = Duration::from_secs(2);
/// In seconds. After less the user is most likely still there.
const LONG: f64 = 60.0;
/// What happens right after a sound makes none, unless it is more urgent.
const GAP: Duration = Duration::from_secs(5);

struct Task {
    state: String,
    changed: Instant,
    seen: Instant,
    /// The last state that counted.
    settled: String,
    /// When its work began, in Unix time, if that was seen.
    began: Option<f64>,
}

#[derive(Default)]
pub struct Sounds {
    /// None until the first data: what is already there then is no news.
    tasks: Option<HashMap<String, Task>>,
    last: Option<(Instant, Sound)>,
}

impl Sounds {
    /// Subagents are part of the row that started them, which runs for as long as they do.
    pub fn step(&mut self, now: Instant, data: &Value, hidden: &[&str]) -> Option<Sound> {
        let first = self.tasks.is_none();
        let tasks = self.tasks.get_or_insert_default();
        let mut due: Option<Sound> = None;
        for row in data["rows"].as_array().into_iter().flatten() {
            let (Some(id), Some(state), Some(since)) = (row["id"].as_str(), row["state"].as_str(), row["since"].as_f64()) else { continue };
            if hidden.iter().any(|h| row["source"] == *h) {
                continue;
            }
            let settled = if first { state } else { "" };
            let task = tasks.entry(id.into()).or_insert_with(|| {
                Task { state: state.into(), changed: now, seen: now, settled: settled.into(), began: None }
            });
            task.seen = now;
            if task.state != state {
                (task.state, task.changed) = (state.into(), now);
            }
            if state == "running" {
                task.began.get_or_insert(since);
            }
            if task.settled == state || now - task.changed < HOLD {
                continue;
            }
            let before = std::mem::replace(&mut task.settled, state.into());
            let sound = match state {
                "running" => None,
                "waiting" => Some(Sound::Waiting),
                // A run that belonged to an agent only gets a row of its own when it has failed. The agent takes care of it.
                "failed" | "lost" => (before == "running").then_some(Sound::Waiting),
                "done" => task.began.is_some_and(|t| since - t >= LONG).then_some(Sound::Done),
                _ => None,
            };
            if !["running", "waiting"].contains(&state) {
                task.began = None;
            }
            if sound > due {
                due = sound;
            }
        }
        tasks.retain(|_, t| now - t.seen < GAP);
        let sound = due?;
        if self.last.is_some_and(|(at, last)| now - at < GAP && sound <= last) {
            return None;
        }
        self.last = Some((now, sound));
        due
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// Plays rows of (id, state, since), each from this second on, and returns what is heard and when.
    fn hear(story: &[(u64, &[(&str, &str, u64)])], hidden: &[&str]) -> Vec<(u64, Sound)> {
        let (mut sounds, start, mut heard) = (Sounds::default(), Instant::now(), vec![]);
        for tick in 0..=story.last().unwrap().0 * 10 + 60 {
            let Some((_, rows)) = story.iter().rev().find(|s| s.0 * 10 <= tick) else { continue };
            let rows: Vec<_> = rows.iter().map(|(id, state, since)| {
                json!({"id": id, "source": id.split(':').next(), "state": state, "since": since})
            }).collect();
            if let Some(s) = sounds.step(start + Duration::from_millis(tick * 100), &json!({"rows": rows}), hidden) {
                heard.push((tick / 10, s));
            }
        }
        heard
    }

    #[test]
    fn long_work_is_heard_when_it_is_done() {
        assert_eq!(hear(&[(0, &[]), (1, &[("claude:a", "running", 1)]), (70, &[("claude:a", "done", 70)])], &[]), [(72, Sound::Done)]);
        assert_eq!(hear(&[(0, &[]), (1, &[("claude:a", "running", 1)]), (50, &[("claude:a", "done", 50)])], &[]), []);
        // The next question starts anew.
        assert_eq!(hear(&[(0, &[("claude:a", "running", 0)]), (70, &[("claude:a", "done", 70)]), (80, &[("claude:a", "running", 80)]),
                          (90, &[("claude:a", "done", 90)])], &[]), [(72, Sound::Done)]);
        // The time spent waiting for the user counts, or approving something at the end would silence it.
        assert_eq!(hear(&[(0, &[("claude:a", "running", 0)]), (50, &[("claude:a", "waiting", 50)]), (60, &[("claude:a", "running", 60)]),
                          (70, &[("claude:a", "done", 70)])], &[]), [(52, Sound::Waiting), (72, Sound::Done)]);
    }

    #[test]
    fn what_was_there_before_is_no_news() {
        assert_eq!(hear(&[(0, &[("claude:a", "waiting", 0), ("run:b", "failed", 0), ("grok:c", "done", 0)])], &[]), []);
        // Nor is the start, or what the user stopped.
        assert_eq!(hear(&[(0, &[]), (1, &[("claude:a", "running", 1)]), (90, &[("claude:a", "stopped", 90)])], &[]), []);
    }

    #[test]
    fn a_state_that_was_misread_for_a_moment_is_not_heard() {
        let (on, off): (&[_], &[_]) = (&[("antigravity:a", "running", 0)], &[("antigravity:a", "done", 80)]);
        assert_eq!(hear(&[(0, on), (80, off), (81, on), (90, &[]), (91, on)], &[]), []);
        let asks: &[_] = &[("grok:a", "waiting", 5)];
        assert_eq!(hear(&[(0, &[]), (5, asks), (10, &[("grok:a", "running", 0)]), (11, asks), (20, &[]), (21, asks)], &[]), [(7, Sound::Waiting)]);
    }

    #[test]
    fn a_failed_run_is_heard_unless_it_belonged_to_an_agent() {
        assert_eq!(hear(&[(0, &[("run:a", "running", 0)]), (9, &[("run:a", "failed", 9)])], &[]), [(11, Sound::Waiting)]);
        assert_eq!(hear(&[(0, &[("claude:b", "running", 0)]), (9, &[("claude:b", "running", 0), ("run:a", "failed", 9)])], &[]), []);
    }

    #[test]
    fn several_at_once_are_one_sound() {
        let work: &[_] = &[("claude:a", "running", 0), ("codex:b", "running", 0), ("grok:c", "running", 0)];
        assert_eq!(hear(&[(0, work), (70, &[("claude:a", "done", 70), ("codex:b", "done", 70), ("grok:c", "running", 0)]),
                          (73, &[("claude:a", "done", 70), ("codex:b", "done", 70), ("grok:c", "done", 73)])], &[]), [(72, Sound::Done)]);
        // Being needed is worth a second one.
        assert_eq!(hear(&[(0, work), (70, &[("claude:a", "done", 70)]), (72, &[("claude:a", "done", 70), ("grok:c", "waiting", 72)])], &[]),
                   [(72, Sound::Done), (74, Sound::Waiting)]);
    }

    #[test]
    fn an_agent_that_is_switched_off_is_silent() {
        assert_eq!(hear(&[(0, &[]), (1, &[("grok:a", "waiting", 1)])], &["grok"]), []);
    }
}
