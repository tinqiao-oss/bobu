"""Small helpers for reading other programs' files and writing our own. All dates are UTC."""

import functools
import json
import os
import re
import sys
import tempfile
import traceback
from datetime import datetime, timezone
from pathlib import Path

_FRACTION = re.compile(r"\.(\d+)")
_EMAIL = re.compile(r"[^\s/\\]+@[^\s/\\]+\.[A-Za-z]{2,}")


def seconds(value):
    """Unix time of an ISO date, or None."""
    try:
        # Python 3.10 only takes three or six decimals.
        value = _FRACTION.sub(lambda found: "." + found[1][:6].ljust(6, "0"), value)
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        return None


def clean(value):
    if isinstance(value, str) and not _EMAIL.search(value) and value.isprintable():
        return value[:1024] or None
    return None


def is_file(path):
    """pathlib raises if the file is there but may not be looked at, or its drive is locked or does not answer."""
    try:
        return path.is_file()
    except OSError:
        return False


def kind(error):
    """The class of an error, and the number that the system gave it."""
    for name, label in (("winerror", "WinError"), ("errno", "errno")):
        if isinstance(number := getattr(error, name, None), int):
            return f"{type(error).__name__}, {label} {number}"
    return type(error).__name__


def trace(error):
    """What went wrong and where, without the message, which may quote a path or a title."""
    files = [(Path(step.filename), step.lineno) for step in traceback.extract_tb(error.__traceback__)]
    return f"{kind(error)} at " + ", ".join(f"{file.name}:{line}" for file, line in files if file.parent.name == "bobu")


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


@functools.cache
def _create_file():
    """Looking it up takes longer than opening a file."""
    import ctypes as c
    from ctypes import wintypes as w

    create = c.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    return create


def _share_everything(path, flags):
    """Python's own open() makes another program's rename or delete fail while we read."""
    import ctypes as c
    import msvcrt
    from ctypes import wintypes as w

    # GENERIC_READ, share read | write | delete, OPEN_EXISTING.
    handle = _create_file()(os.fspath(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    return msvcrt.open_osfhandle(handle, os.O_RDONLY)


def open_shared(path, buffering=-1):
    """Open another program's file for reading without getting in its way."""
    return open(path, "rb", buffering, opener=_share_everything if sys.platform == "win32" else None)


def read_json(path, kind=dict):
    try:
        if path.suffix != ".json" or path.is_symlink() or not path.is_file():
            return None
        with open_shared(path) as stream:
            raw = stream.read(65537)
        if len(raw) <= 65536:
            # Windows PowerShell 5.1 starts its UTF-8 files with a byte order mark.
            value = json.loads(raw.decode("utf-8-sig"), parse_constant=reject_constant)
            if isinstance(value, kind):
                return value
    except (OSError, ValueError, RecursionError):
        pass
    return None


def reject_constant(value):
    raise ValueError("Invalid numeric constant")
