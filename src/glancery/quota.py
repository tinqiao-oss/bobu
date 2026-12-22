"""Passive quota reads and explicit, rate-limited official CLI requests."""

import json
import math
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .paths import state_dir
from .statusline_entry import normalize_buckets, percentage
from .store import atomic_json, clean, iso, read_json, records

_LOCKS = {name: threading.Lock() for name in ("claude", "codex", "antigravity")}
_GATE = threading.Lock()


def snapshots():
    return state_dir() / "snapshots"


def duration(minutes):
    if type(minutes) not in (int, float) or not 0 < minutes < 10**9:
        return "Unknown"
    for unit, size in (("d", 1440), ("h", 60), ("m", 1)):
        if minutes % size == 0:
            return f"{minutes // size:g}{unit}"
    return f"{minutes:g}m"


def parse_codex(result):
    limits = (result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {}
    windows = []
    for key in ("primary", "secondary"):
        item = limits.get(key) or {}
        used = item.get("usedPercent")
        if percentage(used):
            windows.append({"window": duration(item.get("windowDurationMins")),
                            "used_percent": round(used, 2), "remaining_percent": round(100 - used, 2),
                            "resets_at": iso(item.get("resetsAt"))})
    if not windows:
        raise ValueError("Missing quota windows")
    credits = limits.get("rateLimitResetCredits") or result.get("rateLimitResetCredits") or {}
    snapshot = {"windows": windows}
    if type(credits.get("availableCount")) is int:
        snapshot["available_count"] = credits["availableCount"]
    return snapshot


def parse_antigravity(result):
    windows = normalize_buckets(result["command"]["data"]["groups"])
    if not windows:
        raise ValueError("Missing quota buckets")
    return {"windows": windows}


def parse_claude(text):
    """The reset time in this text has no year and a named zone, so it is left out."""
    windows = [{"window": window, "used_percent": float(found[1])}
               for window, label in (("5h", "Current session"), ("7d", r"Current week \(all models\)"))
               if (found := re.search(label + r": (\d+(?:\.\d+)?)% used", text))]
    if not windows:
        raise ValueError("Missing usage lines")
    return {"windows": windows}


def read_quotas():
    claude = {"five_hour": None, "seven_day": None}
    for data in records(snapshots() / "claude"):
        stamp = iso(data.get("captured_at"))
        for name, old in claude.items():
            item = data.get(name)
            if not stamp or (old and old["captured_at"] >= stamp) or not isinstance(item, dict):
                continue
            used = item.get("used_percent")
            if percentage(used):
                claude[name] = {"used_percent": used, "remaining_percent": 100 - used,
                                "resets_at": iso(item.get("resets_at")), "captured_at": stamp,
                                "source": "passive_statusline"}
    manual = read_json(snapshots() / "manual/claude.json") or {}
    stamp = iso(manual.get("captured_at"))
    for item in normalize_buckets(manual.get("windows")):
        name = {"5h": "five_hour", "7d": "seven_day"}.get(item["window"])
        if name and stamp and (not claude[name] or claude[name]["captured_at"] < stamp):
            claude[name] = {key: item[key] for key in ("used_percent", "remaining_percent", "resets_at")}
            claude[name].update(captured_at=stamp, source="manual")
    quotas = {"claude": claude, "codex": None, "antigravity": None}
    for provider in ("codex", "antigravity"):
        manual = read_json(snapshots() / "manual" / f"{provider}.json") or {}
        stamp = iso(manual.get("captured_at"))
        windows = normalize_buckets(manual.get("windows"))
        if windows and stamp:
            quotas[provider] = {"windows": windows, "captured_at": stamp, "source": "manual"}
            if type(manual.get("available_count")) is int:
                quotas[provider]["available_count"] = manual["available_count"]
    for data in records(snapshots() / "antigravity"):
        stamp = iso(data.get("quota_at") or data.get("captured_at"))
        old = quotas["antigravity"]
        if not stamp or (old and old["captured_at"] >= stamp):
            continue
        windows = normalize_buckets(data.get("quota"))
        if windows:
            quotas["antigravity"] = {"windows": windows, "captured_at": stamp,
                                     "source": "passive_statusline"}
    return quotas


def cooldowns():
    data = read_json(snapshots() / "cooldowns.json") or {}
    now = time.time()
    return {name: max(0, math.ceil(data[name] - now))
            if type(data.get(name)) in (float, int) and 0 < data[name] < 1e12 else 0
            for name in _LOCKS}


@contextmanager
def reservation():
    """Serialize the short read-modify-write across CLI and server processes."""
    with _GATE:
        snapshots().mkdir(parents=True, exist_ok=True)
        with open(snapshots() / ".refresh.lock", "a+", encoding="utf-8", newline="\n") as stream:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    stream.seek(0)
                    try:
                        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX)
                yield


def binary(provider):
    name = {"antigravity": "agy"}.get(provider, provider)
    if os.name == "nt":
        # Do not let a project-local executable shadow the CLI on PATH.
        candidates = (Path(folder) / (name + ext) for folder in os.get_exec_path()
                      if os.path.isabs(folder) for ext in (".exe", ".cmd"))
        exe = next((str(file) for file in candidates if file.is_file()), None)
    else:
        exe = shutil.which(name)
    folder = {"agy": ".gemini/bin", "claude": ".local/bin"}.get(name)
    if not exe and folder:
        for file in (name + ".exe", name):
            path = Path.home() / folder / file
            if path.is_file():
                exe = str(path)
                break
    if not exe:
        raise FileNotFoundError(name)
    args = [exe, *{"codex": ["app-server"], "agy": ["usage", "--json"],
                   # A local command: it reports usage without calling a model.
                   "claude": ["-p", "/usage", "--no-session-persistence", "--strict-mcp-config",
                              "--settings", '{"disableAllHooks": true}']}[name]]
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", *args]
    return args


def rpc(process):
    def send(method, request_id=None, **params):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        process.stdin.write(json.dumps(message).encode() + b"\n")
        process.stdin.flush()
        if request_id is None:
            return
        for line in process.stdout:
            try:
                response = json.loads(line)
            except ValueError:
                continue
            if not isinstance(response, dict) or "method" in response:
                continue
            if response.get("id") == request_id:
                if "error" in response:
                    raise ValueError("RPC error")
                return response["result"]
        raise ValueError("Incomplete reply")

    send("initialize", 1, clientInfo={"name": "glancery", "version": "0.1.0"})
    send("initialized")
    return parse_codex(send("account/rateLimits/read", 2))


def stop_tree(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()


def request(provider):
    # A neutral folder keeps project hooks and instructions out, and Claude's own variables
    # would make it act as part of the session that started us.
    state_dir().mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k == "CLAUDE_CONFIG_DIR" or not k.startswith("CLAUDE")}
    with subprocess.Popen(binary(provider), cwd=state_dir(), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=os.name != "nt") as process:
        if provider != "codex":
            try:
                raw, _ = process.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                stop_tree(process)
                raise
            if process.returncode:
                raise ValueError("Usage command failed")
            if provider == "claude":
                return parse_claude(raw.decode("utf-8", "replace"))
            return parse_antigravity(json.loads(raw))

        result = []

        def exchange():
            try:
                result.append(rpc(process))
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                pass

        thread = threading.Thread(target=exchange, daemon=True)
        thread.start()
        thread.join(15)
        if thread.is_alive():
            stop_tree(process)
            raise TimeoutError
        process.stdin.close()
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            stop_tree(process)
        if not result:
            raise ValueError("No rate limits returned")
        return result[0]


def save_manual(provider, snapshot):
    if provider not in _LOCKS:
        raise ValueError("Unsupported provider")
    windows = normalize_buckets(snapshot.get("windows"))
    if not windows:
        raise ValueError("Expected normalized quota windows")
    data = {"captured_at": iso(snapshot.get("captured_at")) or iso(time.time()),
            "windows": windows, "source": "manual"}
    if type(snapshot.get("available_count")) is int:
        data["available_count"] = snapshot["available_count"]
    if len(json.dumps(data, indent=2).encode()) > 65534:
        raise ValueError("Snapshot too large")
    atomic_json(snapshots() / "manual" / f"{provider}.json", data)


def refresh_quota(provider, cooldown=300):
    def cached(**extra):
        return {"snapshot": read_quotas()[provider],
                "cooldown_remaining_s": cooldowns().get(provider, 0), **extra}

    if provider not in _LOCKS:
        raise ValueError("Unsupported provider")
    lock = _LOCKS[provider]
    if not lock.acquire(blocking=False):
        return cached(note="Refresh in progress")
    try:
        with reservation():
            if cooldowns()[provider]:
                return cached(note="Cooldown active")
            path = snapshots() / "cooldowns.json"
            data = read_json(path) or {}
            data[provider] = time.time() + max(300, int(cooldown))
            atomic_json(path, data)
        save_manual(provider, request(provider))
        return cached()
    except (TimeoutError, subprocess.TimeoutExpired):
        return cached(error=f"{provider} timed out. Check the official CLI.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return cached(error=f"Could not refresh {provider}. Check the official CLI and local storage.")
    finally:
        lock.release()
