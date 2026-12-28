"""Stream live state to a parent program as one JSON object per line.

A line is written only when something changed. The parent may write "refresh" to ask for fresh
quotas, and "hide grok codex" to stop reading these agents, which BOBU_HIDDEN names from the start.
"hide" alone reads them all again. Closing standard input ends the feed, so it never outlives its parent.
Claude quota checks start off unless BOBU_CLAUDE_QUOTA is 1. Write "claude-quota on" or "claude-quota off" to change it.
"""

import json
import os
import sys
import threading
import time

from .live import Live
from .quota import MISSING, PROVIDERS, WEEK, command_kind, read_quotas, refresh_quota, stop_all, unreadable_since

FRESH = 600
# Whose command-line tool was not found when its quota was last to be refreshed.
_MISSING = set()


def merge(saved, codex, now):
    """A pool whose week is over is None until it is read again. Prefer what a Codex session saw more recently."""
    if codex and ("codex" not in saved or codex[1] > saved["codex"][1]):
        saved = {**saved, "codex": ({"codex": codex[0]}, codex[1])}
    # After two weeks without a reading, the account no longer has a weekly limit.
    return {name: ({key: item if not item["resets"] or item["resets"] > now else None for key, item in pools.items()}, at)
            for name, (pools, at) in saved.items() if at > now - 2 * WEEK}


def ask(provider, config=None):
    """The island keeps what comes over standard error for bug reports."""
    problem = refresh_quota(provider, config=config)
    (_MISSING.add if problem == MISSING else _MISSING.discard)(provider)
    # These are no problems.
    if problem and not problem.startswith(("Refresh", "Disabled", "Cooldown", MISSING)):
        print(f"{provider} quota: {problem}", file=sys.stderr, flush=True)


def refresh(quotas, now, hidden=(), config=None, claude_quota=False):
    for provider in PROVIDERS:
        if provider in hidden or (provider == "claude" and not claude_quota):
            continue
        pools, at = quotas.get(provider, ({}, 0))
        if None in pools.values() or now - at > FRESH:
            threading.Thread(target=ask, args=(provider,), kwargs={"config": config}, daemon=True).start()


def snapshot(live, now, claude_quota=True):
    rows = live.rows(now)
    quotas = {name: found for name, found in merge(read_quotas(), live.codex.week, now).items()
              if name not in live.hidden and (name != "claude" or claude_quota)}
    return {
        "agents": live.agents(),
        "rows": rows,
        # Codex sessions renew theirs all the time, so whole minutes are enough.
        "quota": {k: v and {**v, "at": int(at // 60 * 60)} for pools, at in quotas.values() for k, v in pools.items()},
        "unreadable": {"state": live.unreadable(now),
                       "quota": [name for name, (pools, at) in quotas.items() if pools and unreadable_since(name) > at]},
    }, quotas


def feed(interval=1.0, config=None):
    live, last = Live(), None
    lock = threading.Lock()
    asked, check_config = False, True
    claude_quota = os.environ.get("BOBU_CLAUDE_QUOTA") == "1"

    def listen():
        nonlocal asked, check_config, claude_quota
        for line in sys.stdin:
            command, *names = line.split() or [""]
            with lock:
                if command == "refresh":
                    asked = True
                elif command == "claude-quota" and names in (["on"], ["off"]):
                    claude_quota = names == ["on"]
                    check_config = True
                elif command == "hide":
                    live.hidden = names
        stop_all()
        os._exit(0)

    listener = threading.Thread(target=listen, daemon=True)
    listener.start()
    while True:
        now = time.time()
        with lock:
            if asked or check_config:
                claude_disabled = command_kind("claude", config) == "switched off"
                check_config = False
            enabled = claude_quota and not claude_disabled
            refresh_now, asked = asked, False
        state, quotas = snapshot(live, now, claude_quota=enabled)
        state["claude_disabled"] = claude_disabled
        state["missing"] = [name for name in state["agents"] if name in _MISSING]
        if refresh_now:
            with lock:
                refresh(quotas, now, live.hidden, config, claude_quota=enabled and claude_quota)
        if state != last:
            last = state
            try:
                print(json.dumps(state), flush=True)
            except OSError:
                # The parent is gone. The listener ends the quota commands and then this program.
                listener.join(10)
                os._exit(0)
        time.sleep(interval)
