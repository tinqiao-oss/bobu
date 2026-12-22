"""Read session titles, and whether Claude was interrupted, from the agents' own files.

The formats are undocumented, so anything unexpected yields nothing.
"""

import json
from pathlib import Path

from .store import clean, open_shared

_CACHE = {}


def _tail(path, limit):
    """JSON objects from the end of a file."""
    with open_shared(path) as stream:
        start = max(0, stream.seek(0, 2) - limit)
        stream.seek(start)
        lines = stream.read(limit).split(b"\n")
    for line in lines[1:] if start else lines:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            yield row


def _claude(path):
    info, named = {}, False
    for row in _tail(path, 256 * 1024):
        kind = row.get("type")
        if kind == "custom-title" and clean(row.get("customTitle")):
            info["title"], named = clean(row["customTitle"]), True
        elif kind == "ai-title" and not named and clean(row.get("aiTitle")):
            info["title"] = clean(row["aiTitle"])
        elif kind in ("user", "assistant") and not row.get("isSidechain"):
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            first = content[0] if isinstance(content, list) and content else None
            text = first.get("text") if isinstance(first, dict) else None
            info["interrupted"] = isinstance(text, str) and text.startswith("[Request interrupted by user")
    return info


def _codex(path):
    return {row["id"]: clean(row.get("thread_name")) for row in _tail(path, 4 * 1024 * 1024)
            if isinstance(row.get("id"), str)}


def _cached(reader, path):
    try:
        info = path.stat()
        stamp = info.st_mtime_ns, info.st_size
        old = _CACHE.get(path)
        if not old or old[0] != stamp:
            value = reader(path)
            # A single huge record can push the title out of the tail.
            if old and "title" in old[1] and "title" not in value:
                value["title"] = old[1]["title"]
            if len(_CACHE) > 500:
                _CACHE.clear()
            old = _CACHE[path] = (stamp, value)
        return old[1]
    except OSError:
        return {}


def claude(path):
    """Any of title and interrupted for one Claude Code transcript."""
    return _cached(_claude, Path(path))


def codex_title(root, session):
    return _cached(_codex, Path(root) / "session_index.jsonl").get(session)
