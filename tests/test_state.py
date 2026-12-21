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
