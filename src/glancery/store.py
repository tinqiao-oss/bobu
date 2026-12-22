"""Immutable event files and replaceable snapshots. All dates are UTC."""

import json
import os
import re
import sys
import tempfile
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from .paths import state_dir

_EMAIL = re.compile(r"[^\s/\\]+@[^\s/\\]+\.[A-Za-z]{2,}")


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


def clean(value):
    if isinstance(value, str) and not _EMAIL.search(value) and value.isprintable():
        return value[:1024] or None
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


def write_event(event):
    ns = time.time_ns()
    event = dict(event, ts=iso(ns / 1e9), event_id=uuid.uuid4().hex)
    path = state_dir() / "events" / event["ts"][:10] / f"{ns}_{event['event_id'][:8]}.json"
    atomic_json(path, event)
    return event


def _share_everything(path, flags):
    """Python's own open() makes another program's rename or delete fail while we read."""
    import ctypes as c
    import msvcrt
    from ctypes import wintypes as w

    create = c.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    # GENERIC_READ, share read | write | delete, OPEN_EXISTING.
    handle = create(os.fspath(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    return msvcrt.open_osfhandle(handle, os.O_RDONLY)


def open_shared(path):
    """Open another program's file for reading without getting in its way."""
    return open(path, "rb", opener=_share_everything if sys.platform == "win32" else None)


def read_json(path):
    try:
        if path.suffix != ".json" or path.is_symlink() or not path.is_file():
            return None
        with open_shared(path) as stream:
            raw = stream.read(65537)
        if len(raw) <= 65536:
            value = json.loads(raw.decode("utf-8"), parse_constant=reject_constant)
            if isinstance(value, dict):
                return value
    except (OSError, ValueError, RecursionError):
        pass
    return None


def reject_constant(value):
    raise ValueError("Invalid numeric constant")


def records(directory):
    try:
        for path in directory.glob("*.json"):
            if data := read_json(path):
                yield data
    except OSError:
        return


def read_events(days=2):
    today = datetime.now(timezone.utc).date()
    for offset in range(days):
        day = today - timedelta(days=offset)
        yield from records(state_dir() / "events" / day.isoformat())


def prune(retention_days=7):
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=retention_days)
    for path in (state_dir() / "events").glob("????-??-??"):
        try:
            day = date.fromisoformat(path.name)
            if path.is_symlink() or not path.is_dir() or day >= cutoff:
                continue
            for event in path.glob("*.json"):
                event.unlink(missing_ok=True)
            path.rmdir()
        except (ValueError, OSError):
            continue
