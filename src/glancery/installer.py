"""Merge hook registrations and remember exactly which entries we own."""

import copy
import json
import os
import shlex
import sys
import time
from pathlib import Path

from .paths import state_dir
from .store import atomic_json

EVENTS = {
    "claude": ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure", "Notification", "SessionEnd"),
    "codex": ("SessionStart", "UserPromptSubmit", "Stop", "Interrupt", "SessionEnd"),
    "antigravity": ("SessionStart", "Stop"),
}


def config_paths(provider):
    home = Path.home()
    if provider == "claude":
        settings = home / ".claude/settings.json"
        return settings, settings
    if provider == "codex":
        return home / ".codex/hooks.json", None
    return home / ".gemini/config/hooks.json", home / ".gemini/antigravity-cli/settings.json"


def load_config(path):
    if path.is_symlink():
        raise ValueError(f"Refusing linked configuration: {path}")
    if not path.exists():
        return {}
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def command(script, provider, *args):
    def quote(value):
        if os.name == "nt":
            return '"' + value + '"'
        return shlex.quote(value)

    entry = Path(__file__).resolve().with_name(script + "_entry.py")
    return " ".join([quote(sys.executable), "-I -S -B", quote(str(entry)), provider, *args])


def registrations(provider):
    result = {}
    for name in EVENTS[provider]:
        handler = {"type": "command", "command": command("hook", provider, name), "timeout": 2}
        if provider == "antigravity":
            result[name] = [handler]
        else:
            entry = {"hooks": [handler]}
            if name == "Notification":
                entry["matcher"] = "permission_prompt"
            result[name] = entry
    return result


def remove_hooks(config, provider, owned):
    if provider == "antigravity":
        group = config.get("glancery")
        if not isinstance(group, dict):
            return
        for name, entries in owned.items():
            handlers = group.get(name)
            if isinstance(handlers, list):
                for item in entries:
                    if item in handlers:
                        handlers.remove(item)
                if not handlers:
                    del group[name]
        if not group:
            del config["glancery"]
        return
    hooks = config.get("hooks", {})
    for name, item in owned.items():
        entries = hooks.get(name, [])
        for group in list(entries):
            if not isinstance(group, dict):
                continue
            handlers = group.get("hooks")
            owned_handler = item["hooks"][0]
            if isinstance(handlers, list) and owned_handler in handlers:
                handlers.remove(owned_handler)
                if not handlers:
                    entries.remove(group)
                if not entries:
                    del hooks[name]
                break


def add_hooks(config, provider, owned):
    if provider == "antigravity":
        if "glancery" in config:
            raise ValueError("The glancery hook group already contains unmanaged entries")
        config["glancery"] = owned
        return
    hooks = config.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("Expected hooks to be an object")
    for name, item in owned.items():
        entries = hooks.setdefault(name, [])
        if not isinstance(entries, list):
            raise ValueError(f"Expected a handler array for {name}")
        if item in entries:
            raise ValueError(f"Untracked hook already present for {name}")
        entries.append(item)


def configure(provider, installing):
    path, settings_path = config_paths(provider)
    manifest = state_dir() / "install_state.json"
    state = load_config(manifest)
    prior = state.get(provider)
    if not installing and not prior:
        return "Not installed"
    files = {p: load_config(p) for p in (path, settings_path) if p}
    before = copy.deepcopy(files)
    if prior:
        remove_hooks(files[path], provider, prior["hooks"])
        if settings_path:
            settings = files[settings_path]
            if settings.get("statusLine") == prior["wrapper"]:
                if "original" in prior:
                    settings["statusLine"] = prior["original"]
                else:
                    settings.pop("statusLine")
    if installing:
        entry = {"hooks": registrations(provider)}
        add_hooks(files[path], provider, entry["hooks"])
        if settings_path:
            settings = files[settings_path]
            args = []
            if "statusLine" in settings:
                original = settings["statusLine"]
                if not isinstance(original, dict) or not isinstance(original.get("command"), str):
                    raise ValueError("Cannot safely chain this statusLine")
                if "statusline_entry.py" in original["command"]:
                    raise ValueError("Untracked statusLine wrapper detected")
                entry["original"] = original
                args = ["--chain-id", provider]
            wrapper = {"type": "command", "command": command("statusline", provider, *args)}
            if provider == "antigravity":
                wrapper["enabled"] = True
                if "original" in entry:
                    for opt in ("padding", "stack_with_default"):
                        if opt in entry["original"]:
                            wrapper[opt] = entry["original"][opt]
            entry["wrapper"] = wrapper
            settings["statusLine"] = wrapper
        state[provider] = entry
        if len(json.dumps(state, indent=2).encode()) >= 65536:
            raise ValueError("Installation state exceeds 64 KiB")
    else:
        del state[provider]

    changes = [p for p in files if files[p] != before[p]]
    for target in changes:
        if target.exists():
            backup = target.with_name(f"{target.name}.glancery-{time.time_ns()}.bak")
            atomic_json(backup, before[target])
    if installing and prior != state[provider]:
        atomic_json(manifest, state)
    for target in changes:
        atomic_json(target, files[target])
    if not installing:
        atomic_json(manifest, state)
    return "Installed" if installing else "Uninstalled"


def install(provider):
    return configure(provider, True)


def uninstall(provider):
    return configure(provider, False)


def doctor(provider):
    path, settings_path = config_paths(provider)
    entry = load_config(state_dir() / "install_state.json").get(provider)
    if not entry:
        return "Not installed"
    config = load_config(path)
    if entry["hooks"] != registrations(provider):
        return "Reinstall with the current Python executable"
    if provider == "antigravity":
        good = config.get("glancery") == entry["hooks"]
    else:
        good = all(item in config.get("hooks", {}).get(name, [])
                   for name, item in entry["hooks"].items())
    if settings_path and load_config(settings_path).get("statusLine") != entry["wrapper"]:
        return "Missing or changed statusLine"
    return "OK" if good else "Missing or changed hooks"
