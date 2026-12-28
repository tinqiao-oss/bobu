"""Run any command and show it in Bobu while it runs.

    python report_run.py "Review the login change" -- codex exec "Review the last commit"

A run that succeeds disappears. One that fails, or is cut off, stays in Bobu for ten minutes.
Input, output and exit code are those of the command, so an agent can call this to start another one.
On Windows, give a prompt with quotes or several lines through standard input (codex exec -).

It needs only Python and this file. The format: docs/reference.md, "Report your own runs".
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def state_folder():
    if os.getenv("BOBU_HOME"):
        return Path(os.environ["BOBU_HOME"]).expanduser()
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData/Local") / "bobu"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/bobu"
    return Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state") / "bobu"


def prepare(folder):
    """Make room for the report, and remove those older than a week."""
    try:
        if folder.parent.is_dir():  # Otherwise Bobu is not in use here.
            folder.mkdir(exist_ok=True)
        for old in folder.glob("report-run-*.json"):
            if time.time() - old.stat().st_mtime > 7 * 86400:
                old.unlink()
    except OSError:
        pass


def write(file, run):
    """A report that cannot be written must not stop the command."""
    try:
        file.write_text(json.dumps(run), encoding="utf-8")
    except OSError:
        pass


def main():
    title, command = sys.argv[1] if len(sys.argv) > 1 else "", sys.argv[2:]
    if command[:1] == ["--"]:
        command = command[1:]
    if not title or not command:
        sys.exit('usage: report_run.py "title" -- command [arguments]')
    program = shutil.which(command[0])  # On Windows this also finds codex.cmd.
    if not program:
        sys.exit(f"report_run.py: {command[0]} was not found")

    folder = state_folder() / "runs"
    prepare(folder)
    file = folder / f"report-run-{os.getpid()}-{time.time_ns()}.json"
    # The island shows the logo of the agent that "by" names. It does not know agy by that name.
    name = Path(program).stem
    run = {"title": title, "by": {"agy": "Antigravity"}.get(name, name), "pid": os.getpid(), "started": time.time()}
    write(file, run)
    code = 1
    try:
        code = subprocess.run([program, *command[1:]]).returncode
    except KeyboardInterrupt:
        code = 130
    finally:
        write(file, {**run, "ended": time.time(), "ok": code in (0, 130)})  # Ctrl+C is no failure.
    return code


if __name__ == "__main__":
    sys.exit(main())
