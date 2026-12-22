"""Command-line interface. Provider binaries run only on explicit refresh."""

import argparse
import json
import time

from . import __version__
from .feed import feed, snapshot
from .live import Live
from .quota import PROVIDERS, refresh_quota


def main(argv=None):
    root = argparse.ArgumentParser(prog="glancery")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="action", required=True)
    stream = commands.add_parser("feed", help="Stream live state as JSON lines")
    commands.add_parser("status", help="Print the current state as JSON")
    refresh = commands.add_parser("refresh-quota", help="Ask the official CLIs for current quotas")
    refresh.add_argument("provider", choices=[*PROVIDERS, "all"], nargs="?", default="all")
    for parser in (stream, refresh):
        parser.add_argument("--config", help="Path to a required config file")
    args = root.parse_args(argv)
    if args.action == "feed":
        return feed(config=args.config)
    if args.action == "status":
        print(json.dumps(snapshot(Live(), time.time())[0], indent=2))
        return 0
    failed = False
    for name in PROVIDERS if args.provider == "all" else [args.provider]:
        problem = refresh_quota(name, config=args.config)
        failed |= problem is not None
        print(f"{name}: {problem or 'OK'}")
    return int(failed)
