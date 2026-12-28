"""Install, update, run and remove Bobu on a computer that has nothing else: python installer/check.py setup.exe

For the build server. On your own computer it would remove the Bobu you use, so it refuses there.
"""

import csv
import json
import os
import subprocess
import sys
import time
import winreg
from pathlib import Path

APP = Path(os.environ["LOCALAPPDATA"]) / "Programs/Bobu"
CONFIG = Path(os.environ["APPDATA"]) / "tools.bobu.desktop"
CACHE = Path(os.environ["LOCALAPPDATA"]) / "tools.bobu.desktop"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
LICENSES = ("THIRD-PARTY-LICENSES.txt", "RUST-LICENSES.html", "runtime/PYTHON-LICENSE.txt", "runtime/PYTHON-PARTS-LICENSES.txt")
QUIET = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def autostart():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return winreg.QueryValueEx(key, "Bobu")[0]
    except FileNotFoundError:
        return None


def running(name):
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", f"IMAGENAME eq {name}"], capture_output=True, text=True, check=True).stdout
    return sum(1 for line in csv.reader(out.splitlines()) if line and line[0].lower() == name.lower())


def wait(what, condition, seconds=30):
    until = time.time() + seconds
    while not condition():
        if time.time() > until:
            errors = CONFIG / "errors.txt"
            sys.exit(f"Failed: {what}\n{errors.read_text('utf-8') if errors.is_file() else 'No errors were written down.'}")
        time.sleep(0.5)
    print("ok:", what, flush=True)


def bobu(*args):
    # Somewhere else and with a misleading variable, as it may happen on any computer.
    out = subprocess.run([APP / "runtime/python.exe", "-m", "bobu", *args], cwd=os.environ["SystemRoot"],
                         env={**os.environ, "PYTHONHOME": "C:\\nowhere"}, capture_output=True, text=True, timeout=60)
    if out.returncode:
        sys.exit(f"bobu {args} failed: {out.stderr}")
    return out.stdout


def screenshot(file):
    subprocess.run(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Windows.Forms, System.Drawing;"
                    "$b = [Windows.Forms.SystemInformation]::VirtualScreen; $i = New-Object Drawing.Bitmap $b.Width, $b.Height;"
                    "[Drawing.Graphics]::FromImage($i).CopyFromScreen($b.Location, [Drawing.Point]::Empty, $b.Size);"
                    f"$i.Save('{file}')"], check=False)


def main():
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        sys.exit("Only for the build server: this would remove the Bobu that is installed here.")
    setup = Path(sys.argv[1]).resolve()
    subprocess.run([setup, *QUIET, "/TASKS=autostart"], check=True, timeout=180)
    wait("installed, with its licences", lambda: all((APP / name).is_file() for name in ("Bobu.exe", "LICENSE.txt", *LICENSES)))
    wait("starts with Windows", lambda: autostart() == f'"{APP / "Bobu.exe"}"')
    assert json.loads(bobu("status"))["rows"] == []
    # An agent that waits: this very process, as Claude Code would list it.
    claude = Path.home() / ".claude"
    (claude / "projects").mkdir(parents=True, exist_ok=True)
    (claude / "sessions").mkdir(exist_ok=True)
    now = time.time() * 1000
    session = {"sessionId": "bobu-check", "status": "waiting", "pid": os.getpid(), "cwd": str(Path.home()), "name": "Check the installer",
               "statusUpdatedAt": now, "startedAt": now}
    (claude / f"sessions/{os.getpid()}.json").write_text(json.dumps(session), encoding="utf-8")
    print(bobu("doctor"))
    assert [row["state"] for row in json.loads(bobu("status"))["rows"]] == ["waiting"]

    subprocess.Popen([APP / "Bobu.exe"])
    wait("the island runs", lambda: running("Bobu.exe") == 1)
    wait("so does its feed", lambda: running("python.exe") > 1)
    wait("and its page", lambda: running("msedgewebview2.exe") > 0)
    time.sleep(8)
    if len(sys.argv) > 2:
        screenshot(Path(sys.argv[2]).resolve())
    assert running("Bobu.exe") == 1, "It ended by itself"

    subprocess.run([setup, *QUIET], check=True, timeout=180)
    wait("an update ends the running one", lambda: running("Bobu.exe") == 0)
    wait("and keeps the start with Windows", lambda: autostart() is not None)
    # Switched off in the menu, and on again.
    command = autostart()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
        winreg.DeleteValue(key, "Bobu")
        subprocess.run([setup, *QUIET], check=True, timeout=180)
        assert autostart() is None, "An update switched the start with Windows on again"
        winreg.SetValueEx(key, "Bobu", 0, winreg.REG_SZ, command)
    subprocess.run([setup, *QUIET], check=True, timeout=180)
    assert autostart() == command, "An update switched the start with Windows off"
    print("ok: an update keeps what the menu says about it", flush=True)
    subprocess.Popen([APP / "Bobu.exe"])
    wait("it runs again", lambda: running("Bobu.exe") == 1)
    time.sleep(3)
    assert (CACHE / "EBWebView").is_dir(), "The cache is somewhere else"
    kept = {CONFIG / "settings.json": '{"language": "en"}', Path(os.environ["LOCALAPPDATA"]) / "bobu/config.json": '{"commands": {}}'}
    for file, text in kept.items():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    subprocess.run([APP / "unins000.exe", *QUIET], check=True, timeout=180)
    wait("removed", lambda: running("Bobu.exe") == 0 and not APP.exists() and autostart() is None)
    wait("with its cache", lambda: not CACHE.exists())
    assert all(file.is_file() and file.read_text("utf-8") == text for file, text in kept.items()), "The settings are gone"
    print("ok: but not the settings", flush=True)
    if (CONFIG / "errors.txt").is_file():
        print((CONFIG / "errors.txt").read_text("utf-8"))


if __name__ == "__main__":
    main()
