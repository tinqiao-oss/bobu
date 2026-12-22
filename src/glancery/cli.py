"""Command-line interface. Provider binaries run only on explicit refresh."""

import argparse
import json
import os
import sys

from . import __version__, installer, proc
from .feed import feed
from .quota import refresh_quota, save_manual
from .server import current_state, serve
from .store import clean, write_event


def auto_parent(env):
    families = {
        "claude": env.get("CLAUDE_CODE_SESSION_ID"),
        "codex": env.get("CODEX_THREAD_ID") or env.get("CODEX_SESSION_ID"),
        "antigravity": env.get("ANTIGRAVITY_CONVERSATION_ID"),
    }
    matches = [(key, value) for key, value in families.items() if value]
    if len(matches) == 1:
        source, session = matches[0]
        return {"parent_source": source, "parent_session_id": clean(session)}
    return {"caller_ambiguous": True} if matches else {}


def emit(args):
    if args.quota_codex:
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            raise ValueError("Expected a quota object on stdin")
        save_manual("codex", data)
        return {"saved": "codex"}
    if not args.kind or not clean(args.run_id) or not clean(args.source):
        raise ValueError("Provide --kind, --run-id and a valid source")
    event = {}
    for field in ("kind", "run_id", "source", "label", "model", "role", "cwd", "parent_source",
                  "parent_session_id", "parent_run_id", "retry_of", "pid", "exit_code",
                  "answer_present", "outcome", "log_path"):
        value = getattr(args, field)
        if isinstance(value, str):
            value = clean(value)
        if value is not None:
            event[field] = value
    if args.pid is not None:
        event["process_started_at"] = proc.process_started_at(args.pid)
    if args.auto_parent and not args.parent_session_id and not args.parent_run_id:
        event.update(auto_parent(os.environ))
    return write_event(event)


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Expected a positive number")
    return number


def parser():
    root = argparse.ArgumentParser(prog="glancery")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="action", required=True)
    board = commands.add_parser("serve", help="Start the loopback dashboard")
    board.add_argument("--port", type=int, default=8765)
    board.add_argument("--retention-days", type=positive, default=7)
    status = commands.add_parser("status", help="Print passive state as JSON")
    commands.add_parser("feed", help="Stream live state as JSON lines, without hooks")
    for sub in (board, status):
        sub.add_argument("--days", type=positive, default=2)
    for action in ("install", "uninstall", "doctor"):
        sub = commands.add_parser(action)
        sub.add_argument("provider", choices=[*installer.EVENTS, "all"], nargs="?", default="all")
    refresh = commands.add_parser("refresh-quota")
    refresh.add_argument("provider", choices=[*installer.EVENTS, "all"])
    for sub in (board, refresh):
        sub.add_argument("--cooldown", type=positive, default=300, help="Seconds, minimum 300")
    report = commands.add_parser("emit", help="Report one run event or a cached Codex quota")
    report.add_argument("--quota-codex", action="store_true", help="Read a normalized JSON snapshot from stdin")
    report.add_argument("--kind", choices=["run_start", "run_update", "run_end"])
    report.add_argument("--source", default="worker")
    for flag in ("run-id", "label", "model", "role", "cwd", "parent-source", "retry-of", "log-path"):
        report.add_argument("--" + flag)
    report.add_argument("--parent-session", dest="parent_session_id")
    report.add_argument("--parent-run", dest="parent_run_id")
    report.add_argument("--pid", type=positive)
    report.add_argument("--exit-code", type=int)
    report.add_argument("--answer-present", action=argparse.BooleanOptionalAction)
    report.add_argument("--auto-parent", action="store_true")
    report.add_argument("--outcome", choices=["ok", "error", "cancelled", "empty_answer"])
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action == "serve":
            serve(args.port, args.days, args.retention_days, args.cooldown)
            return 0
        if args.action == "feed":
            feed()
        if args.action == "status":
            result = current_state(args.days)
        elif args.action == "emit":
            result = emit(args)
        else:
            names = installer.EVENTS if args.provider == "all" else [args.provider]
            if args.action == "refresh-quota":
                result = {name: refresh_quota(name, args.cooldown) for name in names}
                print(json.dumps(result, indent=2))
                return int(any("error" in response for response in result.values()))
            for name in names:
                print(f"{name}: {getattr(installer, args.action)(name)}")
                if name == "codex" and args.action == "install":
                    print("Run /hooks inside Codex to review and trust the Glancery hooks.")
            return 0
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, TypeError, OverflowError, AttributeError, KeyError) as error:
        print(f"glancery: {error}", file=sys.stderr)
        return 1
