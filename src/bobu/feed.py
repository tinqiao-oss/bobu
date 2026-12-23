"""Stream live state to a parent program as one JSON object per line.

A line is written only when something changed. The parent may write "refresh" to ask for fresh
quotas, or "refresh claude codex" for some of them. Closing standard input ends the feed, so it
never outlives its parent.
"""

import json
import os
import queue
import sys
import threading
import time

from .live import Live
from .quota import PROVIDERS, WEEK, read_quotas, refresh_quota, stop_all, unreadable_since

FRESH = 600


def merge(saved, codex, now):
    """Drop pools whose week is over, and prefer what a Codex session saw more recently."""
    if codex and ("codex" not in saved or codex[1] > saved["codex"][1]):
        saved = {**saved, "codex": ({"codex": codex[0]}, codex[1])}
    return {name: ({key: item for key, item in pools.items() if not item["resets"] or item["resets"] > now}, at)
            for name, (pools, at) in saved.items()}


def refresh(quotas, now, names=(), config=None):
    for provider in [name for name in PROVIDERS if name in names or not names]:
        pools, at = quotas.get(provider, ({}, 0))
        if not pools or now - at > FRESH:
            threading.Thread(target=refresh_quota, args=(provider,), kwargs={"config": config}, daemon=True).start()


def snapshot(live, now):
    rows = live.rows(now)
    quotas = merge(read_quotas(), live.codex.week, now)
    return {
        "agents": live.agents(),
        "rows": rows,
        # Codex sessions renew theirs all the time, so whole minutes are enough.
        "quota": {k: {**v, "at": int(at // 60 * 60)} for pools, at in quotas.values() for k, v in pools.items()},
        "unreadable": {"state": live.unreadable(now),
                       # After two weeks without one, the account no longer has a weekly limit.
                       "quota": [name for name, (_, at) in quotas.items() if unreadable_since(name) > at > now - 2 * WEEK]},
    }, quotas


def feed(interval=1.0, config=None):
    asked = queue.SimpleQueue()

    def listen():
        for line in sys.stdin:
            command, *names = line.split() or [""]
            if command == "refresh":
                asked.put(names)
        stop_all()
        os._exit(0)

    listener = threading.Thread(target=listen, daemon=True)
    listener.start()
    live, last = Live(), None
    while True:
        now = time.time()
        state, quotas = snapshot(live, now)
        while not asked.empty():
            refresh(quotas, now, asked.get(), config)
        if state != last:
            last = state
            try:
                print(json.dumps(state), flush=True)
            except OSError:
                # The parent is gone. The listener ends the quota commands and then this program.
                listener.join(10)
                os._exit(0)
        time.sleep(interval)
