"""Find running agents from the files they already keep, without installing hooks.

- Claude Code lists its own sessions, with a live status, in ~/.claude/sessions/<pid>.json.
- Codex writes turn starts, turn ends and its weekly limit to each session file.
- Antigravity indexes conversations in SQLite, with their last activity and whether anything
  still runs in them. Each conversation has its own database with the status of every step.
- Grok lists its open sessions with their process in ~/.grok/active_sessions.json and writes every
  turn, tool and approval of a session to its events.jsonl.
- Any other program can report its own runs with one small file each, see Runs.

Subagents are not rows of their own. The row of the session that started them lists those still
running under "subs".

The formats of the first four are not documented. Anything unexpected drops that one session, and
marks the source as odd if it looks like the format has changed.
Only titles, states and times leave this module.
"""

import json
import os
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

from . import proc, transcript
from .paths import state_dir
from .quota import codex_week, number
from .store import clean, open_shared, read_json, seconds

DONE_FOR = 600
SILENT = 1800
SUBAGENT_QUIET = 60
ODD_FOR = 60
TAIL = 1024 * 1024


def row(source, session, title, state, since, subs=()):
    found = {"id": f"{source}:{session}", "source": source, "title": title, "state": state, "since": int(since)}
    return {**found, "subs": [{"source": source, "title": t} for t in subs]} if subs else found


def untitled(name, cwd):
    folder = clean(str(cwd or "").replace("\\", "/").rstrip("/").rpartition("/")[2])
    return f"{name} · {folder}" if folder else name


class Folder:
    """JSON files that their owners rewrite in place. A half-written one keeps its last content."""

    def __init__(self, root, pattern):
        self.root, self.pattern, self.files = root, pattern, {}

    def read(self):
        files = {}
        for path in self.root.glob(self.pattern):
            try:
                info = path.stat()
            except OSError:
                continue
            stamp = info.st_mtime_ns, info.st_size
            old = self.files.get(path, (None, {}))
            if old[0] != stamp:
                data = read_json(path)
                old = (stamp, data) if data else (None, old[1])
            files[path] = old
        self.files = files
        return {path.stem: data for path, (_, data) in files.items()}


class Claude:
    name, odd = "claude", False

    def __init__(self):
        self.root = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        self.busy = set()
        self.sessions = Folder(self.root, "sessions/*.json")
        self.paths = {}
        self.pids = {}
        self.finished = {}

    def present(self):
        return (self.root / "projects").is_dir()

    def subagents(self, session, now):
        """Each subagent has a description file, which is marked when it ends."""
        found = []
        for path in Path(self.paths[session]).with_suffix("").glob("subagents/**/*.meta.json") if session in self.paths else ():
            log = path.with_name(path.name.replace(".meta.json", ".jsonl"))
            try:
                changed = path.stat().st_mtime
                if self.finished.get(path) == changed:
                    continue
                active = max(changed, log.stat().st_mtime) if log.exists() else changed
            except OSError:
                continue
            data = read_json(path) or {}
            if data.get("finished"):
                # It is written again if the subagent is resumed.
                self.finished[path] = changed
            elif now - active < SILENT:
                found.append(clean(data.get("description")) or clean(data.get("agentType")) or "")
        return sorted(found)

    def transcript(self, session):
        if session not in self.paths:
            found = next(self.root.glob(f"projects/*/{session}.jsonl"), None)
            if not found:
                return {}
            self.paths[session] = str(found)
        return transcript.claude(self.paths[session])

    def rows(self, now):
        own = os.path.normcase(state_dir())
        self.pids, self.odd = {}, False
        for data in self.sessions.read().values():
            session, status = clean(data.get("sessionId")), data.get("status")
            pid, changed = data.get("pid"), data.get("statusUpdatedAt")
            started = proc.process_started_at(pid)
            if (started is None or not same_process(started, data.get("procStart"))
                    or os.path.normcase(str(data.get("cwd"))) == own):
                continue
            # Scripted sessions may have no status.
            if (not str(data.get("entrypoint")).startswith("sdk")
                    and not (session and status in ("busy", "waiting", "idle") and type(changed) in (int, float))):
                self.odd = True
            if not session or not session.replace("-", "").isalnum() or type(changed) not in (int, float):
                continue
            changed /= 1000
            if status in ("busy", "waiting"):
                self.busy.add(session)
                state = "waiting" if status == "waiting" else "running"
                prompted = data.get("promptedAt")
                if state == "running" and type(prompted) in (int, float):
                    changed = prompted / 1000
            elif status == "idle" and now - changed < DONE_FOR and (session in self.busy or data.get("promptedAt")):
                state = "done"
            else:
                state = "idle"
            self.pids[pid] = f"claude:{session}"
            info = self.transcript(session)
            if state == "done" and info.get("interrupted"):
                state = "idle"
            title = info.get("title") or clean(data.get("name")) or untitled("Claude", data.get("cwd"))
            yield row("claude", session, title, state, changed, self.subagents(session, now))


def same_process(started, recorded):
    """On Windows the list stores the process creation time in 100 ns ticks since 1601."""
    if os.name != "nt" or not str(recorded).isdecimal():
        return True
    return abs(started - (int(recorded) - 116444736000000000) / 10_000_000) < 0.05


class Rollout:
    """One Codex session file, read forward as it grows."""

    MARKS = (b'"task_started"', b'"task_complete"', b'"turn_aborted"', b'"rate_limits"')

    def __init__(self, path):
        self.path = path
        self.offset = None
        self.meta = {}
        self.turn = self.started = self.active = self.week = None
        self.grown = self.failed = False

    def update(self):
        # Windows reports an old size and time for files that are still open, so measure by seeking.
        with open_shared(self.path) as stream:
            if self.offset is None:
                payload = json.loads(stream.readline())["payload"]
                self.meta = {key: payload.get(key) for key in ("id", "cwd", "source", "parent_thread_id", "agent_nickname")}
                self.offset = max(stream.tell(), stream.seek(0, 2) - TAIL)
            size = stream.seek(0, 2)
            if size < self.offset:
                # Not the file we knew: read it from the start next time.
                return self.__init__(self.path)
            if size == self.offset:
                return
            stream.seek(self.offset)
            data = stream.read(size - self.offset)
            end = data.rfind(b"\n") + 1
            self.offset += end
            lines = data[:end].splitlines()
            self.grown = self.grown or bool(lines)
            for line in lines:
                if any(mark in line for mark in self.MARKS):
                    self.observe(line)
            for line in reversed(lines):
                if stamp := self.stamp(line):
                    self.active = stamp
                    break
            if self.turn is None and self.active:
                # A long turn that began before the tail.
                active = self.active
                stream.seek(0)
                for line in stream:
                    if any(mark in line for mark in self.MARKS[:3]):
                        self.observe(line)
                self.active = active

    @staticmethod
    def stamp(line):
        try:
            return seconds(json.loads(line).get("timestamp"))
        except (ValueError, AttributeError, RecursionError):
            return None

    def observe(self, line):
        try:
            data = json.loads(line)
            payload = data["payload"]
            kind, stamp = payload.get("type"), seconds(data.get("timestamp"))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return
        if data.get("type") != "event_msg" or not stamp:
            return
        if kind in ("task_started", "task_complete", "turn_aborted"):
            self.turn, self.active = kind, stamp
            if kind == "task_started":
                self.started = stamp
        elif kind == "token_count" and isinstance(payload.get("rate_limits"), dict):
            try:
                found = codex_week(payload["rate_limits"])
            except (ValueError, TypeError, AttributeError):
                return
            if found:
                self.week = found, stamp


class Codex:
    name, odd = "codex", False

    def __init__(self):
        self.root = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
        self.files = {}
        self.full_scan = 0
        self.week = None

    def present(self):
        return (self.root / "sessions").is_dir()

    def scan(self, now):
        """Two days of files every time, two weeks now and then for resumed sessions."""
        days = 2
        if now - self.full_scan > 30:
            self.full_scan, days = now, 14
            self.files = {p: f for p, f in self.files.items() if f.active and now - f.active < 14 * 86400}
        paths = {p for p, f in self.files.items() if f.active and now - f.active < SILENT}
        for back in range(-1, days):
            day = date.fromtimestamp(now) - timedelta(days=back)
            paths.update(self.root.glob(f"sessions/{day:%Y/%m/%d}/rollout-*.jsonl"))
        for path in paths:
            item = self.files.get(path) or self.files.setdefault(path, Rollout(path))
            try:
                item.update()
                item.failed = False
            except OSError:
                continue
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                item.failed = True
                continue
            if item.week and (not self.week or item.week[1] > self.week[1]):
                self.week = item.week
        # The newest session tells how the installed version writes; an old broken file does not matter.
        # Automatic reviews carry an object as source and have no turns.
        own = [path for path, item in self.files.items() if not isinstance(item.meta.get("source"), dict)]
        if own:
            newest = self.files[max(own, key=lambda path: path.name)]
            self.odd = bool(newest.failed or newest.meta and not newest.meta.get("id")
                            or newest.grown and not (newest.turn and newest.active))

    def rows(self, now):
        self.scan(now)
        subs = {}
        for item in self.files.values():
            source, parent = item.meta.get("source"), item.meta.get("parent_thread_id")
            if (parent and isinstance(source, dict) and "thread_spawn" in str(source.get("subagent"))
                    and item.turn == "task_started" and item.active and now - item.active < SILENT):
                subs.setdefault(parent, []).append(clean(item.meta.get("agent_nickname")) or "")
        for item in self.files.values():
            source, session = item.meta.get("source"), clean(item.meta.get("id"))
            # Subagents and automatic reviews carry an object here.
            if not session or not isinstance(source, str) or not item.active:
                continue
            if item.turn == "task_started" and now - item.active < SILENT:
                state, since = "running", item.started
            elif item.turn == "task_complete" and source != "exec" and now - item.active < DONE_FOR:
                state, since = "done", item.active
            else:
                continue
            title = transcript.codex_title(self.root, session)
            yield row("codex", session, title or untitled("Codex", item.meta.get("cwd")), state, since,
                      sorted(subs.get(session, ())))


class Antigravity:
    # Step types and statuses as numbered by Antigravity.
    REPLY, DONE, WAITING = 15, 3, 9
    STATUSES = range(13)
    name, odd = "antigravity", False
    QUERY = ("SELECT conversation_id, title, workspace_uris, source, last_modified_time, last_user_input_time, not_fully_idle, "
             "parent_conversation_id, agent_name FROM conversation_summaries WHERE last_modified_time > ?")

    def state(self, path, busy):
        steps = []
        if path.is_file():
            try:
                database = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)
                try:
                    steps = database.execute("SELECT step_type, status FROM steps ORDER BY idx DESC LIMIT 20").fetchall()
                finally:
                    database.close()
            except sqlite3.Error as error:
                self.missing(error)
        else:
            self.odd = True
        if any(status not in self.STATUSES for _, status in steps):
            self.odd = True
        if any(status == self.WAITING for _, status in steps):
            return "waiting"
        if busy:
            return "running"
        # Anything but a complete reply at the end means cancelled, failed or unknown.
        return "done" if steps and steps[0] == (self.REPLY, self.DONE) else "stopped"

    @staticmethod
    def indexes():
        paths = (Path.home() / ".gemini" / name / "conversation_summaries.db" for name in ("antigravity", "antigravity-cli"))
        return [path for path in paths if path.is_file()]

    def present(self):
        return bool(self.indexes())

    def missing(self, error):
        # Not when it is only busy.
        if "no such" in str(error):
            self.odd = True

    def rows(self, now):
        self.odd = False
        found, subs = {}, {}
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - SILENT))
        for path in self.indexes():
            try:
                database = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)
                try:
                    items = database.execute(self.QUERY, (since,)).fetchall()
                finally:
                    database.close()
            except sqlite3.Error as error:
                self.missing(error)
                continue
            for session, title, cwd, source, modified, asked, busy, parent, agent in items:
                # Go writes nanoseconds, which datetime rejects before Python 3.11.
                modified, asked = (seconds(f"{str(v)[:19]}+00:00") for v in (modified, asked))
                if not modified:
                    self.odd = True
                if parent:
                    if modified and (busy or now - modified < SUBAGENT_QUIET):
                        subs.setdefault(parent, {})[session] = clean(title) or clean(agent) or ""
                    continue
                if clean(session) and modified and (session not in found or modified > found[session][0]):
                    headless = "CLI" in str(source) or (session in found and found[session][3])
                    found[session] = modified, asked, clean(title) or untitled("Antigravity", str(cwd).strip('[]"')), headless, busy, path.parent
        for session, (modified, asked, title, headless, busy, folder) in found.items():
            if not busy and headless:
                continue
            state = self.state(folder / "conversations" / f"{session}.db", busy)
            if state in ("done", "stopped") and now - modified >= DONE_FOR:
                continue
            since = asked if state == "running" and asked and asked > now - 86400 * 7 else modified
            yield row("antigravity", session, title, state, since,
                      sorted(subs.get(session, {}).values()))


class Events:
    """The event log of one Grok session, read forward as it grows."""

    # Tools that wait for an answer without asking for permission.
    QUESTIONS = ("ask_user_question", "exit_plan_mode")

    def __init__(self, path):
        self.path = path
        self.offset = self.pending = 0
        self.turn = self.started = self.active = None
        self.asking = False

    def update(self):
        with open_shared(self.path) as stream:
            size = stream.seek(0, 2)
            if size < self.offset:
                self.__init__(self.path)
            stream.seek(self.offset)
            data = stream.read(size - self.offset)
        end = data.rfind(b"\n") + 1
        self.offset += end
        for line in data[:end].splitlines():
            try:
                event = json.loads(line)
                kind, stamp = event.get("type"), seconds(event.get("ts"))
            except (ValueError, AttributeError, RecursionError):
                continue
            if stamp:
                self.active = stamp
                self.observe(kind, event, stamp)

    def observe(self, kind, event, stamp):
        if kind in ("turn_started", "turn_ended"):
            self.turn, self.pending, self.asking = kind, 0, False
            if kind == "turn_started":
                self.started = stamp
            elif event.get("outcome") != "completed":
                self.turn = "aborted" if event.get("cancellation_category") == "mid_turn_abort" else "stopped"
        elif kind == "permission_requested":
            self.pending += 1
        elif kind == "permission_resolved":
            self.pending = max(0, self.pending - 1)
        elif kind in ("tool_started", "tool_completed") and event.get("tool_name") in self.QUESTIONS:
            self.asking = kind == "tool_started"


class Grok:
    name, odd = "grok", False

    def __init__(self):
        self.root = Path(os.getenv("GROK_HOME") or Path.home() / ".grok")
        self.logs = {}
        self.pids = {}

    def present(self):
        return (self.root / "sessions").is_dir()

    def session(self, session):
        """Folder, summary and events of a session."""
        folder = next(self.root.glob(f"sessions/*/{session}"), None)
        if not folder:
            return None, {}, None
        events = self.logs.setdefault(session, Events(folder / "events.jsonl"))
        try:
            events.update()
        except OSError:
            pass
        return folder, read_json(folder / "summary.json") or {}, events

    @staticmethod
    def title(summary):
        return clean(summary.get("generated_title")) or clean(summary.get("session_summary"))

    def subagents(self, folder, now):
        for path in folder.glob("subagents/*"):
            _, summary, events = self.session(path.name)
            if events and events.turn == "turn_started" and now - events.active < SILENT:
                yield self.title(summary) or ""

    def rows(self, now):
        path = self.root / "active_sessions.json"
        self.pids, self.odd = {}, False
        entries = read_json(path, list)
        if entries is None:
            self.odd = path.is_file()
            return
        for data in entries:
            # Nanoseconds, which datetime rejects before Python 3.11.
            session, pid, opened = clean(data.get("session_id")), data.get("pid"), seconds(f"{str(data.get('opened_at'))[:19]}+00:00")
            if not session or not session.replace("-", "").isalnum() or not opened:
                self.odd = True
                continue
            # A session that was killed stays in the list.
            if not Runs.running(pid, opened):
                continue
            folder, summary, events = self.session(session)
            if not folder or summary.get("session_kind") in ("headless", "subagent"):
                continue
            if not events.turn:
                # Nothing was asked yet, or the log looks different now.
                self.odd = self.odd or bool(events.offset or summary.get("num_messages"))
                continue
            self.pids[pid] = f"grok:{session}"
            if events.turn == "turn_started" and events.started >= opened - 2:
                state = "waiting" if events.pending or events.asking else "running"
                since = events.active if state == "waiting" else events.started
            elif events.turn in ("turn_ended", "stopped") and now - events.active < DONE_FOR:
                state, since = "done" if events.turn == "turn_ended" else "stopped", events.active
            else:
                state, since = "idle", events.active
            title = self.title(summary) or untitled("Grok", data.get("cwd"))
            yield row("grok", session, title, state, since, sorted(self.subagents(folder, now)))


class Runs:
    """Runs that other programs report as runs/<id>.json in the state folder.

    The program writes title, by, pid and started (Unix time) when a run begins, adds ended and
    ok when it is over, and may name the agent session that does the work, so that one is not
    listed twice. A run whose process is gone without an ending was cut off.
    """

    def __init__(self):
        self.files = Folder(state_dir(), "runs/*.json")
        self.sessions = set()
        self.alive = set()
        self.lost = {}
        self.callers = {}

    def rows(self, now):
        runs = self.files.read()
        self.sessions = set()
        for name, data in runs.items():
            started, ended = data.get("started"), data.get("ended")
            if not number(started):
                continue
            if number(ended):
                self.hide(data, now - ended < DONE_FOR)
                if data.get("ok") is not False:
                    continue
                state, since = "failed", ended
            elif name not in self.lost and self.running(data.get("pid"), started):
                self.alive.add(name)
                state, since = "running", started
                if name not in self.callers:
                    self.callers[name] = proc.ancestors(data["pid"])
            else:
                # When it was cut off is only known if we saw it alive before.
                state, since = "lost", self.lost.setdefault(name, now if name in self.alive else started)
            if state != "failed":
                self.hide(data, state == "running" or now - since < SILENT)
            if state == "running" or now - since < DONE_FOR:
                yield {**row("run", name, clean(data.get("title")) or "", state, since), "by": clean(data.get("by")) or ""}

    def hide(self, data, wanted):
        # Later on, somebody may have resumed that session by hand.
        if wanted and isinstance(data.get("session"), str):
            self.sessions.add(data["session"])

    @staticmethod
    def running(pid, started):
        # A process that began after the run reuses its number.
        created = proc.process_started_at(pid)
        return created is not None and created <= started + 2


class Live:
    def __init__(self):
        self.claude, self.codex, self.grok, self.runs = Claude(), Codex(), Grok(), Runs()
        self.sources = [self.runs, self.claude, self.codex, Antigravity(), self.grok]
        self.odd = {}

    def agents(self):
        """The agents that were ever used on this computer."""
        return [source.name for source in self.sources if hasattr(source, "present") and source.present()]

    def unreadable(self, now):
        """Agents whose files have looked unfamiliar for a while. One read may just catch a write halfway."""
        return [name for name, since in self.odd.items() if now - since >= ODD_FOR]

    def caller(self, run, rows):
        """The row of the agent session that started this run, if one did."""
        pids = {**self.claude.pids, **self.grok.pids}
        for pid, name in self.runs.callers.get(run["id"][4:], ()):
            if pid in pids:
                return next((r for r in rows if r["id"] == pids[pid]), None)
            source = "codex" if name.startswith("codex") else "antigravity" if name.startswith(("agy", "antigravity")) else None
            if source:
                # One process serves all their conversations, so take the one that was active last.
                busy = [r for r in rows if r["source"] == source and r["state"] == "running" and r["since"] <= run["since"]]
                return max(busy, key=lambda r: r["since"], default=None)
        return None

    def nest(self, rows):
        for run in [r for r in rows if r["source"] == "run" and r["state"] == "running"]:
            if parent := self.caller(run, rows):
                parent.setdefault("subs", []).append({"source": "run", "title": run["title"], "by": run["by"]})
                rows.remove(run)
        for r in rows:
            if r.get("subs") and r["state"] in ("idle", "done", "stopped"):
                r["state"] = "running"
        return [r for r in rows if r["state"] != "idle"]

    def rows(self, now=None):
        now = time.time() if now is None else now
        rows = []
        for source in self.sources:
            name, odd = getattr(source, "name", None), False
            try:
                rows.extend(source.rows(now))
                odd = name and source.odd
            except OSError:
                pass
            except (ValueError, TypeError, AttributeError, KeyError, OverflowError, sqlite3.Error):
                odd = name
            if odd:
                self.odd.setdefault(name, now)
            else:
                self.odd.pop(name, None)
        rows = [r for r in rows if r["id"].partition(":")[2] not in self.runs.sessions]
        rows = self.nest(rows)
        order = ("waiting", "failed", "lost", "done", "stopped", "running")
        return sorted(rows, key=lambda r: (order.index(r["state"]), -r["since"], r["id"]))
