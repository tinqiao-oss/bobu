"""Find running agents from the files they already keep, without installing hooks.

- Claude Code lists its own sessions, with a live status, in ~/.claude/sessions/<pid>.json.
- Codex writes turn starts, turn ends and its weekly limit to each session file.
- Antigravity indexes conversations in SQLite, with their last activity and whether anything
  still runs in them. Each conversation has its own database with the status of every step.
- Grok lists its open sessions with their process in ~/.grok/active_sessions.json. Version 1 writes
  every turn, tool and approval of a session to its events.jsonl. Version 2 logs the turns of all
  sessions in logs/unified.jsonl, and tools and approvals in the log of its background service.
- Any other program can report its own runs with one small file each, see Runs.

Subagents are not rows of their own. The row of the session that started them lists those still
running under "subs". So does an agent that another one started as a command: such a row names its
process while it is read, and the processes above that one tell who it belongs to.

The formats of the first four are not documented. Anything unexpected drops that one session, and
marks the source as odd if it looks like the format has changed.
Only titles, models, states, times and the size of the context leave this module.
"""

import json
import os
import re
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

from . import proc, transcript
from .paths import state_dir
from .quota import codex_week, number
from .store import clean, open_shared, read_json, seconds, trace
from .transcript import inside

DONE_FOR = 600
SILENT = 1800
ASKED_FOR = 86400
SUBAGENT_QUIET = 60
ODD_FOR = 60
TAIL = 1024 * 1024


def row(source, session, title, state, since, subs=(), model=None, context=None):
    """subs are (title, model) of each running subagent. context is how many tokens the conversation holds
    and at how many it is compacted, if known."""
    found = {"id": f"{source}:{session}", "source": source, "title": title, "state": state, "since": int(since)}
    if model:
        found["model"] = model
    # In whole thousands, or it would change with every line that is written.
    context = {key: round(value / 1000) * 1000 for key, value in zip(("used", "line"), context or ()) if number(value) and value >= 500}
    if "used" in context:
        found["context"] = context
    if subs:
        found["subs"] = [{"source": source, "title": t, **({"model": m} if m else {})} for t, m in subs]
    return found


def in_order(subs):
    return sorted(subs, key=lambda sub: (sub[0], sub[1] or ""))


def untitled(name, cwd):
    folder = clean(str(cwd or "").replace("\\", "/").rstrip("/").rpartition("/")[2])
    return f"{name} · {folder}" if folder else name


class Folder:
    """JSON files that their owners rewrite in place. A half-written one keeps its last content."""

    def __init__(self, root, pattern, keep=lambda data: data):
        self.root, self.pattern, self.keep, self.files = root, pattern, keep, {}

    def read(self):
        files = {}
        for path in self.root.glob(self.pattern):
            try:
                info = path.stat()
            except OSError:
                continue
            stamp = info.st_mtime_ns, info.st_size
            old = self.files.get(path, (None, {}))
            # Two writes within one tick of the clock look the same.
            if old[0] != stamp or abs(time.time() - info.st_mtime) < 1:
                data = read_json(path)
                old = (stamp, self.keep(data)) if data is not None else (None, old[1])
            files[path] = old
        self.files = files
        return {path.stem: data for path, (_, data) in files.items()}


class Databases:
    """SQLite files that other programs write to. An answer is kept until somebody writes to the file again,
    because opening one takes much longer than looking whether it changed."""

    TRUSTED = 10

    def __init__(self):
        self.versions, self.answers = {}, {}

    def look_again(self):
        """Begin a new round. Files that nobody asked about in the last one are forgotten."""
        self.answers = {key: answer for key, answer in self.answers.items() if key[0] in self.versions}
        self.versions = {}

    def version(self, path):
        """Changes with every commit: a counter in the head of the file, or the head of the index of its
        write-ahead log. Only these bytes are read, since writers lock others further on. The index is gone
        once nobody has the file open; then its size and time are right. And every few seconds it changes
        anyway, in case something was missed."""
        try:
            with open_shared(path, 0) as stream:
                info = os.fstat(stream.fileno())
                file = stream.read(100), info.st_ino, info.st_size, info.st_mtime_ns
            try:
                with open_shared(path.with_name(path.name + "-shm"), 0) as stream:
                    index = stream.read(48)
            except FileNotFoundError:
                index = None
        except OSError:
            return None
        return file, index, time.monotonic() // self.TRUSTED

    def ask(self, path, what, question, *values):
        """What question(database, *values) returns, from now or from before if nothing changed since."""
        if path not in self.versions:
            self.versions[path] = self.version(path)
        version = self.versions[path], values
        if version[0] and self.answers.get((path, what), (None,))[0] == version:
            return self.answers[path, what][1]
        # SQLite reads a write-ahead log through two files next to the database, which are gone once nobody has it
        # open. It would make them again and leave them there, unless it is told that nobody writes.
        ahead = version[0] and version[0][0][0][18:19] == b"\2"
        closed = ahead and not path.with_name(path.name + "-wal").exists()
        database = sqlite3.connect(path.as_uri() + ("?mode=ro&immutable=1" if closed else "?mode=ro"), uri=True, timeout=0.2)
        try:
            answer = question(database, *values)
        finally:
            database.close()
        self.answers[path, what] = version, answer
        return answer


def tokens(value):
    """200000, "200k" and "1M" as a number."""
    found = re.fullmatch(r"(\d+(?:\.\d+)?)([kKmM]?)", str(value).strip())
    return float(found[1]) * {"": 1, "k": 1000, "m": 1_000_000}[found[2].lower()] if found else 0


class Claude:
    name, odd = "claude", False
    # From these versions on a model has a window of a million tokens, and by default is compacted as if it were 400,000.
    WIDE = {"fable": (0, 0), "opus": (4, 7), "sonnet": (5, 0), "haiku": (5, 5)}
    # So much is kept free for the answer and the summary: "auto" of 400,000 compacts at 367,000.
    FREE = 33_000
    WINDOW = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
    NARROW = "CLAUDE_CODE_DISABLE_1M_CONTEXT"
    # The last one is a percentage, with rules of its own.
    OTHER = ("DISABLE_COMPACT", "DISABLE_AUTO_COMPACT", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE")

    def __init__(self):
        self.root = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        self.busy = set()
        self.sessions = Folder(self.root, "sessions/*.json")
        self.settings = Folder(self.root, "settings.json", self.needed)
        self.paths = {}
        self.pids = {}
        self.callers = {}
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
                model = transcript.claude(log).get("submodel") or transcript.model_name(data.get("model"))
                found.append((clean(data.get("description")) or clean(data.get("agentType")) or "", model))
        return in_order(found)

    def transcript(self, session):
        if session not in self.paths:
            found = next(self.root.glob(f"projects/*/{session}.jsonl"), None)
            if not found:
                return {}
            self.paths[session] = str(found)
        return transcript.claude(self.paths[session])

    @classmethod
    def needed(cls, settings):
        """What tells where conversations are compacted. The rest may hold keys and is not kept."""
        env, models = inside(settings, "env"), inside(settings, "modelSettings")
        return {
            "env": {name: env[name] for name in (cls.WINDOW, cls.NARROW, *cls.OTHER) if name in env} if isinstance(env, dict) else {},
            "models": {name: inside(models, name, "autoCompactWindow") for name in models} if isinstance(models, dict) else {},
            "on": settings.get("autoCompactEnabled") is not False,
            "window": settings.get("autoCompactWindow"),
        }

    def line(self, settings, model, used):
        """Where a conversation is compacted, by the rules in Claude Code's documentation. None if they do not tell."""
        known = re.match(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2})(?!\d))?", str(model))
        env = {**os.environ, **settings["env"]}
        on = lambda name: str(env.get(name, "0")) not in ("", "0", "false")
        if not known or known[1] not in self.WIDE or not settings["on"] or any(map(on, self.OTHER)):
            return None
        wide = (int(known[2]), int(known[3] or 0)) >= self.WIDE[known[1]] and not on(self.NARROW)
        chosen = env.get(self.WINDOW), settings["models"].get(model), settings["window"]
        window = next((max(size, 100_000) for size in map(tokens, chosen) if size), 400_000 if wide else 200_000)
        # Holding more than that, it has the long window: an older model with [1m], or a long conversation that was resumed.
        if number(used) and used > window:
            window, wide = 1_000_000, True
        return min(window, 1_000_000 if wide else 200_000) - self.FREE

    def open(self):
        """The sessions with a living process, and whether each was started as a command. Its entry tells, but one that
        another session started with its own environment looks like that one."""
        own, before, found, self.callers = os.path.normcase(state_dir()), self.callers, [], {}
        for data in self.sessions.read().values():
            pid = data.get("pid")
            started = proc.process_started_at(pid)
            if (started is not None and same_process(started, data.get("procStart"))
                    and os.path.normcase(str(data.get("cwd"))) != own):
                key = pid, started
                self.callers[key] = before[key] if key in before else {caller for caller, _ in proc.ancestors(pid)}
                found.append((data, self.callers[key]))
        pids = {pid for pid, _ in self.callers}
        return [(data, str(data.get("entrypoint")).startswith("sdk") or not pids.isdisjoint(callers)) for data, callers in found]

    def rows(self, now):
        self.pids, self.odd = {}, False
        settings = self.settings.read().get("settings") or self.needed({})
        for data, scripted in self.open():
            session, status = clean(data.get("sessionId")), data.get("status")
            pid, changed = data.get("pid"), data.get("statusUpdatedAt")
            # Scripted sessions may have no status.
            if (not scripted
                    and not (session and status in ("busy", "waiting", "idle") and type(changed) in (int, float))):
                self.odd = True
            if not session or not session.replace("-", "").isalnum() or type(changed) not in (int, float):
                continue
            changed /= 1000
            prompted, opened = data.get("promptedAt"), data.get("startedAt")
            prompted = prompted / 1000 if type(prompted) in (int, float) else None
            opened = opened / 1000 if type(opened) in (int, float) else 0
            # A session resumed in a new process starts out idle, and has not finished anything there.
            if status in ("busy", "waiting"):
                self.busy.add((pid, session))
                state = "waiting" if status == "waiting" else "running"
                if state == "running" and prompted:
                    changed = prompted
            elif status == "idle" and now - changed < DONE_FOR and ((pid, session) in self.busy or prompted and prompted >= opened):
                state = "done"
            else:
                state = "idle"
            self.pids[pid] = f"claude:{session}"
            info = self.transcript(session)
            if state == "done" and info.get("interrupted"):
                state = "idle"
            title = info.get("title") or clean(data.get("name")) or untitled("Claude", data.get("cwd"))
            found = row("claude", session, title, state, changed, self.subagents(session, now), info.get("model"),
                        (info.get("used"), self.line(settings, info.get("id"), info.get("used"))))
            yield {**found, "process": pid} if scripted else found


def same_process(started, recorded):
    """On Windows the list stores the process creation time in 100 ns ticks since 1601."""
    if os.name != "nt" or not str(recorded).isdecimal():
        return True
    return abs(started - (int(recorded) - 116444736000000000) / 10_000_000) < 0.05


class Rollout:
    """One Codex session file, read forward as it grows."""

    MARKS = (b'"task_started"', b'"task_complete"', b'"turn_aborted"', b'"turn_context"', b'"token_count"')

    def __init__(self, path):
        self.path = path
        self.offset = None
        self.meta = {}
        self.turn = self.started = self.ended = self.active = self.week = self.model = self.context = None
        self.grown = self.failed = self.searched = False

    def update(self):
        # Windows reports an old size and time for files that are still open, so measure by seeking.
        with open_shared(self.path) as stream:
            if self.offset is None:
                payload = json.loads(stream.readline())["payload"]
                self.meta = {key: payload.get(key) for key in ("id", "cwd", "source", "timestamp", "parent_thread_id", "agent_nickname")}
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
                    if any(mark in line for mark in self.MARKS[:4]):
                        self.observe(line)
                self.active = active

    def named(self):
        """The model. In a long turn it was written before the tail."""
        if not self.model and not self.searched:
            self.searched = True
            try:
                with open_shared(self.path) as stream:
                    for line in stream:
                        if b'"turn_context"' in line[:200]:
                            self.observe(line)
            except OSError:
                pass
        return self.model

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
        if data.get("type") == "turn_context":
            self.model = transcript.model_name(payload.get("model")) or self.model
        if data.get("type") != "event_msg" or not stamp:
            return
        if kind in ("task_started", "task_complete", "turn_aborted"):
            self.turn, self.active = kind, stamp
            if kind == "task_started":
                self.started = stamp
            else:
                self.ended = stamp
        elif kind == "token_count":
            used, window = inside(payload, "info", "last_token_usage", "total_tokens"), inside(payload, "info", "model_context_window")
            if number(used):
                # What it calls the window is 95% of it, and it compacts at 90%. It does not know that of every model.
                self.context = used, window / 0.95 * 0.9 if number(window) else None
            if not isinstance(payload.get("rate_limits"), dict):
                return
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
        self.week = self.limit = None

    def present(self):
        return (self.root / "sessions").is_dir()

    def resumed(self, now):
        """Files that Codex's own index says were used lately. A resumed session keeps its old file."""
        index = max(self.root.glob("state_*.sqlite"), key=lambda path: (len(path.name), path.name), default=None)
        # Without this file Codex is not running, and reading the index would create it.
        if not index or not index.with_name(index.name + "-wal").is_file():
            return set()
        try:
            database = sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=0.2)
            try:
                found = database.execute("SELECT rollout_path FROM threads WHERE updated_at > ?", (now - 86400,)).fetchall()
            finally:
                database.close()
            paths = {Path(path) for path, in found if isinstance(path, str)}
            return {path for path in paths if self.root / "sessions" in path.parents and path.is_file()}
        except (sqlite3.Error, OSError, ValueError):
            return set()

    def lower(self):
        """A size at which the user wants conversations to be compacted earlier."""
        try:
            with open_shared(self.root / "config.toml") as stream:
                found = re.search(rb"^\s*model_auto_compact_token_limit\s*=\s*(\d[\d_]*)", stream.read(), re.M)
        except OSError:
            return None
        return int(found[1].replace(b"_", b"")) if found else None

    def scan(self, now):
        """Two days of files every time, two weeks and older resumed sessions now and then."""
        days, paths = 2, set()
        if now - self.full_scan > 30:
            self.full_scan, days = now, 14
            self.files = {p: f for p, f in self.files.items() if f.active and now - f.active < 14 * 86400}
            paths, self.limit = self.resumed(now), self.lower()
        paths |= {p for p, f in self.files.items() if f.active and now - f.active < SILENT}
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
                subs.setdefault(parent, []).append((clean(item.meta.get("agent_nickname")) or "", item.named()))
        for item in self.files.values():
            source, session = item.meta.get("source"), clean(item.meta.get("id"))
            # Subagents and automatic reviews carry an object here.
            if not session or not isinstance(source, str) or not item.active:
                continue
            if item.turn == "task_started" and now - item.active < SILENT:
                state, since = "running", item.started
            elif item.turn == "task_complete" and source != "exec" and now - item.ended < DONE_FOR:
                state, since = "done", item.ended
            else:
                continue
            title, model = transcript.codex_title(self.root, session), item.named()
            used, line = item.context or (None, None)
            found = row("codex", session, title or untitled("Codex", item.meta.get("cwd")), state, since,
                        in_order(subs.get(session, ())), model, (used, min(filter(None, (line, self.limit)), default=None)))
            if source == "exec":
                # The first turn begins a few seconds after the process, a resumed session is much older.
                opened = seconds(item.meta.get("timestamp"))
                found["process"] = "codex", opened if opened and 0 <= since - opened < 60 else since
            yield found


def field(data, wanted, plain=False):
    """The first text or message with this number in a protobuf message, or b"". With plain the first integer, or 0."""
    at = 0

    def varint():
        nonlocal at
        value = shift = 0
        while True:
            byte = data[at]
            at += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value

    while at < len(data):
        key = varint()
        if key & 7 == 2:
            size = varint()
            if key >> 3 == wanted and not plain:
                return data[at:at + size]
            at += size
        elif key & 7 == 0:
            value = varint()
            if key >> 3 == wanted and plain:
                return value
        elif key & 7 in (1, 5):
            at += 8 if key & 7 == 1 else 4
        else:
            break
    return 0 if plain else b""


class Antigravity:
    # Step types and statuses as numbered by Antigravity.
    REPLY, DONE, WAITING = 15, 3, 9
    STATUSES = range(13)
    name, odd = "antigravity", False
    QUERY = ("SELECT conversation_id, title, workspace_uris, source, last_modified_time, last_user_input_time, not_fully_idle, "
             "parent_conversation_id, agent_name FROM conversation_summaries WHERE last_modified_time > ? OR not_fully_idle")

    def __init__(self):
        self.files = Databases()
        self.last = {}
        self.asking = None
        self.busy = {}
        self.looked, self.program = float("-inf"), None

    def answer(self, path):
        """The model of the last answer, and how full the context was then. Generations are protobuf: field 1 holds
        the request, and in it field 19 the model, 4 the tokens and 9 the limits."""
        old = self.last.get(path, (None, None, None))

        def newest(database):
            last = database.execute("SELECT max(idx) FROM gen_metadata").fetchone()[0]
            if last is None or last == old[0]:
                return old
            # Some hold the whole conversation, so take the newest that is not huge.
            data = database.execute("SELECT data FROM (SELECT idx, data FROM gen_metadata ORDER BY idx DESC LIMIT 3) "
                                    "ORDER BY length(data) > 1000000, idx DESC LIMIT 1").fetchone()[0]
            request = field(data, 1)
            name = transcript.model_name(field(request, 19).decode("utf-8", "replace"), effort=True)
            # Those read anew and those from the cache.
            used = sum(field(field(request, 4), kind, plain=True) for kind in (2, 5))
            line = field(field(field(request, 9), 10), 4, plain=True)
            return last, name or old[1], (used, line) if used else old[2]

        try:
            old = self.last[path] = self.files.ask(path, "answer", newest)
        except (sqlite3.Error, TypeError, AttributeError, IndexError):
            pass
        return old[1:]

    def state(self, path, busy):
        steps = []
        if path.is_file():
            try:
                steps = self.files.ask(path, "steps", lambda database: database.execute(
                    "SELECT step_type, status FROM steps ORDER BY idx DESC LIMIT 20").fetchall())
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

    def quiet(self, path):
        """How long a subagent may write nothing and still count as running: hardly at all after a complete reply."""
        return 5 if path.is_file() and self.state(path, False) == "done" else SUBAGENT_QUIET

    @staticmethod
    def indexes():
        paths = (Path.home() / ".gemini" / name / "conversation_summaries.db" for name in ("antigravity", "antigravity-cli"))
        return [path for path in paths if path.is_file()]

    def present(self):
        return bool(self.indexes())

    def copied(self, path, session):
        """The app and the command line tool list the conversations of each other, too, but there not whether they
        still run. The conversation itself is only in the folder of the one it belongs to."""
        holds = lambda folder: (folder / "conversations" / f"{session}.db").is_file()
        return not holds(path.parent) and any(holds(other.parent) for other in self.indexes() if other != path)

    @staticmethod
    def killed(folder, session):
        """A command line tool that was killed leaves its conversation marked as busy. While it lives it locks a file,
        which only Windows tells to those who read it."""
        if os.name != "nt" or folder.name != "antigravity-cli":
            return False
        try:
            with open_shared(folder / "presence" / f"{session}.lock", 0) as stream:
                stream.read(1)
            return True
        except OSError:
            return False

    def works(self, active):
        """Whether a conversation that is marked as busy, but was last active long ago, still waits for something, such
        as a command that takes hours. A program that was killed leaves that mark behind, and then none has been there
        since before that time."""
        if not active:
            return False
        if time.monotonic() - self.looked > Databases.TRUSTED:
            self.looked, self.program = time.monotonic(), proc.oldest(("antigravity", "agy"))
        return self.program is not None and self.program < active

    def missing(self, error):
        # Not when it is only busy.
        if "no such" in str(error):
            self.odd = True

    def rows(self, now):
        self.odd = False
        self.files.look_again()
        found, subs, headless, asking, complete = {}, {}, set(), set(), True
        # A question may be old. Look back once at the start, and from then on only while one is open.
        far = self.asking is None or bool(self.asking)
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - (ASKED_FOR if far else SILENT)))
        for path in self.indexes():
            try:
                # In whole minutes, or it would be a new question every second.
                items = self.files.ask(path, "index", lambda database, minute: database.execute(self.QUERY, (minute,)).fetchall(),
                                       since[:-2] + "00")
            except sqlite3.Error as error:
                self.missing(error)
                complete = False
                continue
            # When each became busy, or 0 if it was from the start: a program that was killed leaves that behind.
            before = self.busy.get(path)
            self.busy[path] = {item[0]: 0 if before is None else before.get(item[0], now) for item in items if item[6]}
            for session, title, cwd, source, modified, asked, busy, parent, agent in items:
                if "CLI" in str(source):
                    headless.add(session)
                began = self.busy[path].get(session, 0)
                active = max(seconds(f"{str(modified)[:19]}+00:00") or 0, began)
                if busy and now - active >= SILENT:
                    busy = self.works(active)
                if str(modified) <= since and not busy or self.copied(path, session):
                    continue
                # Whatever it did or asked, nobody waits for it any more.
                if busy and self.killed(path.parent, session):
                    continue
                # Go writes nanoseconds, which datetime rejects before Python 3.11.
                modified, asked = (seconds(f"{str(v)[:19]}+00:00") for v in (modified, asked))
                # An older conversation that goes on is busy at once, but keeps its old times for a while.
                if began - (modified or 0) > 2:
                    modified = asked = began
                if not modified:
                    self.odd = True
                if parent:
                    log = path.parent / "conversations" / f"{session}.db"
                    if modified and (busy or now - modified < self.quiet(log)):
                        subs.setdefault(parent, {})[session] = clean(title) or clean(agent) or "", self.answer(log)[0]
                    continue
                if clean(session) and modified and (session not in found or modified > found[session][0]):
                    found[session] = modified, asked, clean(title) or untitled("Antigravity", str(cwd).strip('[]"')), busy, path.parent
        for session, (modified, asked, title, busy, folder) in found.items():
            if not busy and session in headless:
                continue
            path = folder / "conversations" / f"{session}.db"
            if not busy and now - modified >= SILENT and self.asking is not None and session not in self.asking:
                continue
            state = self.state(path, busy)
            if state == "waiting":
                asking.add(session)
            if now - modified >= DONE_FOR and state not in ("running", "waiting"):
                continue
            # Closed with the question still open: nobody waits any more.
            if state == "waiting" and now - modified >= SILENT and not proc.any_named(("antigravity", "agy")):
                continue
            since = asked if state == "running" and asked and asked > now - 86400 * 7 else modified
            one = row("antigravity", session, title, state, since, in_order(subs.get(session, {}).values()), *self.answer(path))
            # The app runs all of its conversations in one process, the command line tool begins one for each.
            yield {**one, "process": ("agy", since)} if state == "running" and folder.name == "antigravity-cli" else one
        if complete:
            self.asking = asking


class Log:
    """New lines of a log that another program keeps open."""

    def __init__(self, path, tail=None):
        self.path, self.tail, self.offset, self.at = path, tail, 0, 0

    def lines(self):
        with open_shared(self.path) as stream:
            size = stream.seek(0, 2)
            self.at = os.fstat(stream.fileno()).st_mtime
            if size < self.offset:
                self.offset = 0
            if not self.offset and self.tail:
                self.offset = max(0, size - self.tail)
            stream.seek(self.offset)
            data = stream.read(size - self.offset)
        end = data.rfind(b"\n") + 1
        self.offset += end
        return data[:end].splitlines()


def parsed(line):
    try:
        data = json.loads(line)
        return data if isinstance(data, dict) else {}
    except (ValueError, RecursionError):
        return {}


class Turn:
    """How far a Grok session is: started, ended (done), aborted by the user or stopped."""

    # It compacts when this much of the window is used, unless the model has its own percentage.
    LINE, context = 85, None

    def __init__(self, state=None, started=None, active=None):
        self.state, self.started, self.active = state, started, active

    def filled(self, used, window, percent=None):
        return used, window * (percent if number(percent) else self.LINE) / 100 if number(window) else None


class Grok1(Turn):
    """A session of Grok 1, from its own event log."""

    # Tools that wait for an answer without asking for permission.
    QUESTIONS = ("ask_user_question", "exit_plan_mode")

    def __init__(self, folder, models):
        super().__init__()
        self.folder, self.log, self.models = folder, Log(folder / "events.jsonl"), models
        self.pending, self.asking = 0, False

    def update(self):
        self.summary = read_json(self.folder / "summary.json") or {}
        self.title = clean(self.summary.get("generated_title")) or clean(self.summary.get("session_summary"))
        model, size = self.summary.get("current_model_id"), read_json(self.folder / "signals.json") or {}
        self.model = transcript.model_name(model)
        percent = inside(self.models.read().get("models_cache"), "models", model, "info", "auto_compact_threshold_percent")
        self.context = self.filled(size.get("contextTokensUsed"), size.get("contextWindowTokens"), percent)
        try:
            lines = self.log.lines()
        except OSError:
            return
        for event in map(parsed, lines):
            if stamp := seconds(event.get("ts")):
                self.active = stamp
                self.observe(event.get("type"), event, stamp)

    def observe(self, kind, event, stamp):
        if kind in ("turn_started", "turn_ended"):
            self.state, self.pending, self.asking = "started", 0, False
            if kind == "turn_started":
                self.started = stamp
            elif event.get("outcome") == "completed":
                self.state = "ended"
            else:
                self.state = "aborted" if event.get("cancellation_category") == "mid_turn_abort" else "stopped"
        elif kind == "permission_requested":
            self.pending += 1
        elif kind == "permission_resolved":
            self.pending = max(0, self.pending - 1)
        elif kind in ("tool_started", "tool_completed") and event.get("tool_name") in self.QUESTIONS:
            self.asking = kind == "tool_started"

    def waiting(self, now):
        return self.active if self.pending or self.asking else None

    def hidden(self):
        return self.summary.get("session_kind") in ("headless", "subagent")

    def odd(self):
        # Nothing was asked yet, or the log looks different now.
        return not self.state and bool(self.log.offset or self.summary.get("num_messages"))


class Grok2(Turn):
    """A session of Grok 2. Turns are in one log for all sessions, tool calls in the log of its background service."""

    # These are over at once, unless they wait for approval.
    QUICK = ("Write", "StrReplace", "Delete", "EditNotebook", "SwitchMode", "CreatePlan")
    MARKS = (b"nal.tool_call.", b"requesting shell approval", b"approval gate allowed", b"Turn terminal", b"Subagent model",
             b"client token ring")

    def __init__(self, folder, turns, pid):
        super().__init__()
        self.folder, self.turns = folder, turns
        path = next(folder.parent.parent.glob(f"daemon-logs/daemon-{pid}-*.log"), None)
        self.log, self.calls, self.approvals, self.models = path and Log(path), {}, {}, {}

    def update(self):
        self.title = clean((read_json(self.folder / "meta.json") or {}).get("title"))
        try:
            with open_shared(self.folder / "grok-session-model") as stream:
                self.model = transcript.model_name(stream.read(99).decode("utf-8").strip())
        except (OSError, ValueError):
            self.model = None
        turn = self.turns.get(self.folder.name) or Turn()
        self.state, self.started, self.active = turn.state, turn.started, turn.active
        try:
            lines = self.log.lines() if self.log else ()
        except OSError:
            return
        for line in lines:
            if any(mark in line for mark in self.MARKS):
                self.observe(line, parsed(line[line.find(b"{"):]))

    def observe(self, line, data):
        # This log has no times, so it counts from when it was written last.
        call = data.get("toolCallId")
        if b"nal.tool_call.start" in line:
            self.calls[call] = data.get("harnessToolName"), self.log.at
        elif b"nal.tool_call." in line:
            self.calls.pop(call, None)
            self.approvals.pop(call, None)
        elif b"Subagent model" in line:
            self.models[data.get("toolId")] = transcript.model_name(data.get("modelId"))
        elif b"client token ring" in line:
            # Subagents write here, too.
            if not self.subagents():
                self.context = self.filled(data.get("usedTokens"), data.get("maxTokens"))
        elif b"requesting" in line:
            self.approvals[call] = self.log.at
        elif b"allowed" in line:
            self.approvals.pop(call, None)
        elif data.get("sessionId") == self.folder.name:
            self.calls, self.approvals, self.models = {}, {}, {}

    def waiting(self, now):
        since = [at for name, at in self.calls.values() if name == "AskQuestion" or name in self.QUICK and now - at >= 3]
        return min([*since, *self.approvals.values()], default=None)

    def subagents(self):
        return [("", self.models.get(call)) for call, (name, _) in self.calls.items() if name == "Task"]

    def hidden(self):
        return False

    def odd(self):
        try:
            with open_shared(self.folder / "grok-last-active-at") as stream:
                asked = seconds(stream.read(19).decode("utf-8") + "+00:00")
        except (OSError, ValueError):
            return False
        return bool(not self.state and asked and asked > self.turns.first + 5)


class Turns(dict):
    """The turns of all Grok 2 sessions by session."""

    OUTCOMES = {"Completed": "ended", "Interrupted": "aborted"}

    def __init__(self, path):
        super().__init__()
        self.log, self.first = Log(path, TAIL), float("inf")

    def update(self):
        for line in self.log.lines():
            if self.first < float("inf") and b"live turn" not in line:
                continue
            data = parsed(line)
            stamp, session, message = seconds(data.get("ts")), data.get("sid"), data.get("msg")
            if not stamp:
                continue
            self.first = min(self.first, stamp)
            if message == "agent-host live turn started":
                self[session] = Turn("started", stamp, stamp)
            elif message == "agent-host live turn settled":
                started = self[session].started if session in self else None
                self[session] = Turn(self.OUTCOMES.get((data.get("ctx") or {}).get("outcome"), "stopped"), started, stamp)


class Grok:
    name, odd = "grok", False

    def __init__(self):
        self.root = Path(os.getenv("GROK_HOME") or Path.home() / ".grok")
        self.turns = Turns(self.root / "logs/unified.jsonl")
        self.models = Folder(self.root, "models_cache.json")
        self.sessions = {}
        self.pids = {}

    def present(self):
        return any((self.root / folder).is_dir() for folder in ("sessions", "agent-host/sessions"))

    def session(self, session, pid=None):
        """The session in its present state. One of Grok 1 may be continued in Grok 2."""
        key = session, pid
        folder = self.root / "agent-host/sessions" / session
        if folder.is_dir():
            if not isinstance(self.sessions.get(key), Grok2):
                self.sessions[key] = Grok2(folder, self.turns, pid)
        elif key not in self.sessions:
            folder = next(self.root.glob(f"sessions/*/{session}"), None)
            if not folder:
                return None
            self.sessions[key] = Grok1(folder, self.models)
        self.sessions[key].update()
        return self.sessions[key]

    def subagents(self, found, now):
        if isinstance(found, Grok2):
            return in_order(found.subagents())
        subs = [self.session(path.name) for path in found.folder.glob("subagents/*")]
        return in_order((sub.title or "", sub.model) for sub in subs if sub and sub.state == "started" and now - sub.active < SILENT)

    def rows(self, now):
        path = self.root / "active_sessions.json"
        self.pids, self.odd = {}, False
        entries = read_json(path, list)
        if entries is None:
            self.odd = path.is_file()
            return
        try:
            self.turns.update()
        except OSError:
            pass
        for data in entries:
            # Nanoseconds, which datetime rejects before Python 3.11.
            session, pid, opened = clean(data.get("session_id")), data.get("pid"), seconds(f"{str(data.get('opened_at'))[:19]}+00:00")
            if not session or not session.replace("-", "").isalnum() or not opened:
                self.odd = True
                continue
            # A session that was killed stays in the list.
            found = self.session(session, pid) if Runs.running(pid, opened) else None
            if not found or found.hidden():
                continue
            if not found.state:
                self.odd = self.odd or found.odd()
                continue
            self.pids[pid] = f"grok:{session}"
            if found.state == "started" and found.started >= opened - 2:
                asked = found.waiting(now)
                state, since = ("waiting", asked) if asked else ("running", found.started)
            elif found.state in ("ended", "stopped") and now - found.active < DONE_FOR:
                state, since = "done" if found.state == "ended" else "stopped", found.active
            else:
                state, since = "idle", found.active
            yield row("grok", session, found.title or untitled("Grok", data.get("cwd")), state, since,
                      self.subagents(found, now), found.model, found.context)


class Runs:
    """Runs that other programs report as runs/<id>.json in the state folder.

    The program writes title, by, pid and started (Unix time) when a run begins, adds ended and
    ok when it is over, and may name the agent session that does the work, so that one is not
    listed twice. A run whose process is gone without an ending was cut off.
    """

    def __init__(self):
        self.files = Folder(state_dir(), "runs/*.json")
        self.sessions = set()
        self.known = {}

    def rows(self, now):
        runs = self.files.read()
        self.sessions, before, self.known = set(), self.known, {}
        for name, data in runs.items():
            started, ended = data.get("started"), data.get("ended")
            if not number(started):
                continue
            # The same file may be used for one run after the other.
            run = before.get(name)
            if not run or run["is"] != (data.get("pid"), started):
                run = {"is": (data.get("pid"), started), "alive": False, "lost": None, "callers": None}
            self.known[name] = run
            if number(ended):
                self.hide(data, now - ended < DONE_FOR)
                if data.get("ok") is not False:
                    continue
                state, since = "failed", ended
            elif run["lost"] is None and self.running(data.get("pid"), started):
                run["alive"] = True
                state, since = "running", started
                if run["callers"] is None:
                    run["callers"] = proc.ancestors(data["pid"])
            else:
                # When it was cut off is only known if we saw it alive before.
                if run["lost"] is None:
                    run["lost"] = now if run["alive"] else started
                state, since = "lost", run["lost"]
            if state != "failed":
                self.hide(data, state == "running" or now - since < SILENT)
            if state == "running" or now - since < DONE_FOR:
                yield {**row("run", name, clean(data.get("title")) or "", state, since, model=transcript.model_name(data.get("model"))),
                       "by": clean(data.get("by")) or "", "session": self.session(data)}

    def pids(self):
        return {run["is"][0]: f"run:{name}" for name, run in self.known.items() if run.get("alive") and run["lost"] is None}

    @staticmethod
    def session(data):
        return data["session"] if isinstance(data.get("session"), str) else None

    def hide(self, data, wanted):
        # Later on, somebody may have resumed that session by hand.
        if wanted and self.session(data):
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
        self.odd, self.why, self.origins = {}, {}, {}
        # Agents that are switched off in the island. Nothing of theirs is read.
        self.hidden = os.getenv("BOBU_HIDDEN", "").split()

    def agents(self):
        """The agents that were ever used on this computer."""
        found = []
        for source in self.sources:
            try:
                if hasattr(source, "present") and source.name not in self.hidden and source.present():
                    found.append(source.name)
            except OSError:
                pass  # Nobody may look into its folder.
        return found

    def unreadable(self, now):
        """Agents whose files have looked unfamiliar for a while. One read may just catch a write halfway."""
        return [name for name, since in self.odd.items() if now - since >= ODD_FOR]

    @staticmethod
    def origin(process):
        """The process of a row, and those that led to it. Some rows only know the program and when it began."""
        pid = process if isinstance(process, int) else proc.started_before(*process)
        return pid, proc.ancestors(pid) if pid else ()

    @staticmethod
    def caller(child, callers, pids, rows):
        """The row of the agent session that started this one, if one did."""
        for pid, name in callers:
            if pid in pids:
                return next((r for r in rows if r["id"] == pids[pid]), None)
            source = "codex" if name.startswith("codex") else "antigravity" if name.startswith(("agy", "antigravity")) else None
            if source:
                # One process serves all their conversations, so take the one that was active last.
                busy = [r for r in rows if r["source"] == source and r["state"] == "running" and r["since"] <= child["since"]
                        and r["id"] not in pids.values() and r is not child]
                return max(busy, key=lambda r: r["since"], default=None)
        return None

    def nest(self, rows):
        """Put what an agent started as a command under the row of that agent."""
        before, self.origins, children = self.origins, {}, []
        pids, reports = {**self.claude.pids, **self.grok.pids}, self.runs.pids()
        for r in rows:
            if process := r.pop("process", None):
                key = r["id"], process
                pid, callers = self.origins[key] = before.get(key) or self.origin(process)
                pids[pid] = r["id"]
            elif r["source"] == "run":
                callers = self.runs.known.get(r["id"][4:], {}).get("callers") or ()
            else:
                continue
            if r["state"] == "running":
                children.append((r, callers))
        # The latest first: whoever started it is still in the list then.
        for child, callers in sorted(children, key=lambda pair: -pair[0]["since"]):
            parent = self.caller(child, callers, pids if child["source"] == "run" else {**reports, **pids}, rows)
            if not parent:
                continue
            rows.remove(child)
            # A report already stands for the agent that does its work.
            if parent["source"] != "run":
                sub = {key: child[key] for key in ("source", "title", "by", "model") if key in child}
                parent.setdefault("subs", []).extend([sub, *child.get("subs", ())])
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
                if name not in self.hidden:
                    rows.extend(source.rows(now))
                    odd = name and source.odd
            except OSError:
                pass
                self.why.pop(name, None)
            except (ValueError, TypeError, AttributeError, KeyError, OverflowError, sqlite3.Error) as error:
                odd, self.why[name] = name, trace(error)
            if odd:
                self.odd.setdefault(name, now)
            else:
                self.odd.pop(name, None)
        known = {r["id"].partition(":")[2]: r for r in rows if r["source"] != "run"}
        for r in rows:
            # The session that does the work knows these.
            worker = known.get(r.pop("session", None), {})
            for key in ("model", "context"):
                if key in worker:
                    r.setdefault(key, worker[key])
        rows = [r for r in rows if r["source"] == "run" or r["id"].partition(":")[2] not in self.runs.sessions]
        rows = self.nest(rows)
        order = ("waiting", "failed", "lost", "running", "done", "stopped")
        return sorted(rows, key=lambda r: (order.index(r["state"]), -r["since"], r["id"]))
