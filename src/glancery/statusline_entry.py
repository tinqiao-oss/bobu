"""Standalone entrypoint for isolated Python. Keep imports standard-library only."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

_EMAIL = re.compile(r"[^\s/\\]+@[^\s/\\]+\.[A-Za-z]{2,}")
_INACTIVE_STATES = {"", "idle", "done", "completed", "stopped"}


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


def read(path):
    try:
        if path.is_symlink():
            return {}
        with open(path, "rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError, RecursionError):
        return {}


def percentage(value):
    return type(value) in (int, float) and 0 <= value <= 100


def claude_windows(data):
    limits = data.get("rate_limits") or {}
    windows = {}
    for name in ("five_hour", "seven_day"):
        item = limits.get(name)
        used = item.get("used_percentage") if isinstance(item, dict) else None
        windows[name] = ({"used_percent": round(used, 2), "remaining_percent": round(100 - used, 2),
                          "resets_at": iso(item.get("resets_at"))}
                         if percentage(used) else None)
    return windows


def buckets(quota, group=None):
    if isinstance(quota, list):
        for item in quota:
            yield from buckets(item, group)
    elif isinstance(quota, dict):
        if "groups" in quota:
            yield from buckets(quota.get("groups"), group)
        elif any(key in quota for key in ("buckets", "windows")):
            next_group = clean(quota.get("name")) or group
            yield from buckets(quota.get("buckets") or quota.get("windows"), next_group)
        elif any(key in quota for key in ("remaining_fraction", "remainingFraction",
                                          "remaining_percent", "remainingPercent", "used_percent")):
            yield dict(quota, group=quota.get("group") or group)
        else:
            for key, value in quota.items():
                if isinstance(value, dict):
                    yield from buckets(dict(value, name=value.get("name", key)), group)


def normalize_buckets(quota):
    result = []
    for item in buckets(quota):
        remaining = item.get("remaining_percent", item.get("remainingPercent"))
        fraction = item.get("remaining_fraction", item.get("remainingFraction"))
        if percentage(fraction) and fraction <= 1:
            remaining = fraction * 100
        if percentage(item.get("used_percent")):
            remaining = 100 - item["used_percent"]
        if not percentage(remaining):
            continue
        remaining = round(remaining, 2)
        result.append({
            "id": clean(item.get("id")), "group": clean(item.get("group")),
            "name": clean(item.get("name")), "window": clean(item.get("window")),
            "remaining_percent": remaining, "used_percent": round(100 - remaining, 2),
            "resets_at": iso(item.get("reset_time") or item.get("resetTime") or item.get("resets_at")),
        })
    return result


def capture(provider, data):
    if provider == "claude":
        session = clean(data.get("session_id"))
        windows = claude_windows(data)
        if not any(windows.values()):
            return
        snapshot = {"session_id": session, **windows}
    elif provider == "antigravity":
        session = clean(data.get("conversationId") or data.get("conversation_id"))
        snapshot = {
            "conversation_id": session,
            "agent_state": clean(data.get("agentState") or data.get("agent_state")),
            "tool_confirmation_pending": data.get("toolConfirmationPending",
                                                  data.get("tool_confirmation_pending")) is True,
            "quota": normalize_buckets(data.get("quota")),
        }
    else:
        return
    if not session:
        return
    key = hashlib.sha256(session.encode()).hexdigest()[:16]
    path = state_dir() / "snapshots" / provider / (key + ".json")
    previous = read(path)
    now_ts = time.time()
    now = iso(now_ts)
    if provider == "antigravity":
        active = ((snapshot["agent_state"] or "").lower() not in _INACTIVE_STATES
                  or snapshot["tool_confirmation_pending"])
        prev_iso = iso(previous.get("captured_at"))
        prev_age = (now_ts - datetime.fromisoformat(prev_iso.replace("Z", "+00:00")).timestamp()
                    if prev_iso else 9999)
        heartbeat_due = active and prev_age >= 60
        if all(previous.get(k) == v for k, v in snapshot.items()) and not heartbeat_due:
            return
        if not snapshot["quota"] and previous.get("quota"):
            snapshot["quota"] = normalize_buckets(previous["quota"])
            snapshot["quota_at"] = previous.get("quota_at") or previous.get("captured_at")
            if all(previous.get(k) == v for k, v in snapshot.items()) and not heartbeat_due:
                return
    model = data.get("model")
    if isinstance(model, dict):
        model = model.get("display_name") or model.get("id")
    snapshot.update(captured_at=now, model=clean(model or data.get("modelName")),
                    cwd=clean(data.get("cwd")))
    if len(json.dumps(snapshot, indent=2).encode()) <= 65534:
        atomic_json(path, snapshot)


def shell(provider, command):
    """Claude Code on Windows runs status lines in Git Bash, or PowerShell without it."""
    if provider != "claude" or os.name != "nt":
        return {"args": command, "shell": True}
    git = shutil.which("git")
    roots = list(Path(git).parents)[1:3] if git else []
    roots.append(Path(os.getenv("PROGRAMFILES") or "C:/Program Files") / "Git")
    override = os.getenv("CLAUDE_CODE_GIT_BASH_PATH")
    for bash in [Path(override)] if override else [root / "bin/bash.exe" for root in roots]:
        if bash.is_file():
            return {"args": [str(bash), "-c", command]}
    return {"args": ["powershell", "-NoProfile", "-Command", command]}


def main():
    provider = sys.argv[1]
    raw = sys.stdin.buffer.read()
    try:
        capture(provider, json.loads(raw))
    except BaseException:
        pass
    if sys.argv[2:] == ["--chain-id", provider] and provider in ("claude", "antigravity"):
        state = read(state_dir() / "install_state.json")
        command = state[provider]["original"]["command"]
        if command and "statusline_entry.py" not in command:
            output = subprocess.run(**shell(provider, command), input=raw, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=4).stdout
            sys.stdout.buffer.write(output)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
