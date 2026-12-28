"""Command-line interface. Provider binaries run only on explicit refresh."""

import argparse
import json
import sys
import threading
import time

from . import __version__, doctor, quota
from .feed import feed, snapshot
from .live import Live
from .quota import PROVIDERS, refresh_quota
from .store import trace


def main(argv=None):
    root = argparse.ArgumentParser(prog="bobu")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="action", required=True)
    stream = commands.add_parser("feed", help="Stream live state as JSON lines")
    commands.add_parser("status", help="Print the current state as JSON")
    refresh = commands.add_parser("refresh-quota", help="Ask the official CLIs for current quotas")
    refresh.add_argument("provider", choices=[*PROVIDERS, "all"], nargs="?", default="all")
    check = commands.add_parser("doctor", help="Tell what works and what does not, for a bug report")
    claude = commands.add_parser("claude-check", help="Inspect Claude quota settings without running Claude Code")
    for parser in (stream, refresh, check, claude):
        parser.add_argument("--config", help="Path to a required config file")
    args = root.parse_args(argv)
    if args.action in ("feed", "doctor", "claude-check"):
        # The island keeps these errors for bug reports, and the message of one may quote a title.
        threading.excepthook = lambda failed: print(trace(failed.exc_value), file=sys.stderr, flush=True)
        try:
            if args.action == "feed":
                return feed(config=args.config)
            if args.action == "claude-check":
                print(json.dumps(quota.claude_check(args.config)))
            else:
                print(doctor.report(args.config))
            return 0
        except Exception as error:
            print(trace(error), file=sys.stderr)
            return 1
    if args.action == "status":
        print(json.dumps(snapshot(Live(), time.time())[0], indent=2))
        return 0
    failed = False
    for name in PROVIDERS if args.provider == "all" else [args.provider]:
        problem = refresh_quota(name, config=args.config)
        failed |= problem is not None
        print(f"{name}: {problem or 'OK'}")
    return int(failed)
