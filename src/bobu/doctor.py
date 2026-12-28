"""What works here and what does not, to go with a bug report. It names no titles, folders or accounts."""

import os
import platform
import sys
import time
from collections import Counter

from . import __version__
from .feed import merge
from .live import Live
from .quota import PROVIDERS, attempts, command_kind, read_quotas, unreadable_since


def ago(at, now):
    minutes = max(0, int((now - at) / 60))
    return f"{minutes} min ago" if minutes < 120 else f"{minutes // 60} h ago"


def report(config=None):
    now, live = time.time(), Live()
    rows, tried, used = live.rows(now), attempts(), live.agents()
    quotas = merge(read_quotas(), live.codex.week, now)
    lines = [f"bobu {__version__}, Python {platform.python_version()}, {platform.platform()}, {sys.getfilesystemencoding()}"]
    for name in PROVIDERS:
        if name in live.hidden:
            lines.append(f"{name}: switched off")
            continue
        if name not in used:
            lines.append(f"{name}: not used here")
            continue
        states = Counter(row["state"] for row in rows if row["source"] == name)
        parts = [", ".join(f"{n} {state}" for state, n in states.items()) or "idle"]
        if name in live.odd:
            parts.append("state unreadable: " + live.why.get(name, "unfamiliar values"))
        pools, at = quotas.get(name, ({}, 0))
        parts.append(("quota" if pools else "no weekly limit") + f" read {ago(at, now)}" if at else "quota never read")
        if name in tried:
            parts.append(f"asked {ago(tried[name], now)}")
        if since := unreadable_since(name):
            parts.append(f"answer not understood {ago(since, now)}")
        parts.append(f"command: {command_kind(name, config)}")
        if name == "claude" and os.environ.get("BOBU_CLAUDE_QUOTA") == "0":
            parts.append("quota checks off")
        lines.append(f"{name}: " + "; ".join(parts))
    if own := Counter(row["state"] for row in rows if row["source"] == "run"):
        lines.append("reported runs: " + ", ".join(f"{n} {state}" for state, n in own.items()))
    return "\n".join(lines)
