import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from bobu import doctor, feed, live, proc, quota, store, transcript
from support import LocalCase

NOW = 1_800_000_000


def iso(stamp):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))


class ClaudeSessions(LocalCase):
    def session(self, sid, status, age=5, **extra):
        path = self.home / f".claude/sessions/{sid}.json"
        data = {"pid": os.getpid(), "sessionId": sid, "cwd": "E:\\work\\site", "name": "Auto name",
                "status": status, "statusUpdatedAt": (NOW - age) * 1000, **extra}
        store.atomic_json(path, data)

    def rows(self, reader=None):
        return {r["id"][7:]: r for r in (reader or live.Claude()).rows(NOW) if r["state"] != "idle"}

    def test_states_and_times(self):
        self.session("a", "busy", promptedAt=(NOW - 90) * 1000)
        self.session("b", "waiting", 40, waitingFor="input needed")
        self.session("c", "idle", 30, promptedAt=(NOW - 90) * 1000)
        self.session("d", "idle", 30)
        self.session("e", "idle", 700, promptedAt=(NOW - 900) * 1000)
        rows = self.rows()
        self.assertEqual({k: (r["state"], NOW - r["since"]) for k, r in rows.items()},
                         {"a": ("running", 90), "b": ("waiting", 40), "c": ("done", 30)})
        self.assertEqual(rows["a"]["title"], "Auto name")

    def test_a_session_seen_busy_counts_as_done(self):
        reader = live.Claude()
        self.session("a", "busy")
        self.rows(reader)
        self.session("a", "idle")
        self.assertEqual(self.rows(reader)["a"]["state"], "done")

    def test_a_reopened_session_is_not_done(self):
        reader = live.Claude()
        self.session("a", "busy", promptedAt=(NOW - 90) * 1000)
        self.rows(reader)
        # Reloading the editor resumes the session in a new process, idle from the start.
        self.session("a", "idle", pid=os.getppid())
        self.assertEqual(self.rows(reader), {})
        self.session("a", "idle", pid=os.getppid(), startedAt=(NOW - 5) * 1000, promptedAt=(NOW - 90) * 1000)
        self.assertEqual(self.rows(reader), {})
        self.session("a", "busy", pid=os.getppid())
        self.rows(reader)
        self.session("a", "idle", pid=os.getppid())
        self.assertEqual(self.rows(reader)["a"]["state"], "done")

    def test_a_half_written_file_keeps_its_row(self):
        reader = live.Claude()
        self.session("a", "busy")
        self.assertIn("a", self.rows(reader))
        path = self.home / ".claude/sessions/a.json"
        whole = path.read_text(encoding="utf-8")
        path.write_text(whole[:50], encoding="utf-8")
        self.assertIn("a", self.rows(reader))
        path.write_text(whole.replace("busy", "waiting"), encoding="utf-8")
        self.assertEqual(self.rows(reader)["a"]["state"], "waiting")
        path.unlink()
        self.assertEqual(self.rows(reader), {})

    def test_dead_reused_or_own_processes_are_skipped(self):
        self.session("dead", "busy", pid=2**31 - 5)
        self.session("own", "busy", cwd=str(self.root))
        if os.name == "nt":
            self.session("reused", "busy", procStart="116444736000000001")
            ticks = int(proc.process_started_at(os.getpid()) * 10_000_000) + 116444736000000000
            self.session("same", "busy", procStart=str(ticks))
        self.assertEqual(set(self.rows()), {"same"} if os.name == "nt" else set())

    def test_a_command_with_the_environment_of_another_session(self):
        """It then calls itself what that session is, such as claude-vscode."""
        for sid, pid, kind in (("a", 7, "claude-vscode"), ("p", 22, "claude-vscode"), ("sdk", 23, "sdk-cli"), ("ide", 24, "claude-vscode")):
            self.session(sid, "busy", pid=pid, entrypoint=kind)
        above = {7: [(5, "code.exe")], 22: [(9, "bash.exe"), (7, "claude.exe")], 23: [], 24: [(6, "antigravity.exe")]}
        reader = live.Claude()
        with patch.object(live.proc, "process_started_at", lambda pid: NOW - 99), \
                patch.object(live.proc, "ancestors", side_effect=above.get) as asked:
            for _ in range(2):
                self.assertEqual({r["id"][7:]: r.get("process") for r in reader.rows(NOW)}, {"a": None, "p": 22, "sdk": 23, "ide": None})
            # Each is only looked up once, also one that nothing is known about.
            self.assertEqual(asked.call_count, 4)

    def test_transcript_title_and_interruption(self):
        folder = self.home / ".claude/projects/p"
        folder.mkdir(parents=True)
        stamp = "2027-01-15T08:00:00Z"
        rows = [{"type": "ai-title", "aiTitle": "Real title"},
                {"type": "user", "timestamp": stamp, "message": {"content": [
                    {"type": "text", "text": "[Request interrupted by user]"}]}}]
        (folder / "a.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
        self.session("a", "busy")
        reader = live.Claude()
        self.assertEqual(self.rows(reader)["a"]["title"], "Real title")
        self.session("a", "idle")
        self.assertEqual(self.rows(reader), {})


class CodexSessions(LocalCase):
    def path(self, sid):
        path = self.home / time.strftime(".codex/sessions/%Y/%m/%d", time.localtime(NOW)) / f"rollout-{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write(self, sid, *events, source="vscode", pad=0, **meta):
        lines = [{"type": "session_meta", "payload": {"id": sid, "cwd": "E:\\work\\site", "source": source, **meta}}]
        lines += [{"type": "filler", "text": "x" * 1000}] * pad
        self.path(sid).write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        self.append(sid, *events)

    def append(self, sid, *events):
        with open(self.path(sid), "a", encoding="utf-8") as stream:
            for age, kind, *extra in events:
                payload = {"type": kind, **(extra[0] if extra else {})}
                stream.write(json.dumps({"timestamp": iso(NOW - age), "type": "event_msg", "payload": payload}) + "\n")

    def rows(self, reader=None):
        return {r["id"][6:]: (r["state"], NOW - r["since"]) for r in (reader or live.Codex()).rows(NOW)}

    def test_turns(self):
        self.write("run", (100, "task_started"), (3, "other"))
        self.write("done", (100, "task_started"), (50, "task_complete"))
        self.write("stopped", (100, "task_started"), (50, "turn_aborted"))
        self.write("worker", (100, "task_started"), (50, "task_complete"), source="exec")
        self.write("silent", (4000, "task_started"), (3000, "other"))
        self.write("child", (100, "task_started"), source={"subagent": {}})
        self.assertEqual(self.rows(), {"run": ("running", 100), "done": ("done", 50)})

    def test_commands_name_their_process(self):
        self.write("new", (100, "task_started"), source="exec", timestamp=iso(NOW - 106))
        self.write("resumed", (100, "task_started"), source="exec", timestamp=iso(NOW - 9000))
        self.write("window", (100, "task_started"))
        self.assertEqual({r["id"][6:]: r.get("process") for r in live.Codex().rows(NOW)},
                         {"new": ("codex", NOW - 106), "resumed": ("codex", NOW - 100), "window": None})

    def test_running_subagents_are_listed_under_their_parent(self):
        self.write("a", (100, "task_started"))
        spawned = {"subagent": {"thread_spawn": {"depth": 1}}}
        self.write("b", (50, "task_started"), source=spawned, parent_thread_id="a", agent_nickname="Huygens")
        self.write("c", (50, "task_started"), (9, "task_complete"), source=spawned, parent_thread_id="a")
        self.write("d", (50, "task_started"), source={"subagent": {"other": "guardian"}}, parent_thread_id="a")
        self.assertEqual([r["subs"] for r in live.Codex().rows(NOW)], [[{"source": "codex", "title": "Huygens"}]])

    def test_follows_a_growing_file(self):
        self.write("a", (100, "task_started"))
        reader = live.Codex()
        self.assertEqual(self.rows(reader), {"a": ("running", 100)})
        with open(self.path("a"), "a", encoding="utf-8") as stream:
            stream.write('{"timestamp": "2027-')
        self.assertEqual(self.rows(reader), {"a": ("running", 100)})
        self.path("a").write_text(self.path("a").read_text(encoding="utf-8")[:-20], encoding="utf-8")
        self.append("a", (10, "task_complete"))
        self.assertEqual(self.rows(reader), {"a": ("done", 10)})

    def test_later_records_do_not_finish_it_again(self):
        path = self.home / time.strftime(".codex/sessions/%Y/%m/%d/rollout-1.jsonl", time.localtime(NOW))
        lines = [{"type": "session_meta", "payload": {"id": "x", "source": "vscode"}},
                 *({"timestamp": iso(NOW - age), "type": "event_msg", "payload": {"type": kind}}
                   for age, kind in ((5000, "task_started"), (4000, "task_complete"), (5, "thread_name_updated")))]
        path.parent.mkdir(parents=True)
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        self.assertEqual(list(live.Codex().rows(NOW)), [])

    def test_a_session_resumed_weeks_later(self):
        root = self.home / ".codex"
        path = root / "sessions/2026/01/02/rollout-1.jsonl"
        path.parent.mkdir(parents=True)
        lines = [{"type": "session_meta", "payload": {"id": "x", "source": "vscode"}},
                 {"timestamp": iso(NOW - 5), "type": "event_msg", "payload": {"type": "task_started"}}]
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        self.assertEqual(list(live.Codex().rows(NOW)), [])
        database = sqlite3.connect(root / "state_5.sqlite")
        self.addCleanup(database.close)
        database.execute("PRAGMA journal_mode = WAL")
        database.execute("CREATE TABLE threads (rollout_path, updated_at)")
        # Only its own session files are read, whatever the index says.
        database.executemany("INSERT INTO threads VALUES (?, ?)", [(str(path), NOW - 5), (str(self.home / "other.jsonl"), NOW), (None, NOW)])
        database.commit()
        self.assertEqual([r["state"] for r in live.Codex().rows(NOW)], ["running"])
        # Nothing is left behind in the folder once Codex has closed it.
        database.close()
        before = sorted(root.iterdir())
        live.Codex().resumed(NOW)
        self.assertEqual(sorted(root.iterdir()), before)

    def test_turn_that_began_before_the_tail(self):
        self.write("a", (9000, "task_complete"), (4000, "task_started"))
        with open(self.path("a"), "a", encoding="utf-8") as stream:
            stream.writelines(json.dumps({"type": "filler", "text": "x" * 1000}) + "\n" for _ in range(1200))
        self.append("a", (5, "other"))
        self.assertEqual(self.rows(), {"a": ("running", 4000)})

    def test_replaced_and_malformed_files(self):
        self.path("0bad").write_text('{"type": "session_meta", "payload": ["x"]}\n', encoding="utf-8")
        self.write("a", (100, "task_started"), (90, "other"), (80, "other"))
        reader = live.Codex()
        self.assertEqual(self.rows(reader), {"a": ("running", 100)})
        self.write("a", (5, "task_complete"))
        self.rows(reader)
        self.assertEqual(self.rows(reader), {"a": ("done", 5)})

    def test_weekly_limit(self):
        def limits(used, resets):
            return {"rate_limits": {"primary": {"used_percent": 1, "window_minutes": 300},
                                    "secondary": {"used_percent": used, "window_minutes": 10080, "resets_at": resets}}}
        self.write("old", (100, "token_count", limits(10, NOW + 99)))
        self.write("new", (50, "token_count", limits(25, NOW + 99)))
        reader = live.Codex()
        self.rows(reader)
        self.assertEqual(reader.week, ({"left": 75, "resets": NOW + 99}, NOW - 50))


class AntigravitySessions(LocalCase):
    def setUp(self):
        super().setUp()
        # Or it would find the one that runs on this computer.
        programs = patch("bobu.proc.oldest", return_value=None)
        self.oldest = programs.start()
        self.addCleanup(programs.stop)

    def add(self, name, *rows):
        path = self.home / ".gemini" / name / "conversation_summaries.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        database = sqlite3.connect(path)
        database.execute("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id, title, workspace_uris, "
                         "source, last_modified_time, last_user_input_time, parent_conversation_id, not_fully_idle, agent_name)")
        stamp = lambda age: time.strftime("%Y-%m-%d %H:%M:%S.1234567+00:00", time.gmtime(NOW - age))
        for sid, title, source, modified, asked, *rest in rows:
            parent, busy = (rest + ["", 0][len(rest):])
            database.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,'browser')",
                             (sid, title, "file:///e:/site", source, stamp(modified), stamp(asked), parent, busy))
        database.commit()
        database.close()

    def steps(self, sid, *steps, name="antigravity"):
        path = self.home / f".gemini/{name}/conversations/{sid}.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        database = sqlite3.connect(path)
        database.execute("CREATE TABLE steps (idx, step_type, status)")
        database.executemany("INSERT INTO steps VALUES (?,?,?)", [(i, *step) for i, step in enumerate(steps)])
        database.commit()
        database.close()

    def test_the_last_step_tells_how_it_ended(self):
        self.add("antigravity", *((sid, sid, "", 90, 200, "", busy) for sid, busy in
                                  (("done", 0), ("cancelled", 0), ("asks", 0), ("asks too", 1), ("works", 1))))
        self.steps("done", (132, 7), (15, 3))
        self.steps("cancelled", (15, 3), (132, 6))
        self.steps("asks", (15, 3), (132, 9), (132, 3))
        self.steps("asks too", (15, 3), (132, 9))
        self.steps("works", (15, 3))
        self.assertEqual({r["title"]: (r["state"], NOW - r["since"]) for r in live.Antigravity().rows(NOW)}, {
            "done": ("done", 90), "cancelled": ("stopped", 90), "asks": ("waiting", 90), "asks too": ("waiting", 90),
            "works": ("running", 200)})

    def test_activity(self):
        self.add("antigravity", ("run", "Title", "", 3, 80, "", 1), ("quiet", "", "", 90, 200), ("old", "", "", 900, 999),
                 ("long", "Audit", "", 700, 800, "", 1), ("crashed", "", "", 1900, 1950, "", 1),
                 ("child", "", "", 3, 80, "run"), ("old child", "", "", 90, 95, "run"), ("cli", "", "CORTEX_TRAJECTORY_SOURCE_CLI", 90, 200))
        self.add("antigravity-cli", ("cli", "", "", 80, 200))
        found = list(live.Antigravity().rows(NOW))
        self.assertEqual([r["subs"] for r in found if "subs" in r], [[{"source": "antigravity", "title": "browser"}]])
        rows = {r["id"][12:]: (r["title"], r["state"], NOW - r["since"]) for r in found}
        self.assertEqual(rows, {"run": ("Title", "running", 80), "long": ("Audit", "running", 800),
                                "quiet": ("Antigravity · site", "stopped", 90)})

    def test_an_older_conversation_that_goes_on(self):
        """It is marked as busy at once, but its times stay as they were until later."""
        self.add("antigravity", ("old", "Old", "", 50000, 50100), ("killed", "Killed", "", 50000, 50100, "", 1),
                 ("child", "", "", 50000, 50100, "old"))
        self.add("antigravity-cli", ("other", "Other", "", 50000, 50100, "", 1))
        index = self.home / ".gemini/antigravity/conversation_summaries.db"
        reader = live.Antigravity()
        rows = lambda age: {r["id"][12:]: (r["state"], r["since"] - NOW, len(r.get("subs", ()))) for r in reader.rows(NOW + age)}

        def write(change):
            database = sqlite3.connect(index)
            database.execute(f"UPDATE conversation_summaries SET {change}")
            database.commit()
            database.close()

        self.assertEqual(rows(0), {})
        write("not_fully_idle = 1 WHERE conversation_id IN ('old', 'child')")
        self.assertEqual(rows(1), {"old": ("running", 1, 1)})
        # A round in which the file could not be read does not make the others look new.
        with patch.object(reader.files, "ask", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual(rows(12), {})
        self.assertEqual(rows(30), {"old": ("running", 1, 1)})
        write(f"last_modified_time = '{iso(NOW + 17)[:10]} {iso(NOW + 17)[11:19]}.1+00:00', "
              f"last_user_input_time = '{iso(NOW)[:10]} {iso(NOW)[11:19]}.5+00:00' WHERE conversation_id = 'old'")
        self.assertEqual(rows(31), {"old": ("running", 0, 1)})
        write("not_fully_idle = 0 WHERE conversation_id IN ('old', 'child')")
        self.steps("old", (15, 3))
        self.assertEqual(rows(60), {"old": ("done", 17, 0)})
        # One that dies right after it went on.
        write("not_fully_idle = 1, parent_conversation_id = '', last_modified_time = '0001-01-01 00:00:00+00:00' "
              "WHERE conversation_id = 'child'")
        self.assertEqual(rows(1000), {"child": ("running", 1000, 0)})
        self.assertEqual(rows(1000 + live.SILENT), {})
        self.assertFalse(reader.odd)

    def test_waiting_for_a_command_that_takes_hours(self):
        """Nothing is written meanwhile. The mark alone does not tell, since a program that was killed leaves it, too."""
        self.add("antigravity", ("waits", "Game", "", 4000, 9000, "", 1), ("child", "", "", 4000, 9000, "waits", 1),
                 ("left", "Left behind", "", 6000, 9000, "", 1), ("over", "", "", 4000, 9000))
        self.add("antigravity-cli", ("undated", "", "", NOW, NOW, "", 1))
        for sid in ("waits", "left", "over"):
            self.steps(sid, (132, 2), (15, 3))
        clock = patch("time.monotonic", return_value=5)
        moment = clock.start()
        self.addCleanup(clock.stop)
        reader = live.Antigravity()
        rows = lambda: [(r["id"][12:], r["state"], NOW - r["since"], len(r.get("subs", ()))) for r in reader.rows(NOW)]
        # Not running, begun again since then, and there all the time.
        for began, found in ((None, []), (NOW - 60, []), (NOW - 5000, [("waits", "running", 9000, 1)])):
            self.oldest.return_value = began
            for _ in range(2):
                self.assertEqual(rows(), found)
            moment.return_value += 11
        # Looking at all processes takes a while, so not every time.
        self.assertEqual(self.oldest.call_count, 3)
        self.assertFalse(reader.odd)

    def test_the_copy_in_the_other_index_does_not_count(self):
        """The app lists conversations of the command line tool with a newer time, but as if nothing ran in them."""
        cli = "CORTEX_TRAJECTORY_SOURCE_CLI"
        self.add("antigravity", ("run", "", cli, 3, 80), ("over", "", cli, 3, 80), ("app", "App", "", 90, 200, "", 1), ("child", "", cli, 3, 80, "run"))
        self.add("antigravity-cli", ("run", "", "", 170, 80, "", 1), ("over", "", "", 9, 80), ("app", "App", "", 5, 200), ("child", "", "", 20, 80, "run"))
        for sid in ("run", "over", "child"):
            self.steps(sid, (15, 3), name="antigravity-cli")
        self.steps("app", (15, 3))
        reader = live.Antigravity()
        rows = {r["id"][12:]: (r["state"], NOW - r["since"], r.get("process"), len(r.get("subs", ()))) for r in reader.rows(NOW)}
        self.assertEqual(rows, {"run": ("running", 80, ("agy", NOW - 80), 0), "app": ("running", 200, None, 0)})
        self.assertFalse(reader.odd)

    def test_a_command_that_was_killed(self):
        self.add("antigravity-cli", ("run", "", "CORTEX_TRAJECTORY_SOURCE_CLI", 5, 80, "", 1))
        self.steps("run", (132, 2), name="antigravity-cli")
        lock = self.home / ".gemini/antigravity-cli/presence/run.lock"
        lock.parent.mkdir()
        states = lambda: [r["state"] for r in live.Antigravity().rows(NOW)]
        self.assertEqual(states(), ["running"])
        lock.touch()
        # Only Windows refuses to read a locked file.
        self.assertEqual(states(), [] if os.name == "nt" else ["running"])
        if os.name == "nt":
            import msvcrt

            with lock.open("r+b") as stream:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                self.assertEqual(states(), ["running"])

    @unittest.skipUnless(os.name == "nt", "Only Windows tells")
    def test_a_command_that_was_killed_while_it_asked(self):
        self.add("antigravity-cli", ("run", "", "", 5, 80, "", 1), ("child", "", "", 5, 80, "other", 1), ("other", "", "", 5, 80))
        for sid, steps in {"run": ((15, 3), (132, 9)), "child": ((132, 2),), "other": ((15, 3),)}.items():
            self.steps(sid, *steps, name="antigravity-cli")
        rows = lambda: [(r["id"][12:], r["state"], len(r.get("subs", ()))) for r in live.Antigravity().rows(NOW)]
        self.assertEqual(rows(), [("run", "waiting", 0), ("other", "done", 1)])
        for sid in ("run", "child"):
            lock = self.home / f".gemini/antigravity-cli/presence/{sid}.lock"
            lock.parent.mkdir(exist_ok=True)
            lock.touch()
        self.assertEqual(rows(), [("other", "done", 0)])

    def test_reading_leaves_nothing_behind(self):
        """A database that nobody has open has no write-ahead log, and must not get one."""
        self.add("antigravity", ("a", "", "", 90, 200))
        self.steps("a", (15, 3))
        folder = self.home / ".gemini/antigravity"
        for path in list(folder.glob("**/*.db")):
            database = sqlite3.connect(path)
            database.execute("PRAGMA journal_mode = wal")
            database.close()
        files = lambda: {path: path.read_bytes() for path in folder.glob("**/*") if path.is_file()}
        before = files()
        self.assertEqual(len(before), 2)
        self.assertEqual([r["state"] for r in live.Antigravity().rows(NOW)], ["done"])
        self.assertEqual(files(), before)

    def test_a_question_stays_until_it_is_answered(self):
        self.add("antigravity", ("asks", "Old question", "", 4000, 4100), ("works", "Silent", "", 4000, 4100, "", 1),
                 ("new", "", "", 5, 9, "", 1))
        self.steps("asks", (15, 3), (132, 9))
        self.steps("works", (15, 3), (132, 2))
        self.steps("new", (15, 3), (132, 2))
        reader = live.Antigravity()
        states = lambda: {r["id"][12:]: r["state"] for r in reader.rows(NOW)}
        with patch("bobu.proc.any_named", return_value=True):
            for _ in range(2):
                self.assertEqual(states(), {"asks": "waiting", "new": "running"})
        with patch("bobu.proc.any_named", return_value=False):
            self.assertEqual(states(), {"new": "running"})
        self.steps_done("asks")
        with patch("bobu.proc.any_named", return_value=True):
            self.assertEqual(states(), {"new": "running"})
            self.assertEqual(reader.asking, set())

    def test_how_far_it_looks_back(self):
        self.add("antigravity", ("asks", "", "", 86410, 86500), ("asked", "", "", 86390, 86500))
        for name in ("asks", "asked"):
            self.steps(name, (132, 9))
        # Not at a full minute.
        with patch("bobu.proc.any_named", return_value=True):
            self.assertEqual([r["id"] for r in live.Antigravity().rows(NOW + 5)], ["antigravity:asked"])

    def test_a_file_is_only_opened_again_after_a_change(self):
        self.add("antigravity", ("run", "Title", "", 9, 80, "", 1))
        self.steps("run", (15, 3))
        path = next(self.home.glob(".gemini/*/conversations/run.db"))
        database = sqlite3.connect(path)
        database.execute("CREATE TABLE gen_metadata (idx, data)")
        database.close()
        clock = patch("time.monotonic", return_value=5)
        moment = clock.start()
        self.addCleanup(clock.stop)
        reader, connect, opened = live.Antigravity(), sqlite3.connect, []
        states = lambda now=NOW: [r["state"] for r in reader.rows(now)]
        with patch("sqlite3.connect", side_effect=lambda name, **more: opened.append(name) or connect(name, **more)):
            # The first round looks further back than the others.
            for age, more in enumerate((True, True, False, False)):
                opened.clear()
                self.assertEqual((states(NOW + age), bool(opened)), (["running"], more))
            # However it looks, nothing is believed for long.
            moment.return_value += 10
            opened.clear()
            self.assertEqual((states(), bool(opened)), (["running"], True))
        # Both ways in which a program can write.
        for mode in ("delete", "wal"):
            writer = sqlite3.connect(path)
            writer.execute(f"PRAGMA journal_mode = {mode}")
            for status, state in ((9, "waiting"), (3, "running")) * 3:
                writer.execute("UPDATE steps SET status = ?", (status,))
                writer.commit()
                with self.subTest(mode=mode, status=status):
                    self.assertEqual(states(), [state])
            # While somebody else is writing.
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE steps SET status = 9")
            self.assertEqual(states(), ["running"])
            writer.rollback()
            writer.close()
        # Opened, written to and closed between two rounds, which leaves no log behind.
        for status, state in ((9, "waiting"), (3, "running")):
            for log in path.parent.glob("run.db-*"):
                log.unlink()
            states()
            time.sleep(0.05)
            writer = connect(path)
            writer.execute("UPDATE steps SET status = ?", (status,))
            writer.commit()
            writer.close()
            self.assertEqual(states(), [state])
        # Another file with the same name and just as many changes.
        for status in (9, 3):
            other = connect(self.home / f"{status}.db")
            other.execute("CREATE TABLE steps (idx, step_type, status)")
            other.execute("INSERT INTO steps VALUES (0, 15, ?)", (status,))
            other.commit()
            other.close()
        for status, state in ((9, "waiting"), (3, "running")):
            for log in path.parent.glob("run.db-*"):
                log.unlink()
            os.replace(self.home / f"{status}.db", path)
            self.assertEqual(states(), [state])

    def steps_done(self, sid):
        database = sqlite3.connect(next(self.home.glob(f".gemini/*/conversations/{sid}.db")))
        database.execute("UPDATE steps SET status = 3")
        database.commit()
        database.close()

    def test_a_finished_subagent_does_not_keep_its_parent_running(self):
        self.add("antigravity", ("run", "Title", "", 9, 80), ("child", "", "", 20, 80, "run"), ("between", "", "", 20, 80, "run"))
        self.steps("run", (15, 3))
        self.steps("child", (132, 3), (15, 3))
        self.steps("between", (15, 3), (132, 3))
        self.assertEqual([len(r["subs"]) for r in live.Antigravity().rows(NOW)], [1])


class GrokSessions(LocalCase):
    """In the forms that Grok Build 1.0.92 wrote."""

    ASK = [("permission_requested", {"tool_name": "run_terminal_command"})]
    ANSWER = [("permission_resolved", {"tool_name": "run_terminal_command", "decision": "allow", "wait_ms": 1})]
    QUESTION = [("tool_started", {"tool_name": "ask_user_question"}), *ASK, *ANSWER]
    CTRL_C = {"outcome": "cancelled", "cancellation_category": "mid_turn_abort", "cancellation_context": {"trigger": "ctrl_c"}}

    def setUp(self):
        super().setUp()
        self.root, self.active = self.home / ".grok", []

    def session(self, sid, *events, pid=None, opened=99, **summary):
        """Events are (type, age) or (type, fields), the latter 10 seconds old."""
        folder = self.root / "sessions/E%3A%5Cwork" / sid
        store.atomic_json(folder / "summary.json", {"info": {"id": sid}, "session_summary": "", "num_messages": 0, **summary})
        lines = [{"ts": iso(NOW - (more if type(more) is int else 10)), "type": kind, **({} if type(more) is int else more)}
                 for kind, more in events]
        if lines:
            (folder / "events.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        if pid != 0:
            self.active.append({"session_id": sid, "pid": pid or os.getpid(), "cwd": "E:\\work\\site",
                                "opened_at": time.strftime("%Y-%m-%dT%H:%M:%S.581514100Z", time.gmtime(NOW - opened))})
        store.atomic_json(self.root / "active_sessions.json", self.active)
        return folder

    def rows(self, reader=None):
        with patch("bobu.proc.process_started_at", lambda pid: NOW - 100 if pid == os.getpid() else None):
            return {r["id"][5:]: r for r in (reader or live.Grok()).rows(NOW) if r["state"] != "idle"}

    def test_states_and_times(self):
        start = "turn_started", 60
        ended = {"outcome": "completed"}
        self.session("run", start, *self.ASK, *self.ANSWER, generated_title="Fix it", current_model_id="grok-4.7")
        self.session("ask", start, *self.ASK)
        self.session("both", start, *self.ASK, *self.ASK, *self.ANSWER)
        self.session("question", start, *self.QUESTION)
        self.session("answered", start, *self.QUESTION, ("tool_completed", {"tool_name": "ask_user_question"}))
        self.session("done", start, ("turn_ended", ended))
        self.session("again", start, *self.ASK, ("turn_ended", ended), ("turn_started", 5))
        self.session("cancelled", start, *self.ASK, ("turn_ended", self.CTRL_C))
        self.session("error", start, ("turn_ended", {"outcome": "error"}))
        self.session("new")
        rows = self.rows()
        self.assertEqual({k: (r["state"], NOW - r["since"]) for k, r in rows.items()}, {
            "run": ("running", 60), "ask": ("waiting", 10), "both": ("waiting", 10), "question": ("waiting", 10),
            "answered": ("running", 60), "done": ("done", 10), "again": ("running", 5), "error": ("stopped", 10)})
        self.assertEqual((rows["run"]["title"], rows["ask"]["title"]), ("Fix it", "Grok · site"))
        self.assertEqual(rows["run"]["model"], "Grok 4.7")

    def test_only_open_interactive_sessions(self):
        self.session("dead", ("turn_started", 60), pid=2**31 - 5)
        self.session("reused", ("turn_started", 160), opened=200)
        self.session("closed", ("turn_started", 60), pid=0)
        self.session("script", ("turn_started", 60), session_kind="headless")
        # Killed during a turn and opened again.
        self.session("resumed", ("turn_started", 90), opened=50)
        self.assertEqual(self.rows(), {})

    def test_follows_a_growing_file(self):
        reader = live.Grok()
        folder = self.session("a", ("turn_started", 60))
        self.assertEqual(self.rows(reader)["a"]["state"], "running")
        with open(folder / "events.jsonl", "a", encoding="utf-8") as stream:
            stream.write('{"ts": "%s", "type": "turn_ended", ' % iso(NOW - 3))
            stream.flush()
            self.assertEqual(self.rows(reader)["a"]["state"], "running")
            stream.write('"outcome": "completed"}\n')
        self.assertEqual(self.rows(reader)["a"]["state"], "done")

    def test_running_subagents(self):
        folder = self.session("a", ("turn_started", 60))
        for name, *events in (("b", ("turn_started", 30)), ("c", ("turn_started", 30), ("turn_ended", {"outcome": "completed"}))):
            self.session(name, *events, pid=0, session_kind="subagent", session_summary=name)
            (folder / "subagents" / name).mkdir(parents=True)
        self.assertEqual(self.rows()["a"]["subs"], [{"source": "grok", "title": "b"}])

    def test_unknown_formats(self):
        def odd():
            reader = live.Grok()
            self.rows(reader)
            return reader.odd

        self.assertFalse(odd())
        self.session("new")
        self.assertFalse(odd())
        self.session("a", ("turn_started", 5))
        self.assertFalse(odd())
        self.session("b", num_messages=3)
        self.assertTrue(odd())
        self.active = []
        self.session("c", ("turn_begun", 5))
        self.assertTrue(odd())
        for content in ({"sessions": []}, [{"id": "a"}]):
            store.atomic_json(self.root / "active_sessions.json", content)
            self.assertTrue(odd())


class Grok2Sessions(LocalCase):
    """In the forms that Grok Build 2.0.25 wrote."""

    def setUp(self):
        super().setUp()
        self.root, self.reader = self.home / ".grok", live.Grok()
        self.host = self.root / "agent-host"
        self.append(self.root / "logs/unified.jsonl", {"ts": iso(NOW - 500), "src": "shell", "msg": "startup"})

    def append(self, path, *lines):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as stream:
            stream.writelines((line if isinstance(line, str) else json.dumps(line)) + "\n" for line in lines)
        os.utime(path, (NOW - 7, NOW - 7))

    def session(self, sid="a"):
        store.atomic_json(self.host / f"sessions/{sid}/meta.json", {"sessionId": sid, "title": f"Title {sid}"})
        store.atomic_json(self.root / "active_sessions.json", [
            {"session_id": sid, "pid": os.getpid(), "cwd": "E:\\work", "opened_at": iso(NOW - 99)[:-1] + ".581514100Z"}])

    def turn(self, age, outcome=None, sid="a"):
        self.append(self.root / "logs/unified.jsonl", {
            "ts": iso(NOW - age), "src": "grok-pager", "sid": sid, "ctx": {"turn_id": "t", **({"outcome": outcome} if outcome else {})},
            "msg": f"agent-host live turn {'settled' if outcome else 'started'}"})

    def daemon(self, *lines):
        self.append(self.host / f"daemon-logs/daemon-{os.getpid()}-a1e5.log", *lines)

    def tool(self, name, step="start", call="c1"):
        self.daemon("chat-inference/tool-call: nal.tool_call.%s %s" % (step, json.dumps({"harnessToolName": name, "toolCallId": call})))

    def row(self, now=NOW):
        with patch("bobu.proc.process_started_at", lambda pid: NOW - 100):
            return next(((r["state"], now - r["since"], len(r.get("subs", ()))) for r in self.reader.rows(now) if r["state"] != "idle"), None)

    def test_turns(self):
        self.session()
        self.assertEqual((self.row(), self.reader.odd), (None, False))
        for age, outcome, expected in ((60, None, ("running", 60, 0)), (50, "Completed", ("done", 50, 0)), (40, None, ("running", 40, 0)),
                                       (30, "Interrupted", None), (20, None, ("running", 20, 0)), (10, "Failed", ("stopped", 10, 0))):
            with self.subTest(age=age):
                self.turn(age, outcome)
                self.assertEqual(self.row(), expected)
        with patch("bobu.proc.process_started_at", lambda pid: NOW - 100):
            self.assertEqual(next(self.reader.rows(NOW))["title"], "Title a")

    def test_approvals_and_questions(self):
        self.session()
        self.turn(60)
        running, waiting = ("running", 60, 0), ("waiting", 7, 0)
        ask = 'permissions-service: Shell permissions: requesting shell approval {"toolCallId":"c1"}'
        self.tool("Shell")
        self.assertEqual(self.row(), running)
        self.daemon(ask)
        self.assertEqual(self.row(), waiting)
        self.daemon('local-exec:shell-stream: Shell stream: approval gate allowed command {"toolCallId":"c1"}')
        self.assertEqual(self.row(), running)
        self.tool("Shell", "success")
        for name in ("AskQuestion", "Write"):
            self.tool(name)
            self.assertEqual(self.row(), waiting)
            self.tool(name, "success")
            self.assertEqual(self.row(), running)
        # Cut off while it waited; the next turn starts afresh.
        self.daemon(ask, 'agent-host:storage: Turn terminal blob reads {"sessionId":"a"}')
        self.assertEqual(self.row(), running)

    def test_a_quick_tool_only_waits_when_it_takes_long(self):
        self.session()
        self.turn(60)
        self.tool("Write")
        self.assertEqual(self.row(NOW - 6)[0], "running")
        self.assertEqual(self.row(NOW - 4)[0], "waiting")

    def test_running_subagents(self):
        self.session()
        self.turn(60)
        self.tool("Task", call="x")
        self.tool("Task", call="y")
        self.assertEqual(self.row(), ("running", 60, 2))
        self.daemon('task-tool: Subagent model resolved {"toolId":"y","modelId":"grok-4.7-build-fast"}')
        (self.host / "sessions/a/grok-session-model").write_text("grok-4.7\n", encoding="utf-8")
        with patch("bobu.proc.process_started_at", lambda pid: NOW - 100):
            found = next(self.reader.rows(NOW))
        self.assertEqual((found["model"], [sub.get("model") for sub in found["subs"]]), ("Grok 4.7", [None, "Grok 4.7 Build Fast"]))
        self.tool("Task", "success", call="x")
        self.assertEqual(self.row(), ("running", 60, 1))

    def test_context(self):
        self.session()
        self.turn(60)

        def context(used):
            self.daemon("[debug] @anysphere/agent: Setting token details for client token ring "
                        + json.dumps({"modelName": "grok-4.7", "usedTokens": used, "maxTokens": 256000}))
            with patch("bobu.proc.process_started_at", lambda pid: NOW - 100):
                return next(self.reader.rows(NOW))["context"]

        self.assertEqual(context(27590), {"used": 28000, "line": 218000})
        # Its subagents write the same lines.
        self.tool("Task")
        self.assertEqual(context(5000)["used"], 28000)
        self.tool("Task", "success")
        self.assertEqual(context(31000)["used"], 31000)

    def test_unknown_formats(self):
        self.session()
        asked = self.host / "sessions/a/grok-last-active-at"
        # Before the part of the log that is read.
        asked.write_text(iso(NOW - 900)[:-1] + ".370222100+00:00", encoding="utf-8")
        self.assertEqual((self.row(), self.reader.odd), (None, False))
        asked.write_text(iso(NOW - 60)[:-1] + ".370222100+00:00", encoding="utf-8")
        self.assertEqual((self.row(), self.reader.odd), (None, True))


class ReportedRuns(LocalCase):
    def run_file(self, name, **data):
        store.atomic_json(self.root / f"runs/{name}.json", {"title": name, "by": "Review", "pid": os.getpid(), **data})

    def rows(self, reader, now):
        return {r["id"][4:]: (r["state"], now - r["since"]) for r in reader.rows(now)}

    def test_states(self):
        now, gone = int(time.time()) + 5, 2**31 - 5
        self.run_file("run", started=now - 1)
        self.run_file("ok", started=now - 90, ended=now - 5, ok=True)
        self.run_file("bad", started=now - 90, ended=now - 5, ok=False)
        self.run_file("old", started=now - 900, ended=now - 700, ok=False)
        self.run_file("cut", started=now - 60, pid=gone)
        self.run_file("long ago", started=now - 9000, pid=gone)
        self.run_file("reused", started=now - 86400 * 30)
        self.run_file("broken", started="x")
        reader = live.Runs()
        self.assertEqual(self.rows(reader, now), {"run": ("running", 1), "bad": ("failed", 5), "cut": ("lost", 60)})
        row = next(r for r in reader.rows(now) if r["state"] == "running")
        self.assertEqual((row["source"], row["title"], row["by"]), ("run", "run", "Review"))

    def test_a_long_run_that_is_cut_off_counts_from_then(self):
        now, reader = int(time.time()) + 5, live.Runs()
        self.run_file("a", started=now)
        self.rows(reader, now)
        with patch.object(proc, "process_started_at", return_value=None):
            self.assertEqual(self.rows(reader, now + 5000), {"a": ("lost", 0)})
        self.assertEqual(self.rows(reader, now + 5100), {"a": ("lost", 100)})
        self.assertEqual(self.rows(reader, now + 5700), {})

    def test_its_session_is_not_listed_twice(self):
        now = int(time.time()) + 5
        self.run_file("a", started=now, session="s1")
        self.run_file("long over", started=now - 9000, ended=now - 8000, ok=True, session="s2")
        store.atomic_json(self.root / "runs/broken.json", {"session": "s2"})
        reader = live.Live()
        reader.sources[1:] = [type("Other", (), {"rows": lambda self, now: [
            live.row("codex", "s1", "", "running", NOW), live.row("codex", "s2", "", "running", NOW)]})()]
        self.assertEqual({r["id"] for r in reader.rows()}, {"run:a", "codex:s2"})


    def report(self, name, **data):
        store.atomic_json(self.root / f"runs/{name}.json", {"title": "Job", "pid": os.getpid(), "started": time.time(), **data})

    def test_a_file_can_be_used_again(self):
        reader = live.Live()
        states = lambda: [r["state"] for r in reader.rows()]
        self.report("job")
        self.assertEqual(states(), ["running"])
        self.report("job", pid=2**31 - 5)
        self.assertEqual(states(), ["lost"])
        self.report("job")
        self.assertEqual(states(), ["running"])
        (self.root / "runs/job.json").unlink()
        self.assertEqual((states(), reader.runs.known), ([], {}))

    def test_odd_files_do_not_stop_the_others(self):
        self.report("same", session="same")
        self.report("list", session=["x"])
        self.report("mark")
        path = self.root / "runs/mark.json"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        self.assertEqual({r["id"] for r in live.Live().rows()}, {"run:same", "run:list", "run:mark"})


class Subagents(LocalCase):
    def test_when_a_program_began(self):
        with patch("bobu.proc._table", return_value={os.getpid(): (1, "Agy.exe"), 2: (1, "agy"), 3: (1, "code.exe")}), \
                patch("bobu.proc.process_started_at", {os.getpid(): 70, 2: 50, 3: 9}.get):
            self.assertEqual(proc.oldest(("antigravity", "agy")), 50)
            self.assertIsNone(proc.oldest("grok"))
        with patch("bobu.proc._table", side_effect=OSError):
            self.assertIsNone(proc.oldest("agy"))

    def test_claude_lists_the_unfinished_ones(self):
        folder = self.home / ".claude/projects/site"
        for name, age, extra in (("a", 5, {}), ("b", 5, {"finished": True}), ("c", 5000, {})):
            path = folder / f"s1/subagents/agent-{name}.meta.json"
            store.atomic_json(path, {"description": name, **extra})
            os.utime(path, (NOW - age, NOW - age))
        (folder / "s1.jsonl").write_text("{}\n", encoding="utf-8")
        store.atomic_json(self.home / ".claude/sessions/1.json", {
            "pid": os.getpid(), "sessionId": "s1", "status": "idle", "statusUpdatedAt": (NOW - 5000) * 1000})
        # The session itself went idle long ago, but a background subagent still works.
        rows = live.Live().rows(NOW)
        self.assertEqual([(r["state"], r["subs"]) for r in rows], [("running", [{"source": "claude", "title": "a"}])])

    def nested(self, callers, *rows):
        reader = live.Live()
        run = {**live.row("run", "x", "Review", "running", NOW - 5), "by": "Review · GPT"}
        reader.runs.known["x"], reader.claude.pids = {"callers": callers}, {7: "claude:a"}
        reader.sources = [type("Fake", (), {"rows": lambda self, now: [run, *rows]})()]
        return {r["id"]: (r["state"], len(r.get("subs", ()))) for r in reader.rows(NOW)}

    def test_a_reported_run_belongs_to_the_session_that_started_it(self):
        claude = live.row("claude", "a", "", "idle", NOW - 900)
        old, new, later = (live.row("antigravity", k, "", "running", NOW - age) for k, age in (("old", 90), ("new", 30), ("later", 1)))
        self.assertEqual(self.nested([(9, "bash.exe"), (7, "claude.exe"), (8, "agy.exe")], dict(claude), dict(new)),
                         {"claude:a": ("running", 1), "antigravity:new": ("running", 0)})
        self.assertEqual(self.nested([(8, "agy.exe")], old, new, later),
                         {"antigravity:old": ("running", 0), "antigravity:new": ("running", 1), "antigravity:later": ("running", 0)})
        self.assertEqual(self.nested([(9, "explorer.exe")], dict(claude)), {"run:x": ("running", 0)})

    def started(self, processes, *rows, runs=None):
        """The processes are pid: (program, start, parent), like those of the real system."""
        reader = live.Live()
        reader.claude.pids, reader.runs.known = {7: "claude:a"}, runs or {}
        reader.sources = [type("Fake", (), {"rows": lambda self, now: [dict(r) for r in rows]})()]
        table = {pid: (parent, name) for pid, (name, _, parent) in processes.items()}
        with patch.object(live.proc, "_table", lambda: table), \
                patch.object(live.proc, "process_started_at", lambda pid: processes[pid][1] if pid in processes else None):
            return {r["id"]: [sub["source"] for sub in r.get("subs", ())] for r in reader.rows(NOW)}

    def test_an_agent_started_as_a_command_belongs_to_who_started_it(self):
        claude = live.row("claude", "a", "", "running", NOW - 900)
        def script(name, age):
            return {**live.row("codex", name, "", "running", NOW - age), "process": ("codex", NOW - age)}
        one, two, print_ = script("one", 50), script("two", 49), {**live.row("claude", "p", "", "running", NOW - 40), "process": 22}
        own = {7: ("claude.exe", NOW - 5000, 1), 8: ("bash.exe", NOW - 99, 7), 20: ("codex.exe", NOW - 52, 8),
               21: ("codex.exe", NOW - 51, 8), 22: ("claude.exe", NOW - 42, 8)}
        self.assertEqual(self.started(own, claude, one, two, print_), {"claude:a": ["claude", "codex", "codex"]})
        gemini = {**live.row("antigravity", "g", "", "running", NOW - 40), "process": ("agy", NOW - 40)}
        self.assertEqual(self.started({**own, 24: ("agy.exe", NOW - 42, 8), 4: ("agy.exe", NOW - 9000, 1)}, claude, gemini), {"claude:a": ["antigravity"]})
        # Started by hand, or by a process that is gone.
        self.assertEqual(self.started({**own, 8: ("bash.exe", NOW - 99, 3)}, claude, one), {"claude:a": [], "codex:one": []})
        self.assertEqual(self.started({7: own[7]}, claude, one), {"claude:a": [], "codex:one": []})
        # Codex itself started one, and that one another. A third belongs to Claude.
        app = {**own, 5: ("codex.exe", NOW - 9000, 1), 21: ("codex.exe", NOW - 51, 20), 20: ("codex.exe", NOW - 90, 5), 23: ("codex.exe", NOW - 70, 8)}
        chat = live.row("codex", "chat", "", "running", NOW - 95)
        self.assertEqual(self.started(app, claude, chat, script("one", 89), two, script("three", 69)),
                         {"claude:a": ["codex"], "codex:chat": ["codex", "codex"]})

    def test_a_script_started_from_git_bash(self):
        # claude > bash > (gone) > sh > node > codex
        table = {7: (1, "claude.exe"), 8: (7, "bash.exe"), 10: (99, "sh.exe"), 11: (10, "node.exe"), 20: (11, "codex.exe")}
        listed = b"""      PID    PPID    PGID     WINPID   TTY         UID    STIME COMMAND
     1406       1    1406          8  ?         197609 23:41:24 /usr/bin/bash
S    1411    1406    1406         11  ?         197609 23:41:29 /c/Program Files/nodejs/node
"""
        with patch.object(proc, "_table", lambda: table), patch.object(proc, "process_started_at", lambda pid: pid if pid in table else None), \
                patch.object(proc, "_program", lambda pid: str(self.home / "sh.exe")), patch.object(proc.sys, "platform", "win32"), \
                patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, listed)) as run:
            # Some other ps is not asked.
            (self.home / "ps.exe").touch()
            self.assertEqual([pid for pid, _ in proc.ancestors(20)], [11, 10])
            (self.home / "msys-2.0.dll").touch()
            self.assertEqual([pid for pid, _ in proc.ancestors(20)], [11, 10, 8, 7])
            # The feed always waits for its own input, and this ps would hang on it.
            self.assertIs(run.call_args.kwargs.get("stdin"), subprocess.DEVNULL)

    def test_a_report_stands_for_the_agent_behind_it(self):
        claude = live.row("claude", "a", "", "running", NOW - 900)
        run = {**live.row("run", "x", "Review", "running", NOW - 50), "by": "GPT"}
        codex = {**live.row("codex", "one", "", "running", NOW - 45), "process": ("codex", NOW - 45)}
        processes = {7: ("claude.exe", NOW - 5000, 1), 9: ("python.exe", NOW - 51, 7), 20: ("codex.exe", NOW - 48, 9)}
        known = {"x": {"is": (9, NOW - 50), "alive": True, "lost": None, "callers": [(7, "claude.exe")]}}
        self.assertEqual(self.started(processes, claude, run, codex, runs=known), {"claude:a": ["run"]})

    def test_ancestors_of_a_real_process(self):
        child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        try:
            self.assertIn(os.getpid(), [pid for pid, _ in proc.ancestors(child.pid)])
        finally:
            child.communicate(b"\n")
        self.assertEqual(proc.ancestors(2**31 - 5), [])


class Models(LocalCase):
    def test_names(self):
        for value, name in {"claude-opus-5-6": "Opus 5.6", "claude-haiku-5-5-20260901": "Haiku 5.5", "claude-sonnet-5-6[1m]": "Sonnet 5.6",
                            "haiku": "Haiku", "gpt-6.3-astra": "GPT 6.3 Astra", "gpt-5.1-codex-max": "GPT 5.1 Codex Max", "x-ai/grok-4.7": "Grok 4.7", "deepseek-v4-pro[1m]": "DeepSeek V4 Pro",
                            "<synthetic>": None, "": None, None: None, 5: None}.items():
            self.assertEqual(transcript.model_name(value), name)
        for value, name in {"claude-opus-5-5-high": "Opus 5.5", "gemini-4-neon": "Gemini 4 Neon", "gemini-4-neon-t": "Gemini 4 Neon",
                            "gemini-4-hydrogen-tiered-high": "Gemini 4 Hydrogen"}.items():
            self.assertEqual(transcript.model_name(value, effort=True), name)

    def test_claude_and_its_subagents(self):
        folder = self.home / ".claude/projects/site"
        for name, model in (("a", "claude-haiku-5-5"), ("b", None)):
            store.atomic_json(folder / f"s1/subagents/agent-{name}.meta.json", {"description": name, "model": "sonnet"})
            if model:
                line = {"type": "assistant", "isSidechain": True, "message": {"model": model}}
                (folder / f"s1/subagents/agent-{name}.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
            for file in (folder / "s1/subagents").iterdir():
                os.utime(file, (NOW - 5, NOW - 5))
        lines = [{"type": "assistant", "message": {"model": model}} for model in ("claude-sonnet-5-6", "claude-opus-5-6", "<synthetic>")]
        (folder / "s1.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        store.atomic_json(self.home / ".claude/sessions/1.json", {
            "pid": os.getpid(), "sessionId": "s1", "status": "busy", "statusUpdatedAt": NOW * 1000})
        found = next(live.Claude().rows(NOW))
        self.assertEqual(found["model"], "Opus 5.6")
        self.assertEqual([sub["model"] for sub in found["subs"]], ["Haiku 5.5", "Sonnet"])

    def test_codex_also_before_the_tail(self):
        folder = self.home / time.strftime(".codex/sessions/%Y/%m/%d", time.localtime(NOW))
        folder.mkdir(parents=True)
        for pad in (0, live.TAIL):
            with self.subTest(pad=pad):
                lines = [{"type": "session_meta", "payload": {"id": "x", "source": "vscode"}},
                         {"timestamp": iso(NOW - 9), "type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
                         {"timestamp": iso(NOW - 9), "type": "noise", "payload": {"text": "x" * pad}},
                         {"timestamp": iso(NOW - 8), "type": "event_msg", "payload": {"type": "task_started"}}]
                (folder / "rollout-1.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
                self.assertEqual(next(live.Codex().rows(NOW))["model"], "GPT 6.3 Astra")

    def test_antigravity(self):
        def part(number, data):
            size = len(data)
            return bytes([number << 3 & 127 | 130, number >> 4]) + bytes([size & 127 | 128, size >> 7]) + data

        def varint(value):
            return bytes([value & 127 | 128]) + varint(value >> 7) if value > 127 else bytes([value])

        path = self.home / "a.db"
        database = sqlite3.connect(path)
        database.execute("CREATE TABLE gen_metadata (idx, data)")
        reader = live.Antigravity()

        def model():
            reader.files.look_again()
            return reader.answer(path)[0]

        self.assertIsNone(model())
        for idx, name in enumerate(("gemini-4-neon", "claude-opus-5-5-high")):
            data = b"\x10\x05" + part(1, b"\x08\x96\x01" + part(3, b"x" * 300) + part(19, name.encode()) + part(21, b"Shown"))
            database.execute("DELETE FROM gen_metadata")
            database.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, data))
            database.commit()
            self.assertEqual(model(), ("Gemini 4 Neon", "Opus 5.5")[idx])
        # The newest one counts, unless it is huge.
        for idx, name, size in ((2, "gemini-4-neon", 400), (3, "claude-opus-5-5-high", 2_000_000)):
            pad = part(3, b"x" * 300) * (size // 300)
            data = b"\x0a" + varint(len(pad + part(19, name.encode()))) + pad + part(19, name.encode())
            database.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, data))
            database.commit()
            self.assertEqual(model(), "Gemini 4 Neon")
        for broken in (b"\x0a\xff", b"text", None):
            database.execute("INSERT INTO gen_metadata VALUES (9, ?)", (broken,))
            database.commit()
            live.Antigravity().answer(path)
        database.close()

    def test_a_reported_run_takes_it_from_its_session(self):
        reader = live.Live()
        started = proc.process_started_at(os.getpid())
        store.atomic_json(self.root / "runs/r.json", {"title": "Review", "by": "GPT", "pid": os.getpid(), "started": started + 1, "session": "x"})
        done = live.row("codex", "x", "", "running", NOW, model="GPT 6.3 Astra")
        reader.sources = [reader.runs, type("Fake", (), {"rows": lambda self, now: [dict(done)]})()]
        with patch("bobu.proc.ancestors", return_value=[]):
            found, = reader.rows(started + 5)
        self.assertEqual((found["id"], found["model"], "session" in found), ("run:r", "GPT 6.3 Astra", False))

    def test_a_reported_run_can_name_it(self):
        started = proc.process_started_at(os.getpid())
        for given, shown in (("gpt-6.1-terra", "GPT 6.1 Terra"), ("Opus 5.6", "Opus 5.6"), (7, None)):
            store.atomic_json(self.root / "runs/r.json", {"title": "Review", "pid": os.getpid(), "started": started + 1, "model": given})
            found, = live.Runs().rows(started + 5)
            self.assertEqual(found.get("model"), shown)


class Context(LocalCase):
    """How many tokens a conversation holds, and at how many it is compacted."""

    def claude(self, *lines, settings=None, reader=None):
        path = self.home / ".claude/projects/p/s.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        store.atomic_json(self.home / ".claude/settings.json", settings or {})
        store.atomic_json(self.home / ".claude/sessions/1.json", {
            "pid": os.getpid(), "sessionId": "s", "status": "busy", "statusUpdatedAt": NOW * 1000})
        return next((reader or live.Claude()).rows(NOW)).get("context")

    @staticmethod
    def answer(used, model="claude-opus-5-6", **extra):
        usage = {"input_tokens": 2, "cache_read_input_tokens": used - 1502, "cache_creation_input_tokens": 1000, "output_tokens": 500,
                 "service_tier": "standard"}
        return {"type": "assistant", "message": {"model": model, "usage": usage}, **extra}

    def test_claude(self):
        compacted = {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 366000, "postTokens": 31000}}
        self.assertIsNone(self.claude({"type": "assistant", "message": {"model": "claude-opus-5-6"}}))
        for lines, expected in (
                ([self.answer(9000), self.answer(216400)], 216000),
                ([self.answer(216400), self.answer(9000, isSidechain=True), self.answer(9000, "<synthetic>")], 216000),
                ([self.answer(366000), compacted], 31000),
                ([compacted, self.answer(45000)], 45000)):
            self.assertEqual(self.claude(*lines), {"used": expected, "line": 367000})
        # Pushed out of the tail by one huge record.
        reader = live.Claude()
        self.claude(self.answer(50000), reader=reader)
        self.assertEqual(self.claude({"type": "user", "message": {"content": "x" * 300_000}}, reader=reader)["used"], 50000)

    def test_where_claude_compacts(self):
        for model, used, settings, line in (
                ("claude-haiku-5-5-20260901", 50000, {}, 367000),
                ("claude-opus-4-6", 50000, {}, 167000),
                ("claude-opus-4-6", 250000, {}, 967000),
                # Resumed when it was already longer.
                ("claude-opus-5-6", 450000, {}, 967000),
                ("claude-opus-5-6", 50000, {"autoCompactWindow": 200000}, 167000),
                ("claude-opus-5-6", 50000, {"autoCompactWindow": 200000, "modelSettings": {"claude-opus-5-6": {"autoCompactWindow": 1000000}}}, 967000),
                ("claude-opus-5-6", 50000, {"autoCompactWindow": 200000, "env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "500k"}}, 467000),
                ("claude-opus-4-6", 50000, {"autoCompactWindow": 500000}, 167000),
                ("claude-opus-5-6", 50000, {"env": {"CLAUDE_CODE_DISABLE_1M_CONTEXT": "1"}}, 167000),
                ("claude-opus-5-6", 50000, {"autoCompactWindow": 500000, "env": {"CLAUDE_CODE_DISABLE_1M_CONTEXT": "1"}}, 167000),
                ("claude-opus-5-6", 50000, {"autoCompactEnabled": False}, None),
                ("claude-opus-5-6", 50000, {"env": {"DISABLE_AUTO_COMPACT": "1"}}, None),
                ("claude-opus-5-6", 50000, {"env": [], "modelSettings": 1, "autoCompactWindow": "auto"}, 367000),
                ("deepseek-v4-pro", 50000, {}, None)):
            with self.subTest(model=model, used=used, settings=settings):
                self.assertEqual(self.claude(self.answer(used, model), settings=settings), {"used": used, **({"line": line} if line else {})})

    def test_the_rest_of_the_settings_is_not_kept(self):
        reader = live.Claude()
        settings = {"env": {"ANTHROPIC_API_KEY": "secret", "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "500k"}, "apiKeyHelper": "secret",
                    "modelSettings": {"claude-opus-5-6": {"other": "secret"}}}
        self.assertEqual(self.claude(self.answer(50000), settings=settings, reader=reader)["line"], 467000)
        self.assertNotIn("secret", str(reader.settings.files))

    def test_settings_that_were_emptied(self):
        reader = live.Claude()
        self.assertNotIn("line", self.claude(self.answer(50000), settings={"autoCompactEnabled": False}, reader=reader))
        self.assertEqual(self.claude(self.answer(50000), settings={}, reader=reader)["line"], 367000)

    def test_codex(self):
        folder = self.home / time.strftime(".codex/sessions/%Y/%m/%d", time.localtime(NOW))
        folder.mkdir(parents=True)

        def context(*sizes):
            lines = [{"type": "session_meta", "payload": {"id": "x", "source": "vscode"}},
                     {"timestamp": iso(NOW - 9), "type": "event_msg", "payload": {"type": "task_started"}}]
            lines += [{"timestamp": iso(NOW - 8), "type": "event_msg", "payload": {"type": "token_count", "rate_limits": None, "info": info}}
                      for info in sizes]
            (folder / "rollout-1.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
            return next(live.Codex().rows(NOW)).get("context")

        info = {"total_token_usage": {"total_tokens": 900000}, "last_token_usage": {"total_tokens": 121400}, "model_context_window": 258400}
        self.assertIsNone(context())
        self.assertEqual(context(info, None), {"used": 121000, "line": 245000})
        # It knows no window for models of others.
        unknown = {"last_token_usage": {"total_tokens": 41000}, "model_context_window": None}
        self.assertEqual(context(unknown), {"used": 41000})
        self.assertEqual(context(info, unknown), {"used": 41000})
        (self.home / ".codex/config.toml").write_text('model = "x"\nmodel_auto_compact_token_limit = 200_000\n', encoding="utf-8")
        self.assertEqual(context(info), {"used": 121000, "line": 200000})
        self.assertEqual(context(unknown), {"used": 41000, "line": 200000})

    def test_antigravity(self):
        def number(key, value):
            return varint(key << 3) + varint(value)

        def part(key, data):
            return varint(key << 3 | 2) + varint(len(data)) + data

        def varint(value):
            return bytes([value & 127 | 128]) + varint(value >> 7) if value > 127 else bytes([value])

        path = self.home / "a.db"
        database = sqlite3.connect(path)
        database.execute("CREATE TABLE gen_metadata (idx, data)")
        reader = live.Antigravity()
        usage, limits = number(2, 3321) + number(3, 90) + number(5, 160347), part(10, number(1, 9) + number(4, 512000))
        for idx, request in enumerate((part(4, usage) + part(9, limits), b"", part(4, usage))):
            database.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, part(1, request)))
            database.commit()
            reader.files.look_again()
            # An answer without numbers changes nothing.
            self.assertEqual(reader.answer(path)[1], (163668, 512000 if idx < 2 else 0))
        database.close()
        self.assertEqual(live.row("antigravity", "x", "", "running", NOW, (), None, (163668, 0))["context"], {"used": 164000})

    def test_grok_1(self):
        folder = self.home / ".grok/sessions/w/a"
        store.atomic_json(folder / "summary.json", {"current_model_id": "grok-4.7"})
        store.atomic_json(folder / "signals.json", {"contextTokensUsed": 64000, "contextWindowTokens": 256000})
        models = self.home / ".grok/models_cache.json"
        for known, line in (({}, 217600), ({"models": {"grok-4.7": {"info": {"auto_compact_threshold_percent": 80}}}}, 204800)):
            store.atomic_json(models, known)
            self.assertEqual(live.Grok().session("a").context, (64000, line))

    def test_a_reported_run_takes_it_from_its_session(self):
        reader = live.Live()
        started = proc.process_started_at(os.getpid())
        store.atomic_json(self.root / "runs/r.json", {"title": "Review", "pid": os.getpid(), "started": started + 1, "session": "x"})
        work = live.row("codex", "x", "", "running", NOW, context=(121400, 450000))
        reader.sources = [reader.runs, type("Fake", (), {"rows": lambda self, now: [dict(work)]})()]
        with patch("bobu.proc.ancestors", return_value=[]):
            found, = reader.rows(started + 5)
        self.assertEqual((found["id"], found["context"]), ("run:r", {"used": 121000, "line": 450000}))


class UnknownFormats(LocalCase):
    def odd(self, source):
        list(source.rows(NOW))
        return bool(source.odd)

    def test_claude(self):
        path = self.home / ".claude/sessions/1.json"
        good = {"pid": os.getpid(), "sessionId": "a", "status": "idle", "statusUpdatedAt": NOW * 1000}
        for change, odd in (({}, False), ({"status": "resting"}, True), ({"statusUpdatedAt": "now"}, True), ({"sessionId": None}, True),
                            ({"status": None, "entrypoint": "sdk-cli"}, False), ({"status": "resting", "pid": 2**31 - 5}, False)):
            with self.subTest(change=change):
                store.atomic_json(path, {**good, **change})
                self.assertEqual(self.odd(live.Claude()), odd)

    def test_codex_goes_by_the_newest_session(self):
        folder = self.home / time.strftime(".codex/sessions/%Y/%m/%d", time.localtime(NOW))
        folder.mkdir(parents=True)
        meta = '{"type": "session_meta", "payload": {"id": "x", "source": "vscode"}}\n'
        event = '{"timestamp": "%s", "type": "event_msg", "payload": {"type": "%s"}}\n'
        reader = live.Codex()
        for name, text, odd in (("1", '{"payload": ["x"]}\n', True), ("2", meta + event % (iso(NOW - 9), "task_started"), False),
                                ("3", meta, False), ("4", meta + event % (iso(NOW - 9), "turn_begun"), True),
                                ("5", meta + event % ("today", "task_started"), True), ("6", '{"id": "x"}\n', True),
                                ("7", meta + event % (iso(NOW - 9), "task_started"), False),
                                ("8", meta.replace('"vscode"', '{"subagent": {"other": "guardian"}}') + event % (iso(NOW - 9), "applied"), False)):
            with self.subTest(name=name):
                (folder / f"rollout-{name}.jsonl").write_text(text, encoding="utf-8")
                self.assertEqual(self.odd(reader), odd)

    def test_antigravity(self):
        index = self.home / ".gemini/antigravity/conversation_summaries.db"
        (index.parent / "conversations").mkdir(parents=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(NOW - 5))

        def write(path, *statements):
            path.unlink(missing_ok=True)
            database = sqlite3.connect(path)
            for statement in statements:
                database.execute(statement)
            database.commit()
            database.close()

        columns = ("conversation_id, title, workspace_uris, source, last_modified_time, last_user_input_time, not_fully_idle, "
                   "parent_conversation_id, agent_name")
        add = f"INSERT INTO conversation_summaries VALUES ('a', 't', '', '', '{stamp}', '{stamp}', 0, '', '')"
        write(index, f"CREATE TABLE conversation_summaries ({columns})", add)
        self.assertTrue(self.odd(live.Antigravity()))
        for steps, odd in ((("CREATE TABLE steps (idx, step_type, status)", "INSERT INTO steps VALUES (0, 15, 3)"), False),
                           (("CREATE TABLE steps (idx, step_type, status)", "INSERT INTO steps VALUES (0, 15, 77)"), True),
                           (("CREATE TABLE moves (idx)",), True)):
            with self.subTest(steps=steps):
                write(index.parent / "conversations/a.db", *steps)
                self.assertEqual(self.odd(live.Antigravity()), odd)
        write(index, "CREATE TABLE conversation_summaries (id)")
        self.assertTrue(self.odd(live.Antigravity()))

    def test_only_reported_when_it_lasts(self):
        reader = live.Live()
        source = type("Fake", (), {"name": "claude", "odd": True, "rows": lambda self, now: []})()
        reader.sources = [source]
        found = []
        for age, odd in ((0, True), (59, True), (60, True), (61, False), (62, True)):
            source.odd = odd
            reader.rows(NOW + age)
            found.append(reader.unreadable(NOW + age))
        self.assertEqual(found, [[], [], ["claude"], [], []])


class Feed(LocalCase):
    def test_one_broken_source_keeps_the_others(self):
        self.assertEqual(live.Live().rows(NOW), [])
        reader = live.Live()
        good = live.row("claude", "a", "A", "running", NOW)
        broken = type("Broken", (), {"rows": lambda self, now: (_ for _ in ()).throw(KeyError("x"))})()
        fine = type("Fine", (), {"rows": lambda self, now: [good]})()
        reader.sources = [broken, fine]
        self.assertEqual(reader.rows(NOW), [good])

    def test_quotas_take_the_newest_and_empty_finished_weeks(self):
        pool = lambda left, resets=None: {"left": left, "resets": resets}
        saved = {"claude": ({"claude": pool(40, NOW - 1)}, NOW - 9), "codex": ({"codex": pool(60)}, NOW - 100),
                 "antigravity": ({"antigravity": pool(80, NOW + 9), "antigravity_claude": pool(10, NOW - 9)}, NOW)}
        merged = feed.merge(saved, (pool(75), NOW - 5), NOW)
        self.assertEqual(merged, {"claude": ({"claude": None}, NOW - 9), "codex": ({"codex": pool(75)}, NOW - 5),
                                  "antigravity": ({"antigravity": pool(80, NOW + 9), "antigravity_claude": None}, NOW)})
        self.assertEqual(feed.merge(saved, (pool(75), NOW - 500), NOW)["codex"], saved["codex"])
        # Read again without a login that has one.
        self.assertEqual(feed.merge({"codex": ({}, NOW)}, (pool(75), NOW - 500), NOW), {"codex": ({}, NOW)})
        self.assertEqual(feed.merge(saved, None, NOW + 15 * 86400), {})

    def test_status_lists_every_pool(self):
        for provider, pools in {"codex": {"codex": {"left": 5, "resets": None}},
                                "antigravity": {"antigravity": {"left": 1, "resets": NOW + 5},
                                                "antigravity_claude": {"left": 2, "resets": NOW + 5}}}.items():
            store.atomic_json(quota.path(provider), {"at": NOW, "pools": pools})
        store.atomic_json(quota.path("claude"), {"at": NOW, "pools": {"claude": {"left": 500}}})
        state, _ = feed.snapshot(live.Live(), NOW)
        self.assertEqual({k: v["left"] for k, v in state["quota"].items()},
                         {"codex": 5, "antigravity": 1, "antigravity_claude": 2})
        reader = live.Live()
        reader.hidden = ["antigravity"]
        self.assertEqual(list(feed.snapshot(reader, NOW)[0]["quota"]), ["codex"])

    def test_lists_only_the_agents_in_use(self):
        reader = live.Live()
        self.assertEqual(reader.agents(), [])
        (self.home / ".codex/sessions").mkdir(parents=True)
        self.assertEqual(reader.agents(), ["codex"])
        (self.home / ".claude/projects").mkdir(parents=True)
        index = self.home / ".gemini/antigravity-cli/conversation_summaries.db"
        index.parent.mkdir(parents=True)
        index.touch()
        for sessions in (".grok/sessions", ".grok/agent-host/sessions"):
            (self.home / sessions).mkdir(parents=True)
            self.assertEqual(reader.agents(), ["claude", "codex", "antigravity", "grok"])
            shutil.rmtree(self.home / ".grok")

    def test_a_folder_that_nobody_may_look_into(self):
        (self.home / ".claude/projects").mkdir(parents=True)
        with patch.object(live.Codex, "present", side_effect=PermissionError):
            self.assertEqual(live.Live().agents(), ["claude"])

    def test_the_running_come_before_the_finished(self):
        reader, states = live.Live(), ("done", "running", "stopped", "failed", "waiting", "lost")
        reader.sources = [type("Fine", (), {"rows": lambda self, now: [live.row("claude", s, s, s, NOW) for s in states]})()]
        self.assertEqual([r["state"] for r in reader.rows(NOW)], ["waiting", "failed", "lost", "running", "done", "stopped"])

    def test_a_hidden_agent_is_not_read(self):
        (self.home / ".claude/projects").mkdir(parents=True)
        store.atomic_json(self.home / ".claude/sessions/1.json", {
            "pid": os.getpid(), "sessionId": "s", "status": "busy", "statusUpdatedAt": NOW * 1000})
        with patch.dict(os.environ, BOBU_HIDDEN="claude grok"):
            reader = live.Live()
        with patch.object(live.Claude, "rows") as read:
            self.assertEqual((reader.rows(NOW), reader.agents()), ([], []))
            read.assert_not_called()
        self.assertIn("claude: switched off", self.doctor("claude"))
        reader.hidden = ["codex"]
        self.assertEqual(([r["id"] for r in reader.rows(NOW)], reader.agents()), (["claude:s"], ["claude"]))
        reader.odd["claude"] = 0
        reader.hidden = ["claude"]
        self.assertEqual((reader.rows(NOW), reader.unreadable(NOW)), ([], []))

    @staticmethod
    def doctor(hidden):
        with patch.dict(os.environ, BOBU_HIDDEN=hidden):
            return doctor.report()

    def test_agents_are_hidden_while_it_runs(self):
        (self.home / ".codex/sessions").mkdir(parents=True)
        env = {**os.environ, "PYTHONPATH": str(Path(live.__file__).parents[1]), "BOBU_HIDDEN": "codex"}
        child = subprocess.Popen([sys.executable, "-m", "bobu", "feed"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            for line, agents in ((b"", []), (b"hide \n", ["codex"]), (b"hide grok codex\n", [])):
                child.stdin.write(line)
                child.stdin.flush()
                self.assertEqual(json.loads(child.stdout.readline())["agents"], agents)
            child.stdin.close()
            self.assertEqual(child.wait(5), 0)
        finally:
            child.kill()
            child.stdout.close()

    def test_unreadable_quotas(self):
        pools = {"claude": {"left": 40, "resets": None}}
        store.atomic_json(quota.path("claude"), {"at": NOW - 90, "pools": pools, "unreadable": NOW - 5})
        week = {"codex": {"left": 40, "resets": None}}
        store.atomic_json(quota.path("codex"), {"at": NOW - 90, "pools": week, "unreadable": NOW - 5})
        reader = live.Live()
        self.assertEqual(feed.snapshot(reader, NOW)[0]["unreadable"], {"state": [], "quota": ["claude", "codex"]})
        # A Codex session has shown it since.
        reader.codex.week = {"left": 30, "resets": None}, NOW - 1
        state, _ = feed.snapshot(reader, NOW)
        self.assertEqual(state["unreadable"]["quota"], ["claude"])
        self.assertEqual(state["quota"]["claude"], {"left": 40, "resets": None, "at": (NOW - 90) // 60 * 60})
        # An account that changed to one without a weekly limit is not reported for ever.
        self.assertEqual(feed.snapshot(reader, NOW + 15 * 86400)[0]["unreadable"]["quota"], [])

    def test_refresh_only_when_old(self):
        with patch.object(feed, "refresh_quota") as call:
            feed.refresh({"claude": ({"claude": 1}, NOW - 10), "codex": ({"codex": 1}, NOW - 601), "antigravity": ({"antigravity": None}, NOW),
                          "grok": ({}, NOW)}, NOW)
            time.sleep(.1)
            self.assertEqual({c.args[0] for c in call.call_args_list}, {"codex", "antigravity"})
            call.reset_mock()
            feed.refresh({}, NOW, ["codex", "antigravity", "other"], claude_quota=True)
            time.sleep(.1)
            self.assertEqual({c.args[0] for c in call.call_args_list}, {"claude", "grok"})

    def test_tells_whose_tool_is_missing(self):
        (self.home / ".gemini/antigravity").mkdir(parents=True)
        (self.home / ".gemini/antigravity/conversation_summaries.db").touch()
        env = {**os.environ, "PYTHONPATH": str(Path(live.__file__).parents[1])}
        with subprocess.Popen([sys.executable, "-m", "bobu", "feed"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            try:
                first = json.loads(child.stdout.readline())
                self.assertEqual((first["agents"], first["missing"]), (["antigravity"], []))
                child.stdin.write(b"refresh\n")
                child.stdin.flush()
                # Grok and the others are not found either, but nobody uses them here.
                self.assertEqual(json.loads(child.stdout.readline())["missing"], ["antigravity"])
                store.atomic_json(self.root / "config.json", {"commands": {"antigravity": None}})
                child.stdin.write(b"refresh\n")
                child.stdin.flush()
                self.assertEqual(json.loads(child.stdout.readline())["missing"], [])
            finally:
                child.kill()

    def test_ends_the_quota_commands_too(self):
        script, seen = self.home / "slow.py", self.home / "pid"
        script.write_text("import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\ntime.sleep(60)", encoding="utf-8")
        store.atomic_json(self.root / "config.json", {"commands": {
            "claude": [sys.executable, str(script), str(seen)], "codex": None, "antigravity": None, "grok": None}})
        env = {**os.environ, "PYTHONPATH": str(Path(live.__file__).parents[1])}
        process = subprocess.Popen([sys.executable, "-m", "bobu", "feed"], env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        process.stdin.write(b"claude-quota on\nrefresh\n")
        process.stdin.flush()
        until = time.time() + 20
        while time.time() < until and not (seen.is_file() and seen.read_text()):
            time.sleep(0.1)
        pid = int(seen.read_text())
        self.assertIsNotNone(proc.process_started_at(pid))
        process.stdin.close()
        self.assertEqual(process.wait(timeout=20), 0)
        self.assertIsNone(proc.process_started_at(pid))

    def test_ends_with_its_parent(self):
        src = str(Path(feed.__file__).parents[1])
        child = subprocess.Popen([sys.executable, "-c", f"import sys; sys.path.insert(0, {src!r}); "
                                  "from bobu.cli import main; main(['feed'])"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            self.assertEqual(json.loads(child.stdout.readline()),
                             {"agents": [], "rows": [], "quota": {}, "unreadable": {"state": [], "quota": []},
                              "missing": [], "claude_disabled": False})
            child.stdin.close()
            self.assertEqual(child.wait(5), 0)
        finally:
            child.kill()
            child.stdout.close()
