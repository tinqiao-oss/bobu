"""Weekly quotas from the official command-line tools, only when asked and rate-limited.

A provider can have several pools: Antigravity sells Gemini and, separately, other makers'
models. Each pool is {"left": percent, "resets": Unix time or None}, and has "short" with the same
two for its 5-hour limit where there is one and its end is known.
"""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from . import __version__
from .paths import state_dir
from .store import atomic_json, is_file, kind, read_json, reject_constant, seconds

PROVIDERS = ("claude", "codex", "antigravity", "grok")
_ARGS = {"codex": ["app-server"], "antigravity": ["usage", "--json"], "grok": ["usage", "--json"],
         # A local command: it reports usage without calling a model.
         "claude": ["-p", "/usage", "--no-session-persistence", "--strict-mcp-config",
                    "--settings", '{"disableAllHooks": true}']}
WEEK = 7 * 86400
FIVE_HOURS = 5 * 3600
COOLDOWN = 300
MISSING = "Not installed"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_LOCKS = {name: threading.Lock() for name in PROVIDERS}
_GATE = threading.Lock()
# The commands that run right now, or None once the program ends.
_RUNNING = set()


class Unreadable(ValueError):
    """The tool answered, but not in a form we know. Probably an update changed it."""


def understand(parse, answer):
    try:
        return parse(answer)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Unreadable(str(error)) from error


def number(value):
    return type(value) in (int, float) and abs(value) < 1e12


def pool(left, resets, short=None):
    if not number(left) or not 0 <= left <= 100:
        raise ValueError("Expected a percentage")
    # A little that is left is not none: only an empty 5-hour limit is shown.
    found = {"left": round(left, 2) or (0.01 if left else 0), "resets": int(resets) if number(resets) else None}
    try:
        # Only of use with its end: it tells how long a pool that is used up stays so.
        if short and number(short["resets"]):
            found["short"] = pool(short["left"], short["resets"])
    except (ValueError, KeyError, TypeError):
        pass
    return found


def codex_week(limits):
    """Codex names these fields differently in session files and in its app server."""
    windows = {}
    for key in ("primary", "secondary"):
        item = limits.get(key)
        if not isinstance(item, dict):
            continue
        used = item.get("used_percent", item.get("usedPercent"))
        minutes = item.get("window_minutes", item.get("windowDurationMins"))
        if number(used) and minutes in (WEEK // 60, FIVE_HOURS // 60):
            windows.setdefault(minutes, {"left": 100 - used, "resets": item.get("resets_at", item.get("resetsAt"))})
    week = windows.get(WEEK // 60)
    return pool(week["left"], week["resets"], windows.get(FIVE_HOURS // 60)) if week else None


def parse_codex(result):
    found = codex_week((result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {})
    if not found:
        raise ValueError("Missing the weekly window")
    return {"codex": found}


def parse_antigravity(result):
    weeks, shorts = {}, {}
    for group in result["command"]["data"]["groups"]:
        name = "antigravity_claude" if "claude" in str(group.get("name")).lower() else "antigravity"
        for item in group.get("buckets") or []:
            window = item.get("window")
            if window == "weekly" and name not in weeks:
                weeks[name] = {"left": item["remaining_fraction"] * 100, "resets": seconds(item.get("reset_time"))}
            # The 5-hour limit. Something odd in it leaves it out, not the week.
            elif window == "5h" and name not in shorts and number(left := item.get("remaining_fraction")):
                shorts[name] = {"left": left * 100, "resets": seconds(item.get("reset_time"))}
    if not weeks:
        raise ValueError("Missing weekly buckets")
    return {name: pool(week["left"], week["resets"], shorts.get(name)) for name, week in weeks.items()}


def parse_grok(result):
    if result.get("status") != "ok":
        # It understood us, but could not find out. OSError keeps this apart from an unknown answer.
        raise OSError("Grok could not read the quota")
    if result["period"] != "weekly":
        raise ValueError("Missing the weekly limit")
    # Paid extra usage may go beyond the plan.
    return {"grok": pool(100 - min(100, result["usedPercent"]), seconds(result.get("resetsAt")))}


def claude_reset(text, now):
    """"Dec 29, 12pm" is local time, and only a date in another year has one: "Jan 5, 2027, 12pm". Without it, take
    the year in which the date falls in the coming week."""
    found = re.match(r"([A-Z][a-z]{2}) (\d+)(?:, (\d{4}))?(?:, | at )(\d+)(?::(\d+))?(am|pm)", text)
    if not found or found[1] not in MONTHS:
        return None
    month, day = MONTHS.index(found[1]) + 1, int(found[2])
    hour, minute = int(found[4]) % 12 + 12 * (found[6] == "pm"), int(found[5] or 0)
    year = datetime.fromtimestamp(now).year
    for candidate in (int(found[3]),) if found[3] else (year, year + 1):
        try:
            stamp = datetime(candidate, month, day, hour, minute).timestamp()
        except ValueError:
            continue
        if now - 3600 <= stamp <= now + WEEK + 86400:
            return stamp
    return None


def parse_claude(text, now=None):
    now = now or time.time()
    found = re.search(r"Current week \(all models\): (\d+(?:\.\d+)?)% used(?:[^\n]*?\bresets ([^\n]*))?", text)
    if not found and "Total cost:" in text:
        # What it says instead with an API key or another maker's models. They have no weekly limit.
        return {}
    if not found and "using your" in text and "% used" not in text:
        # A subscription, but it could not find out, for example without a connection.
        raise OSError("Claude could not read the quota")
    if not found:
        raise ValueError("Missing the weekly line")
    # The 5-hour limit. Without it the week is still worth showing.
    session = re.search(r"Current session: (\d+(?:\.\d+)?)% used(?:[^\n]*?\bresets ([^\n]*))?", text)
    ends = session and claude_reset(session[2] or "", now)
    # The date is guessed from a month and a day, so one far off is a misreading.
    short = ends and ends <= now + FIVE_HOURS + 600 and {"left": 100 - min(100, float(session[1])), "resets": ends}
    return {"claude": pool(100 - float(found[1]), claude_reset(found[2] or "", now), short)}


def path(provider):
    return state_dir() / "quota" / f"{provider}.json"


def unreadable_since(provider):
    """When an answer could last not be understood, or 0. A newer reading overrules it."""
    found = (read_json(path(provider)) or {}).get("unreadable")
    return found if number(found) else 0


def attempts():
    """When each provider was last asked."""
    found = read_json(state_dir() / "quota/attempts.json") or {}
    return {name: at for name, at in found.items() if number(at)}


def read_quotas():
    """{provider: (pools, seen at)} for every provider that was ever read."""
    result = {}
    for provider in PROVIDERS:
        data = read_json(path(provider)) or {}
        try:
            result[provider] = ({str(k): pool(v["left"], v["resets"], v.get("short")) for k, v in data["pools"].items()},
                                float(data["at"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return result


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate config key")
    return result


def _read_config(config):
    if config is not None and (not isinstance(config, (str, Path)) or not config):
        raise ValueError("Expected a config path")
    file = state_dir() / "config.json" if config is None else Path(config)
    try:
        before = os.lstat(file)
    except FileNotFoundError:
        if config is None:
            return {}
        raise
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400:
        raise ValueError("Expected a regular config file")

    def opener(path, flags):
        return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    with open(file, "rb", opener=opener) as stream:
        current = os.fstat(stream.fileno())
        if not stat.S_ISREG(current.st_mode) or current.st_size > 65536:
            raise ValueError("Invalid config file or size")
        if before.st_ino and current.st_ino and not os.path.samestat(before, current):
            raise ValueError("Config file changed while opening")
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Config file too large")
    return json.loads(raw.decode("utf-8-sig"), parse_constant=reject_constant, object_pairs_hook=_unique)


def _override(provider, config):
    """A command prefix, [] for normal lookup, or None to disable refreshes."""
    data = _read_config(config)
    if not isinstance(data, dict) or data.keys() - {"commands"}:
        raise ValueError("Expected only commands in config")
    commands = data.get("commands", {})
    if not isinstance(commands, dict) or commands.keys() - set(PROVIDERS):
        raise ValueError("Expected commands for known providers")
    for cmd in commands.values():
        if cmd is None:
            continue
        if not isinstance(cmd, list) or not cmd or any(not isinstance(s, str) or "\x00" in s for s in cmd):
            raise ValueError("Expected a non-empty command array of strings")
        if not os.path.isabs(cmd[0]) or not Path(cmd[0]).is_file():
            raise ValueError("Expected an absolute path to a command file")
        if os.name == "nt" and cmd[0].lower().endswith((".cmd", ".bat")):
            raise ValueError("Batch files cannot preserve quoted command arguments")
    return commands.get(provider, [])


def _command(provider, cmd):
    if cmd is None:
        raise ValueError(f"{provider} is disabled")
    if cmd:
        return [*cmd, *_ARGS[provider]]
    name = {"antigravity": "agy"}.get(provider, provider)
    if os.name == "nt":
        # Do not let a project-local executable shadow the CLI on PATH.
        candidates = (Path(folder) / (name + ext) for folder in os.get_exec_path()
                      if os.path.isabs(folder) for ext in (".exe", ".cmd"))
        exe = next((str(file) for file in candidates if is_file(file)), None)
    else:
        exe = shutil.which(name)
    if not exe:
        # Where their installers put them. A program that was already running does not get the new PATH.
        home = Path.home()
        folders = {"agy": (home / ".gemini/bin", Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local") / "agy/bin", home / ".local/bin"),
                   "claude": (home / ".local/bin",), "grok": (home / ".grok/bin",)}.get(name, ())
        exe = next((str(file) for folder in folders for file in (folder / (name + ".exe"), folder / name) if is_file(file)), None)
    if not exe:
        raise FileNotFoundError(name)
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        # With /s, cmd takes off the outer quotes and leaves those around the path, which may hold a space or an &.
        return f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /s /c ""{exe}" {subprocess.list2cmdline(_ARGS[provider])}"'
    return [exe, *_ARGS[provider]]


def switched_off(provider, config=None):
    """Whether the config file says so. This does not look for the command."""
    try:
        return _override(provider, config) is None
    except (OSError, ValueError, RecursionError):
        return False


def command_kind(provider, config=None):
    """How the command would be found, without saying where it is."""
    try:
        cmd = _override(provider, config)
    except (OSError, ValueError, RecursionError) as error:
        return f"invalid config file ({kind(error)})"
    try:
        return "switched off" if cmd is None else "from the config file" if cmd else _command(provider, cmd) and "found"
    except FileNotFoundError:
        return "not found"


def claude_check(config=None):
    """Only local hints for the confirmation dialog. Never return a command or a proxy value."""
    try:
        cmd = _override("claude", config)
    except (OSError, ValueError, RecursionError):
        command = "invalid"
    else:
        if cmd is None:
            command = "disabled"
        elif cmd:
            command = "config"
        else:
            try:
                _command("claude", cmd)
                command = "default"
            except FileNotFoundError:
                command = "missing"

    proxy = "none"
    for key in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        if value := os.environ.get(key, "").strip():
            if re.match(r"socks[a-z0-9]*://", value, re.I):
                proxy = "socks"
            elif key.lower() != "all_proxy":
                proxy = "http"
            break

    bypass = os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""
    domains = {"*", "anthropic.com", ".anthropic.com", "*.anthropic.com", "api.anthropic.com",
               "claude.ai", ".claude.ai", "*.claude.ai"}
    hosts = (re.sub(r"^([^:]+):\d+$", r"\1", entry) for entry in re.split(r"[,\s]+", bypass.lower()))
    return {"command": command, "proxy": proxy, "no_proxy_bypass": any(host in domains for host in hosts)}


def binary(provider, config=None):
    return _command(provider, _override(provider, config))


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
                if "authentication required" in str(response.get("error")):
                    return None
                if "error" in response:
                    raise ValueError("RPC error")
                return response["result"]
        raise ValueError("Incomplete reply")

    send("initialize", 1, clientInfo={"name": "bobu", "version": __version__})
    send("initialized")
    limits = send("account/rateLimits/read", 2)
    # Without a ChatGPT login, as with an API key or another maker's models, there is no weekly limit.
    return {} if limits is None else understand(parse_codex, limits)


def stop_tree(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()


def stop_all():
    """End the commands that are still running and start no more, because this program ends."""
    global _RUNNING
    with _GATE:
        running, _RUNNING = list(_RUNNING or ()), None
    threads = [threading.Thread(target=stop_tree, args=(process,)) for process in running]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def _start(command, env, output):
    with _GATE:
        if _RUNNING is None:
            raise OSError("This program ends")
        process = subprocess.Popen(command, cwd=state_dir(), env=env, stdin=subprocess.PIPE, stdout=output,
                                   stderr=subprocess.DEVNULL, start_new_session=os.name != "nt",
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        _RUNNING.add(process)
        return process


def request(provider, config=None):
    return _run(provider, binary(provider, config=config))


def _run(provider, command):
    # A neutral folder keeps project hooks and instructions out, and Claude's own variables
    # would make it act as part of the session that started us.
    state_dir().mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k == "CLAUDE_CONFIG_DIR" or not k.startswith("CLAUDE")}
    # A pipe stays open as long as anything the command left running, so only a conversation gets one.
    with nullcontext(subprocess.PIPE) if provider == "codex" else tempfile.TemporaryFile(dir=state_dir()) as output:
        process = _start(command, env, output)
        try:
            with process as opened:
                return _answer(provider, opened, output)
        finally:
            with _GATE:
                if _RUNNING is not None:
                    _RUNNING.discard(process)


def _answer(provider, process, output):
    if provider != "codex":
        process.stdin.close()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            stop_tree(process)
            raise
        if process.returncode:
            raise ValueError("Usage command failed")
        output.seek(0)
        raw = output.read()
        if provider == "claude":
            return understand(parse_claude, raw.decode("utf-8", "replace"))
        parse = parse_grok if provider == "grok" else parse_antigravity
        return understand(lambda text: parse(json.loads(text)), raw)

    result = []

    def exchange():
        try:
            result.append(rpc(process))
        except Unreadable as error:
            result.append(error)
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
    if isinstance(result[0], Unreadable):
        raise result[0]
    return result[0]


def refresh_quota(provider, config=None):
    """Return None when fresh data was saved, otherwise why not. Failures count towards the cooldown."""
    if not _LOCKS[provider].acquire(blocking=False):
        return "Refresh in progress"
    try:
        try:
            cmd = _override(provider, config)
        except (OSError, ValueError, RecursionError) as error:
            return f"Failed ({kind(error)}). Check the config file."
        if cmd is None:
            return "Disabled"
        try:
            command = _command(provider, cmd)
        except FileNotFoundError:
            # Nobody was asked, so once it is installed there is nothing to wait for.
            return MISSING
        with _GATE:
            now, asked = time.time(), attempts()
            if 0 <= now - asked.get(provider, 0) < COOLDOWN:
                return "Cooldown active"
            atomic_json(state_dir() / "quota/attempts.json", {**asked, provider: now})
        at, pools = time.time(), _run(provider, command)
        data = {"at": at, "pools": pools}
        # A week that was used has an end.
        if any(item["left"] < 100 and item["resets"] is None for item in pools.values()):
            data["unreadable"] = time.time()
        atomic_json(path(provider), data)
        return None
    except Unreadable:
        # Without an earlier value this account may just have no weekly limit.
        if data := read_json(path(provider)):
            atomic_json(path(provider), {**data, "unreadable": time.time()})
        return "Unknown answer. An update of the CLI may have changed it."
    except (TimeoutError, subprocess.TimeoutExpired):
        return "Timed out. Check the official CLI."
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        return f"Failed ({kind(error)}). Check the official CLI."
    finally:
        _LOCKS[provider].release()
