"""Stream live state to a parent program as one JSON object per line.

A line is written only when something changed. The parent may write "refresh" to ask for
fresh quotas; closing standard input ends the feed, so it never outlives its parent.
"""

import json
import os
import sys
import threading
import time

from .live import Live
from .quota import read_quotas, refresh_quota
from .transcript import seconds

FRESH = 600


def expired(window, now):
    return bool(window.get("resets_at")) and seconds(window["resets_at"]) <= now


def weekly(quotas, codex, now):
    """Lowest-noise view: {provider: (remaining percent of the week, seen at)}."""
    found = {}
    claude = quotas["claude"]["seven_day"]
    if claude and not expired(claude, now):
        found["claude"] = claude["remaining_percent"], seconds(claude["captured_at"])
    for provider in ("codex", "antigravity"):
        data = quotas[provider] or {"windows": []}
        for item in data["windows"]:
            # Antigravity also sells other makers' models; its own come first.
            if item["window"] in ("7d", "weekly") and not expired(item, now):
                found[provider] = item["remaining_percent"], seconds(data["captured_at"])
                break
    if codex and ("codex" not in found or codex[1] > found["codex"][1]):
        found["codex"] = codex
    return found


def refresh(found, now):
    for provider in ("claude", "codex", "antigravity"):
        if provider not in found or now - found[provider][1] > FRESH:
            threading.Thread(target=refresh_quota, args=(provider,), daemon=True).start()


def feed(interval=1.0):
    asked = threading.Event()

    def listen():
        for line in sys.stdin:
            if line.strip() == "refresh":
                asked.set()
        os._exit(0)

    threading.Thread(target=listen, daemon=True).start()
    live, last = Live(), None
    while True:
        now = time.time()
        rows = live.rows(now)
        found = weekly(read_quotas(), live.codex.weekly(now), now)
        if asked.is_set():
            asked.clear()
            refresh(found, now)
        state = {"rows": rows, "quota": {name: round(value[0]) for name, value in found.items()}}
        if state != last:
            last = state
            print(json.dumps(state), flush=True)
        time.sleep(interval)
