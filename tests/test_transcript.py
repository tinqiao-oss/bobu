import json
import os
import time

from glancery import state, store, transcript
from support import LocalCase

NOW = 1_800_000_000


def at(offset):
    return store.iso(NOW + offset)


def message(offset, *blocks, role="user", **extra):
    return {"type": role, "timestamp": at(offset), "message": {"content": list(blocks)}, **extra}


USE = {"type": "tool_use", "id": "t1"}
RESULT = {"type": "tool_result", "tool_use_id": "t1", "content": "private"}


class Transcript(LocalCase):
    def setUp(self):
        super().setUp()
        transcript._CACHE.clear()

    def write(self, *rows, name="s.jsonl"):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return str(path)

    def card(self, path, *kinds, source="claude", now=NOW):
        events = [{"ts": at(offset), "event_id": str(i), "kind": kind, "source": source,
                   "session_id": "s", "cwd": "/repo", "transcript_path": path}
                  for i, (kind, offset) in enumerate(kinds)]
        card = state.fold_events(events, now)[0]
        self.assertNotIn("private", str(card))
        self.assertNotIn("transcript_path", card)
        return card

    def test_title_and_custom_title(self):
        path = self.write({"type": "ai-title", "aiTitle": "Fix login"}, message(-5, {"type": "text", "text": "private"}))
        self.assertEqual(self.card(path, ("turn_start", -10))["title"], "Fix login")
        path = self.write({"type": "custom-title", "customTitle": "Mine"}, {"type": "ai-title", "aiTitle": "Later"})
        self.assertEqual(self.card(path, ("turn_start", -10))["title"], "Mine")

    def test_approval_clears_only_when_its_tool_finishes(self):
        waiting = [("turn_start", -400), ("waiting_approval", -300)]
        path = self.write(message(-310, USE, role="assistant"))
        self.assertEqual(self.card(path, *waiting)["status"], "waiting_approval")
        path = self.write(message(-310, USE, {"type": "tool_use", "id": "t2"}, role="assistant"),
                          message(-290, {"type": "tool_result", "tool_use_id": "t2"}))
        self.assertEqual(self.card(path, *waiting)["status"], "waiting_approval")
        path = self.write(message(-310, USE, role="assistant"), message(-20, RESULT))
        self.assertEqual(self.card(path, *waiting)["status"], "running")
        # A subagent's messages say nothing about the main prompt.
        path = self.write(message(-310, USE, role="assistant"), message(-20, RESULT, isSidechain=True))
        self.assertEqual(self.card(path, *waiting)["status"], "waiting_approval")

    def test_interruption_and_finished_turn(self):
        path = self.write(message(-310, USE, role="assistant"), message(-20, RESULT),
                          message(-20, {"type": "text", "text": "[Request interrupted by user for tool use]"}))
        card = self.card(path, ("turn_start", -400))
        self.assertEqual((card["status"], card["elapsed_s"]), ("cancelled", 380))
        self.assertEqual(self.card(path, ("turn_start", -400), ("turn_end", -30))["status"], "idle")

    def test_long_codex_turn(self):
        now = int(time.time())
        path = self.write({"type": "event_msg", "payload": "private"})
        os.utime(path, (now - 30, now - 30))
        self.write({"id": "s", "thread_name": "Old"}, {"id": "s", "thread_name": "Audit release"},
                   name=".codex/session_index.jsonl")
        start = ("turn_start", now - NOW - 1800)
        card = self.card(path, start, source="codex", now=now)
        self.assertEqual((card["status"], card["title"]), ("running", "Audit release"))
        os.utime(path, (now - 900, now - 900))
        self.assertEqual(self.card(path, start, source="codex", now=now)["status"], "unknown")

    def test_unreadable_transcripts_fall_back(self):
        for path in (str(self.home / "gone.jsonl"), str(self.home), self.write([1], "x", {"type": "user", "timestamp": 5, "message": 3})):
            self.assertEqual(self.card(path, ("turn_start", -10))["status"], "running")
