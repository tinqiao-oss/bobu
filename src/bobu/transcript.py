"""Read titles, models, sizes and whether Claude was interrupted from the agents' own files.

The formats are undocumented, so anything unexpected yields nothing.
"""

import json
import re
from pathlib import Path

from .store import clean, open_shared

_CACHE = {}
_EFFORT = re.compile(r"(-(t|tiered))?(-(minimal|low|medium|high|xhigh|max))?$")
_NAMES = {"gpt": "GPT", "glm": "GLM", "deepseek": "DeepSeek"}


def model_name(value, effort=False):
    """"claude-opus-5-6" as "Opus 5.6". With effort, the id may end with a tier and an effort that are not part of the name."""
    value = clean(value)
    if not value or value.startswith("<"):
        return None
    value = re.sub(r"(-20\d{6}|\[[^]]*\])+$", "", value.rpartition("/")[2])
    if effort:
        value = _EFFORT.sub("", value)
    value = re.sub(r"(?<=-)(\d{1,2})-(\d{1,2})(?=-|$)", r"\1.\2", value.removeprefix("claude-"))
    words = [_NAMES.get(w, w[:1].upper() + w[1:]) for w in value.split("-") if w]
    return " ".join(words)[:40] or None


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


def inside(data, *keys):
    """The value behind these keys, or None where the data looks different."""
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def _used(usage):
    """How full the context is after an answer: all that was read, from the cache or not, and the answer."""
    parts = (usage.get(key) for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))
    return sum(part for part in parts if type(part) is int)


def _claude(path):
    info, named = {}, False
    for row in _tail(path, 256 * 1024):
        kind = row.get("type")
        if kind == "custom-title" and clean(row.get("customTitle")):
            info["title"], named = clean(row["customTitle"]), True
        elif kind == "ai-title" and not named and clean(row.get("aiTitle")):
            info["title"] = clean(row["aiTitle"])
        elif kind == "system" and row.get("subtype") == "compact_boundary":
            info["used"] = inside(row, "compactMetadata", "postTokens")
        elif kind in ("user", "assistant"):
            message = row.get("message")
            if kind == "assistant" and isinstance(message, dict) and (model := model_name(message.get("model"))):
                info["submodel" if row.get("isSidechain") else "model"] = model
                if not row.get("isSidechain"):
                    info["id"] = message["model"]
                    if isinstance(message.get("usage"), dict):
                        info["used"] = _used(message["usage"])
            if row.get("isSidechain"):
                continue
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
            # A single huge record can push them out of the tail.
            for key in ("title", "model", "submodel", "id", "used"):
                if old and key in old[1]:
                    value.setdefault(key, old[1][key])
            if len(_CACHE) > 500:
                _CACHE.clear()
            old = _CACHE[path] = (stamp, value)
        return old[1]
    except OSError:
        return {}


def claude(path):
    """Any of title, model and its id, submodel (of a subagent), used (tokens in the context) and interrupted
    for one Claude Code transcript."""
    return _cached(_claude, Path(path))


def codex_title(root, session):
    return _cached(_codex, Path(root) / "session_index.jsonl").get(session)
