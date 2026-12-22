"""Standalone entrypoint for isolated Python. Keep imports standard-library only."""

import os
import sys

if __name__ == "__main__" and os.environ.get("GLANCERY_WRAPPED_RUN_ID"):
    try:
        sys.stdout.buffer.write(b"{}\n")
        sys.stdout.buffer.flush()
    except BaseException:
        pass
    raise SystemExit(0)

import json
import re
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

_EMAIL = re.compile(r"[^\s/\\]+@[^\s/\\]+\.[A-Za-z]{2,}")


def state_dir():
    if override := os.getenv("GLANCERY_HOME"):
        return Path(override).expanduser().absolute()
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local") / "glancery"
    if sys.platform == "darwin":
        return home / "Library/Application Support/glancery"
    return Path(os.getenv("XDG_STATE_HOME") or home / ".local/state") / "glancery"


def clean(value):
    if isinstance(value, str) and not _EMAIL.search(value) and value.isprintable():
        return value[:1024] or None
    return None


def iso(value):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            stamp = datetime.fromtimestamp(value, timezone.utc)
        elif isinstance(value, str):
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            return None
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError, OSError):
        return None


def atomic_json(path, data):
    body = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(body)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def process_started_at(pid):
    if not isinstance(pid, int) or not 0 < pid < 2**32:
        return None
    try:
        if sys.platform == "win32":
            import ctypes as c
            from ctypes import wintypes as w

            api = c.WinDLL("kernel32", use_last_error=True)
            api.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
            api.OpenProcess.restype = w.HANDLE
            api.CloseHandle.argtypes = (w.HANDLE,)
            api.GetExitCodeProcess.argtypes = (w.HANDLE, c.POINTER(w.DWORD))
            api.GetProcessTimes.argtypes = (w.HANDLE,) + (c.POINTER(w.FILETIME),) * 4
            handle = api.OpenProcess(0x1000, False, pid)
            if not handle:
                return None
            try:
                code = w.DWORD()
                if not api.GetExitCodeProcess(handle, c.byref(code)) or code.value != 259:
                    return None
                created, exited, kernel, user = (w.FILETIME() for _ in range(4))
                if api.GetProcessTimes(handle, created, exited, kernel, user):
                    ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
                    return (ticks - 116444736000000000) / 10_000_000
                return None
            finally:
                api.CloseHandle(handle)
        if sys.platform.startswith("linux"):
            fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
            if fields[0] in (b"Z", b"X"):
                return None
            boot = Path("/proc/stat").read_bytes().split(b"btime ")[1].split()[0]
            return int(boot) + int(fields[19]) / os.sysconf("SC_CLK_TCK")
        import subprocess
        import time

        try:
            output = subprocess.run(
                ["ps", "-p", str(pid), "-o", "stat=", "-o", "lstart="],
                capture_output=True, timeout=1, env={"LC_ALL": "C"},
            ).stdout.decode().split(None, 1)
        except subprocess.TimeoutExpired:
            return None
        if output and not output[0].startswith("Z"):
            return time.mktime(time.strptime(output[1].strip(), "%a %b %d %H:%M:%S %Y"))
    except (OSError, ValueError, IndexError, OverflowError, TimeoutError):
        pass
    return None


def write_event(event):
    ns = time.time_ns()
    event = dict(event, ts=iso(ns / 1e9), event_id=uuid.uuid4().hex)
    path = state_dir() / "events" / event["ts"][:10] / f"{ns}_{event['event_id'][:8]}.json"
    atomic_json(path, event)
    return event


KINDS = {
    "SessionStart": "session_start",
    "UserPromptSubmit": "turn_start",
    "Stop": "turn_end",
    "StopFailure": "turn_failed",
    "Notification": "waiting_approval",
    "Interrupt": "turn_interrupted",
    "SessionEnd": "session_end",
}


def capture():
    provider = sys.argv[1]
    if provider not in ("claude", "codex", "antigravity"):
        return
    data = json.load(sys.stdin.buffer)
    agy = provider == "antigravity"
    name = data.get("hookEventName" if agy else "hook_event_name") or sys.argv[2]
    kind = KINDS[name]
    session = clean(data.get("conversationId" if agy else "session_id"))
    if not session:
        return
    event = {"source": provider, "session_id": session, "kind": kind,
             "cwd": clean(data.get("cwd")), "model": clean(data.get("modelName" if agy else "model")),
             "transcript_path": None if agy else clean(data.get("transcript_path"))}
    if provider == "claude":
        event["turn_id"] = clean(data.get("prompt_id"))
        if name == "Notification" and data.get("notification_type", "permission_prompt") != "permission_prompt":
            return
        if name == "Stop":
            event["background_tasks"] = len(data.get("background_tasks") or [])
        if name == "StopFailure":
            event["outcome"] = "error"
        if os.getenv("CLAUDE_PID", "").isdigit():
            pid = int(os.environ["CLAUDE_PID"])
            event.update(pid=pid, process_started_at=process_started_at(pid))
    elif provider == "codex":
        event["turn_id"] = clean(data.get("turn_id"))
    elif name == "Stop":
        reason = data.get("terminationReason")
        if data.get("error") or reason == "ERROR":
            event.update(kind="turn_failed", outcome="error")
        elif reason == "USER_CANCELED":
            event.update(kind="turn_interrupted", outcome="cancelled")
        else:
            event["fully_idle"] = bool(data.get("fullyIdle", True))
    if name == "SessionEnd":
        event["outcome"] = clean(data.get("reason"))
    write_event({k: v for k, v in event.items() if v is not None})


if __name__ == "__main__":
    try:
        capture()
    except BaseException:
        pass
    try:
        sys.stdout.buffer.write(b"{}\n")
        sys.stdout.buffer.flush()
    except BaseException:
        pass
