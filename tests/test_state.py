import time
from unittest.mock import patch

from glancery import state, store
from support import LocalCase


def event(ts, kind, session="s", **extra):
    return dict({"kind": kind, "source": "claude", "session_id": session, "ts": ts,
                 "event_id": str(ts)}, **extra)


def run(ts, rid, kind="run_start", **extra):
    return event(ts, kind, run_id=rid, source="worker", **extra)


class Fold(LocalCase):
    def test_single_antigravity_observation_goes_stale(self):
        start = event(10, "session_start", source="antigravity")
        self.assertEqual(state.fold_events([start], 610)[0]["status"], "running")
        card, = state.fold_events([start], 1000)
        self.assertEqual(card["status"], "unknown")
        self.assertEqual(card["last_seen_s"], 990)
        self.assertEqual(card["elapsed_s"], 0)
        self.assertEqual(state.fold_events([start], 9)[0]["last_seen_s"], 0)

    def test_active_child_update_advances_parent_clock(self):
        events = [event(10, "turn_start"), run(15, "a", parent_session_id="s"),
                  run(930, "a", "run_update")]
        card, = state.fold_events(events, 1000)
        self.assertEqual(card["status"], "running")
        self.assertEqual(card["last_activity_at"], store.iso(930))
        self.assertEqual(card["last_seen_s"], 70)
        self.assertEqual(card["elapsed_s"], 990)

    def test_live_grandchild_keeps_parent_active(self):
        events = [event(1, "turn_start"), run(10, "a", parent_session_id="s"),
                  run(20, "a", "run_end"),
                  run(50, "b", parent_run_id="a", pid=42, process_started_at=45)]
        with patch.object(state.proc, "is_process_alive", return_value=True) as alive:
            card, = state.fold_events(events, 1000)
            alive.assert_called_once_with(42, 45)
        child, = card["children"]
        for item in (card, child, child["children"][0]):
            self.assertEqual(item["status"], "running")
            self.assertEqual(item["last_seen_s"], 950)
            self.assertEqual(item["last_activity_at"], store.iso(50))
        self.assertEqual(card["updated_at"], store.iso(1))
        self.assertEqual(card["elapsed_s"], 999)
        with patch.object(state.proc, "is_process_alive", return_value=False):
            card, = state.fold_events(events, 1000)
        self.assertEqual(card["status"], "unknown")
        self.assertEqual(card["elapsed_s"], 49)

    def test_child_completion_extends_last_activity(self):
        events = [event(1, "turn_start"), run(2, "a", parent_session_id="s"),
                  run(700, "a", "run_end")]
        self.assertEqual(state.fold_events(events, 800)[0]["status"], "running")
        card, = state.fold_events(events, 1400)
        self.assertEqual(card["status"], "unknown")
        self.assertEqual(card["elapsed_s"], 699)
        self.assertEqual(card["last_seen_s"], 700)

    def test_nested_approval_takes_priority_over_running_sibling(self):
        events = [event(1, "session_start"), run(2, "a", parent_session_id="s"),
                  run(3, "b", parent_run_id="a"), run(4, "b", "waiting_approval"),
                  run(999, "c", parent_session_id="s")]
        card, = state.fold_events(events, 1000)
        self.assertEqual(card["status"], "waiting_approval")
        self.assertTrue(card["waiting_unconfirmed"])
        self.assertEqual(card["last_seen_s"], 1)
        self.assertEqual(card["elapsed_s"], 999)

    def test_late_and_duplicate(self):
        for kind, status in [("turn_end", "idle"), ("turn_failed", "failed"), ("turn_interrupted", "cancelled")]:
            late = event(3, "turn_start", turn_id="t")
            end = event(2, kind, turn_id="t")
            card, = state.fold_events([late, end, end, event(1, "session_start")], 100)
            self.assertEqual(card["status"], status)
            self.assertEqual(len(card["timeline"]), 2)
            self.assertEqual(card["elapsed_s"], 1)

    def test_parent_and_retry(self):
        cards = state.fold_events([event(1, "turn_start"), run(2, "a", parent_session_id="s"),
                                  run(3, "b", parent_session_id="s", retry_of="a"),
                                  run(4, "c", parent_run_id="b"), run(5, "d", parent_session_id="x")], 5)
        self.assertEqual(len(cards), 2)
        a, b = cards[1]["children"]
        self.assertNotIn("retry_count", a)
        self.assertEqual(b["retry_chain"], ["a"])
        self.assertEqual(b["children"][0]["run_id"], "c")
        self.assertEqual(cards[0]["run_id"], "d")

    def test_ambiguous_sessions_and_cycles(self):
        cards = state.fold_events([event(1, "turn_start"), event(2, "turn_start", source="codex"),
                                  run(3, "a", parent_session_id="s"),
                                  run(4, "b", parent_run_id="c"), run(5, "c", parent_run_id="b")])
        self.assertEqual(len(cards), 5)

    def test_honest_status_and_priority(self):
        cards = state.fold_events([
            event(1, "turn_start"), event(10, "waiting_approval", "p"),
            event(20, "turn_failed", "f"), event(30, "turn_end", "i"),
            event(40, "session_end", "e"), event(990, "turn_end", "b", background_tasks=1),
            event(991, "turn_end", "a", fully_idle=False)], 1000)
        self.assertEqual([c["status"] for c in cards],
                         ["waiting_approval", "running", "running", "failed", "idle", "unknown", "ended"])
        self.assertEqual(cards[1]["session_id"], "a")
        self.assertTrue(cards[0]["waiting_unconfirmed"])
        self.assertEqual(cards[-2]["elapsed_s"], 0)

    def test_liveness(self):
        events = [run(1, "a", pid=100, process_started_at=1),
                  event(2, "session_start", pid=100, process_started_at=1),
                  event(3, "turn_start")]
        with patch.object(state.proc, "is_process_alive", return_value=True):
            self.assertEqual([c["status"] for c in state.fold_events(events, 3601)], ["running"] * 2)
        with patch.object(state.proc, "is_process_alive", return_value=False):
            self.assertEqual([c["status"] for c in state.fold_events(events, 3601)], ["disconnected"] * 2)
            self.assertEqual(state.fold_events(events[1:2], 100)[0]["status"], "ended")

    def test_startup_is_brief_and_activity_resets_elapsed(self):
        with patch.object(state.proc, "is_process_alive", return_value=True):
            start = event(1, "session_start", pid=10, process_started_at=1)
            self.assertEqual(state.fold_events([start], 61)[0]["status"], "idle")
            turn = event(60, "turn_start")
            self.assertEqual(state.fold_events([start, turn], 61)[0]["elapsed_s"], 1)
        # Antigravity IDE starts its first turn on SessionStart (no UserPromptSubmit)
        agy_start = event(1, "session_start", source="antigravity", session="ag1")
        self.assertEqual(state.fold_events([agy_start], 61)[0]["status"], "running")

    def test_run_completion(self):
        for fields, status in [({"outcome": "error"}, "failed"), ({"exit_code": 1}, "failed"),
                               ({"outcome": "cancelled"}, "cancelled"), ({"outcome": "ok"}, "ended")]:
            card, = state.fold_events([run(1, "x"), run(2, "x", "run_end", **fields)], 50)
            self.assertEqual(card["status"], status)
            self.assertEqual(card["elapsed_s"], 1)
        card, = state.fold_events([run(1, "x", "run_end", exit_code=0, answer_present=False)])
        self.assertEqual(card["warning"], "empty_answer")

    def test_passive_pending(self):
        store.atomic_json(self.root / "snapshots/antigravity/a.json",
                          {"captured_at": time.time(), "conversation_id": "t", "tool_confirmation_pending": True})
        self.assertEqual(state.get_cards()[0]["status"], "waiting_approval")
