"""Find running agents from the files they already keep, without installing hooks.

- Claude Code lists its own sessions, with a live status, in ~/.claude/sessions/<pid>.json.
- Codex writes turn starts, turn ends and its weekly limit to each session file.
- Antigravity indexes conversations in SQLite. Only their last activity is live, so a
  conversation that went quiet may be finished or may be waiting for an answer.

None of these formats is documented. Anything unexpected drops that one session.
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
from .store import clean, iso, open_shared, read_json

DONE_FOR = 600
CODEX_SILENT = 1800
ANTIGRAVITY_QUIET = 60
TAIL = 1024 * 1024


def seconds(value):
    stamp = iso(value)
    return transcript.seconds(stamp) if stamp else None


def row(source, session, title, state, since):
    return {"id": f"{source}:{session}", "source": source, "title": title, "state": state, "since": int(since)}


def untitled(name, cwd):
    folder = clean(str(cwd or "").replace("\\", "/").rstrip("/").rpartition("/")[2])
    return f"{name} · {folder}" if folder else name


class Claude:
    def __init__(self):
        self.root = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        self.busy = set()
        self.files = {}
        self.paths = {}

    def transcript(self, session):
        if session not in self.paths:
            found = next(self.root.glob(f"projects/*/{session}.jsonl"), None)
            if not found:
                return {}
            self.paths[session] = str(found)
        return transcript.inspect("claude", session, self.paths[session])

    def sessions(self):
        """Read files that changed. Claude rewrites them in place, so a half-written one keeps its last content."""
        files = {}
        for path in self.root.glob("sessions/*.json"):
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
        return [data for _, data in files.values()]

    def rows(self, now):
        own = os.path.normcase(state_dir())
        for data in self.sessions():
            session, status = clean(data.get("sessionId")), data.get("status")
            pid, changed = data.get("pid"), data.get("statusUpdatedAt")
            if (not session or not session.replace("-", "").isalnum() or type(changed) not in (int, float)
                    or os.path.normcase(str(data.get("cwd"))) == own):
                continue
            started = proc.process_started_at(pid)
            if started is None or not same_process(started, data.get("procStart")):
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
                continue
            info = self.transcript(session)
            if state == "done" and info.get("interrupted"):
                continue
            title = info.get("title") or clean(data.get("name")) or untitled("Claude", data.get("cwd"))
            yield row("claude", session, title, state, changed)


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
        self.turn = self.started = self.active = self.limits = None

    def update(self):
        # Windows reports an old size and time for files that are still open, so measure by seeking.
        with open_shared(self.path) as stream:
            if self.offset is None:
                payload = json.loads(stream.readline())["payload"]
                self.meta = {key: payload.get(key) for key in ("id", "cwd", "source")}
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
            self.limits = (stamp, payload["rate_limits"])


class Codex:
    def __init__(self):
        self.root = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
        self.files = {}
        self.full_scan = 0
        self.limits = None

    def scan(self, now):
        """Two days of files every time, two weeks now and then for resumed sessions."""
        days = 2
        if now - self.full_scan > 30:
            self.full_scan, days = now, 14
            self.files = {p: f for p, f in self.files.items() if f.active and now - f.active < 14 * 86400}
        paths = {p for p, f in self.files.items() if f.active and now - f.active < CODEX_SILENT}
        for back in range(-1, days):
            day = date.fromtimestamp(now) - timedelta(days=back)
            paths.update(self.root.glob(f"sessions/{day:%Y/%m/%d}/rollout-*.jsonl"))
        for path in paths:
            item = self.files.get(path) or self.files.setdefault(path, Rollout(path))
            try:
                item.update()
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                continue
            if item.limits and (not self.limits or item.limits[0] > self.limits[0]):
                self.limits = item.limits

    def rows(self, now):
        self.scan(now)
        for item in self.files.values():
            source, session = item.meta.get("source"), clean(item.meta.get("id"))
            # Subagents and automatic reviews carry an object here; their parent is already listed.
            if not session or not isinstance(source, str) or not item.active:
                continue
            if item.turn == "task_started" and now - item.active < CODEX_SILENT:
                state, since = "running", item.started
            elif item.turn == "task_complete" and source != "exec" and now - item.active < DONE_FOR:
                state, since = "done", item.active
            else:
                continue
            title = transcript.inspect("codex", session, None).get("title")
            yield row("codex", session, title or untitled("Codex", item.meta.get("cwd")), state, since)

    def weekly(self, now):
        """Remaining percent of the weekly window and when it was seen, or None."""
        if not self.limits:
            return None
        stamp, limits = self.limits
        for key in ("primary", "secondary"):
            item = limits.get(key)
            if isinstance(item, dict) and item.get("window_minutes") == 10080:
                used, resets = item.get("used_percent"), item.get("resets_at")
                if type(used) in (int, float) and 0 <= used <= 100 and (type(resets) not in (int, float) or resets > now):
                    return 100 - used, stamp
        return None


class Antigravity:
    QUERY = ("SELECT conversation_id, title, workspace_uris, source, last_modified_time, last_user_input_time "
             "FROM conversation_summaries WHERE last_modified_time > ? AND parent_conversation_id = ''")

    def rows(self, now):
        found = {}
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - DONE_FOR))
        for name in ("antigravity", "antigravity-cli"):
            path = Path.home() / ".gemini" / name / "conversation_summaries.db"
            if not path.is_file():
                continue
            try:
                database = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)
                try:
                    items = database.execute(self.QUERY, (since,)).fetchall()
                finally:
                    database.close()
            except sqlite3.Error:
                continue
            for session, title, cwd, source, modified, asked in items:
                # Go writes nanoseconds, which datetime rejects before Python 3.11.
                modified, asked = (seconds(f"{str(v)[:19]}+00:00") for v in (modified, asked))
                if clean(session) and modified and (session not in found or modified > found[session][0]):
                    headless = "CLI" in str(source) or (session in found and found[session][3])
                    found[session] = modified, asked, clean(title) or untitled("Gemini", str(cwd).strip('[]"')), headless
        for session, (modified, asked, title, headless) in found.items():
            quiet = now - modified >= ANTIGRAVITY_QUIET
            if quiet and headless:
                continue
            since = modified if quiet else (asked if asked and asked > now - 86400 * 7 else modified)
            yield row("antigravity", session, title, "stopped" if quiet else "running", since)


class Live:
    def __init__(self):
        self.codex = Codex()
        self.sources = [Claude(), self.codex, Antigravity()]

    def rows(self, now=None):
        now = time.time() if now is None else now
        rows = []
        for source in self.sources:
            try:
                rows.extend(source.rows(now))
            except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, sqlite3.Error):
                continue
        order = ("waiting", "done", "stopped", "running")
        return sorted(rows, key=lambda r: (order.index(r["state"]), -r["since"], r["id"]))
