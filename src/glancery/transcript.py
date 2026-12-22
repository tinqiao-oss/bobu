"""Read a session's title and last activity from the agent's own local transcript.

Hooks do not say when an approval was answered, when Claude was interrupted, or that a
long turn is still moving. The transcript does. Only the title and timestamps leave this
module. The formats are undocumented, so anything unexpected yields nothing and the board
falls back to hook events.
"""

import json
from datetime import datetime
from pathlib import Path

from .store import clean, iso, open_shared

TAIL = 256 * 1024
_CACHE = {}


def seconds(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def _tail(path, limit):
    """Return (mtime, complete JSON lines) from the end of a file, or None."""
    try:
        if path.suffix != ".jsonl" or path.is_symlink() or not path.is_file():
            return None
        info = path.stat()
        with open_shared(path) as stream:
            start = max(0, info.st_size - limit)
            stream.seek(start)
            lines = stream.read(limit).split(b"\n")
        rows = []
        for line in lines[1:] if start else lines:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        return info.st_mtime, rows
    except OSError:
        return None


def _claude(path):
    found = _tail(path, TAIL)
    if not found:
        return {}
    info = {}
    named = False
    pending = {}
    for row in found[1]:
        kind = row.get("type")
        if kind == "custom-title" and clean(row.get("customTitle")):
            info["title"], named = clean(row["customTitle"]), True
        elif kind == "ai-title" and not named and clean(row.get("aiTitle")):
            info["title"] = clean(row["aiTitle"])
        elif kind in ("user", "assistant") and not row.get("isSidechain") and iso(row.get("timestamp")):
            info["active_at"] = iso(row["timestamp"])
            content = (row.get("message") or {}).get("content")
            blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
            for block in blocks:
                if block.get("type") == "tool_use":
                    pending[block.get("id")] = info["active_at"]
                elif block.get("type") == "tool_result":
                    pending.pop(block.get("tool_use_id"), None)
            text = blocks[0].get("text") if blocks else None
            info["interrupted"] = isinstance(text, str) and text.startswith("[Request interrupted by user")
    if pending:
        info["pending_since"] = min(pending.values())
    return info


def _codex(path):
    found = _tail(path, 0)
    return {"active_at": iso(found[0])} if found else {}


def _codex_titles(path):
    found = _tail(path, 4 * 1024 * 1024)
    return {row["id"]: clean(row.get("thread_name")) for row in found[1]
            if isinstance(row.get("id"), str)} if found else {}


def _cached(reader, path):
    try:
        info = path.stat()
    except OSError:
        return {}
    stamp = (info.st_mtime_ns, info.st_size)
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


def inspect(source, session, path):
    """Return any of title, active_at, pending_since and interrupted for one session."""
    try:
        if source == "claude":
            return _cached(_claude, Path(path)) if path else {}
        if source == "codex":
            info = dict(_cached(_codex, Path(path))) if path else {}
            titles = _cached(_codex_titles, Path.home() / ".codex/session_index.jsonl")
            if titles.get(session):
                info["title"] = titles[session]
            return info
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        pass
    return {}
