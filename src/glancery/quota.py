"""Weekly quotas from the official command-line tools, only when asked and rate-limited.

A provider can have several pools: Antigravity sells Gemini and, separately, other makers'
models. Each pool is {"left": percent, "resets": Unix time or None}.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .paths import state_dir
from .store import atomic_json, read_json, seconds

PROVIDERS = ("claude", "codex", "antigravity")
WEEK = 7 * 86400
COOLDOWN = 300
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_LOCKS = {name: threading.Lock() for name in PROVIDERS}
_GATE = threading.Lock()


def number(value):
    return type(value) in (int, float) and abs(value) < 1e12


def pool(left, resets):
    if not number(left) or not 0 <= left <= 100:
        raise ValueError("Expected a percentage")
    return {"left": round(left, 2), "resets": int(resets) if number(resets) else None}


def codex_week(limits):
    """Codex names these fields differently in session files and in its app server."""
    for key in ("primary", "secondary"):
        item = limits.get(key) or {}
        if item.get("window_minutes", item.get("windowDurationMins")) == WEEK // 60:
            used = item.get("used_percent", item.get("usedPercent"))
            if number(used):
                return pool(100 - used, item.get("resets_at", item.get("resetsAt")))
    return None


def parse_codex(result):
    found = codex_week((result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {})
    if not found:
        raise ValueError("Missing the weekly window")
    return {"codex": found}


def parse_antigravity(result):
    pools = {}
    for group in result["command"]["data"]["groups"]:
        name = "antigravity_claude" if "claude" in str(group.get("name")).lower() else "antigravity"
        for item in group.get("buckets") or []:
            if item.get("window") == "weekly" and name not in pools:
                pools[name] = pool(item["remaining_fraction"] * 100, seconds(item.get("reset_time")))
    if not pools:
        raise ValueError("Missing weekly buckets")
    return pools


def claude_reset(text, now):
    """"Dec 29, 12pm": local time without a year, so take the one that falls in the coming week."""
    found = re.match(r"([A-Z][a-z]{2}) (\d+)(?:, | at )(\d+)(?::(\d+))?(am|pm)", text)
    if not found or found[1] not in MONTHS:
        return None
    month, day = MONTHS.index(found[1]) + 1, int(found[2])
    hour, minute = int(found[3]) % 12 + 12 * (found[5] == "pm"), int(found[4] or 0)
    year = datetime.fromtimestamp(now).year
    for candidate in (year, year + 1):
        try:
            stamp = datetime(candidate, month, day, hour, minute).timestamp()
        except ValueError:
            continue
        if now - 3600 <= stamp <= now + WEEK + 86400:
            return stamp
    return None


def parse_claude(text, now=None):
    found = re.search(r"Current week \(all models\): (\d+(?:\.\d+)?)% used(?:\W+resets (.*))?", text)
    if not found:
        raise ValueError("Missing the weekly line")
    return {"claude": pool(100 - float(found[1]), claude_reset(found[2] or "", now or time.time()))}


def path(provider):
    return state_dir() / "quota" / f"{provider}.json"


def read_quotas():
    """{provider: (pools, seen at)} for every provider that was ever read."""
    result = {}
    for provider in PROVIDERS:
        data = read_json(path(provider)) or {}
        try:
            result[provider] = ({str(k): pool(v["left"], v["resets"]) for k, v in data["pools"].items()},
                                float(data["at"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return result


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
        exe = next((str(file) for file in (Path.home() / folder / (name + ".exe"), Path.home() / folder / name)
                    if file.is_file()), None)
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


def refresh_quota(provider):
    """Return None when fresh data was saved, otherwise why not. Failures count towards the cooldown."""
    if not _LOCKS[provider].acquire(blocking=False):
        return "Refresh in progress"
    try:
        with _GATE:
            attempts = read_json(state_dir() / "quota/attempts.json") or {}
            now = time.time()
            if number(attempts.get(provider)) and 0 <= now - attempts[provider] < COOLDOWN:
                return "Cooldown active"
            attempts[provider] = now
            atomic_json(state_dir() / "quota/attempts.json", attempts)
        atomic_json(path(provider), {"at": time.time(), "pools": request(provider)})
        return None
    except (TimeoutError, subprocess.TimeoutExpired):
        return "Timed out. Check the official CLI."
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        return f"Failed ({type(error).__name__}). Check the official CLI."
    finally:
        _LOCKS[provider].release()
