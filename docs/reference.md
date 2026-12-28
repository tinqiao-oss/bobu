# Technical reference

English · [中文](reference.zh-CN.md) · [Back to Bobu](../README.md)

For developers. You do not need any of this to use the island.

## Command line

The part of Bobu that reads the agents is a Python package. It needs Python 3.10 or later and nothing else, and runs on Windows, macOS and Linux.

```sh
python -m pip install .
bobu status
```

| Command | What it does |
|---|---|
| `bobu status` | Prints the current state as JSON. |
| `bobu feed` | Prints a line of JSON whenever something changes. Ends when its standard input closes. The island uses this. |
| `bobu doctor` | Tells what works and what does not, for a bug report. |
| `bobu refresh-quota [claude\|codex\|antigravity\|grok]` | Asks for quotas now. Without a name it asks all of them, **including Claude**, whatever the island is set to. Agents switched off in [`config.json`](#configjson) are left out. |
| `bobu claude-check` | Tells where the `claude` command comes from (the usual place or `config.json`) and what kind of proxy is set. It does not run Claude Code and does not print the proxy. |

You can write these lines to the standard input of `bobu feed`:

| Line | What it does |
|---|---|
| `refresh` | Asks again for quotas that are more than ten minutes old. |
| `hide grok codex` | Stops reading these agents. `hide` alone reads all of them again. |
| `claude-quota on`, `claude-quota off` | Switches Claude quota, which is off at first. `BOBU_CLAUDE_QUOTA=1` in the environment starts with it on. |

## JSON

```json
{"agents": ["claude", "codex"],
 "rows": [{"id": "claude:…", "source": "claude", "title": "Fix the build", "state": "running", "since": 1800000000,
           "model": "Opus 5.6", "context": {"used": 216000, "line": 367000}}],
 "quota": {"claude": {"left": 87.5, "resets": 1800400000, "at": 1799999940, "short": {"left": 0, "resets": 1800010000}}},
 "unreadable": {"state": [], "quota": []}}
```

| Field | Meaning |
|---|---|
| `agents` | The agents that were ever used on this computer. |
| `rows` | The tasks. |
| `state` | `running`, `waiting`, `done` or `stopped`. For [reported runs](#report-your-own-runs): `running`, `failed` or `lost`. |
| `model` | The model of the last answer, or the one chosen for the session. Missing if not known. |
| `context` | `used` is how many tokens the conversation held after the last answer, rounded to thousands. `line` is where the agent compacts it. Missing if not known. |
| `subs` | The running subagents of a task, each with a `source` and a `title`. |
| `quota` | `left` is the percentage left this week, `resets` is when it resets, and `at` is when Bobu read it. `short` is the 5-hour limit, for plans that have one. |
| `unreadable` | Agents whose files (`state`) or quota answer (`quota`) Bobu can no longer read. |
| `missing` | Only in `bobu feed`: command-line tools it could not find. |
| `claude_disabled` | Only in `bobu feed`: whether `config.json` switches Claude quota off. |

- Finished, failed and stopped tasks stay in the list for ten minutes. An unanswered question in Antigravity stays for up to a day.
- Antigravity has two quotas: `antigravity` for Gemini models, and `antigravity_claude` for the Claude and GPT models it offers. Grok has a weekly quota since version 2.
- When one agent starts another with `codex exec`, `claude -p` or `agy -p`, the second one is listed in the `subs` of the first. Bobu finds out who started it from the parent processes. One Codex or Antigravity process can serve several conversations; Bobu then picks the one that was active last.
- Bobu does not see a Codex that has its own `CODEX_HOME`. The script that starts it can [report it](#report-your-own-runs).

## What Bobu reads

| Agent | Tasks | Context used | Compacted at |
|---|---|---|---|
| Claude Code | `~/.claude/sessions/*.json` | The transcript | [Its documented rules](https://code.claude.com/docs/en/model-config#set-the-auto-compact-window): 367,000 for current models unless you change it |
| Codex | Its session files and index | The session file | 90% of the window, or `model_auto_compact_token_limit` in `config.toml` |
| Antigravity | Its index and conversation databases | The conversation database | The limit in that database |
| Grok 1 | `~/.grok/active_sessions.json` and `events.jsonl` of the session | `signals.json` of the session | What `models_cache.json` says, otherwise 85% of the window |
| Grok 2 | `~/.grok/active_sessions.json`, `~/.grok/logs/unified.jsonl` and the log of its background service | The log of its background service | 85% of the window |

**What it keeps.** Bobu opens these files, conversations included, but keeps only titles, what subagents were started for, models, times, states, quotas and context size. A task without a title gets the name of its folder. Bobu also looks at the names, start times and parents of running processes.

**Keys.** Bobu never reads login credentials. The `settings.json` of Claude Code and the `config.toml` of Codex may contain keys. Bobu opens both, but keeps only the values about compacting.

**What it can get wrong**

- None of these formats is documented, so an update of an agent may break them.
- Codex does not record that it waits for approval. Such a task shows as running. The same goes for MCP tools in Grok 2.
- Grok 2 does not say when it waits for approval to write a file. Bobu assumes it after three seconds.
- Grok runs with `-p` are not shown.
- For Claude Code, Bobu does not see settings of a project or options on the command line.
- Agents sometimes compact earlier, for example when a conversation was left alone for long.

## Report your own runs

A script that starts agents or other long jobs can show them in Bobu. For each run it writes a small file, `runs/<id>.json`, in the [state folder](#folders):

```json
{"title": "Review the inbox change", "by": "Review · GPT", "pid": 4711, "started": 1800000000,
 "session": "01a29c48-…", "ended": 1800000300, "ok": false}
```

1. At the start, write `title`, `pid` and `started` (Unix time).
2. At the end, write the file again with `ended` and `ok`.

A successful run disappears. A failed one shows as `failed`. If the process is gone and there is no `ended`, it shows as `lost`. Your script removes its old files itself.

[`examples/report_run.py`](../examples/report_run.py) does this for any command, also when an agent uses it to start another one. It needs only Python:

```sh
python examples/report_run.py "Review the inbox change" -- codex exec "Review the last commit"
```

These are optional:

- `session`: the Codex or Antigravity session that does the work, so that it is not listed twice.
- `model`: an id such as `gpt-6.3-astra`, or a name. Without it, Bobu uses the model of the `session` once it is known.
- `by`: who does the work. If Bobu cannot tell which agent started the run, the island shows it next to the agent named here. Without `by`, such a run appears only in the open panel.

## Quota commands

| Agent | Command |
|---|---|
| Claude Code | `claude -p "/usage"`, which calls no model |
| Codex | `codex app-server` |
| Antigravity | `agy usage --json` |
| Grok | `grok usage --json` |

These tools sign in by themselves and may go online. Bobu asks each of them at most once every five minutes, failed attempts included. If one fails, the last value stays.

### Proxy

Before you turn on Claude quota, check how Claude Code will go online when Bobu starts it:

- A proxy that is set only in a terminal, or in the Windows system settings, usually does not apply.
- A proxy under `env` in `~/.claude/settings.json` may take effect too late, after Claude Code has started.
- Bobu passes on the proxy variables of its own environment. The question it asks before turning on Claude quota shows what kind of proxy it found there. If you change them in Windows, restart Bobu.
- Bobu cannot check your real exit IP.

### config.json

To use another program for a quota, or to switch one off, put a `config.json` in the [state folder](#folders):

```json
{"commands": {"claude": ["/absolute/path/to/wrapper", "--flag"], "codex": null}}
```

- Start a command with the absolute path of a program. Bobu adds the usual arguments. On Windows, do not use `.cmd` or `.bat` files, because they can change quoted arguments.
- `null` switches the quota of that agent off. With `"claude": null` it cannot be turned on in the menu either, and the hint in the panel is gone. The Claude quota of Antigravity is not affected.
- Agents you leave out work as usual.
- If the file is not valid or cannot be read, Bobu asks for no quotas at all.

`bobu feed`, `refresh-quota`, `claude-check` and `doctor` take `--config <path>` to use another file. That file must exist.

## Folders

| Folder | Contents |
|---|---|
| **State folder**<br>Windows: `%LOCALAPPDATA%\bobu`<br>macOS: `~/Library/Application Support/bobu`<br>Linux: `~/.local/state/bobu`, or in `XDG_STATE_HOME` | The last quotas, `config.json` for quotas, and `runs`. Set `BOBU_HOME` to move it. |
| **Island folder**<br>`%APPDATA%\tools.bobu.desktop` | `settings.json`, `place.json`, `errors.txt`, `report.txt` and `config.json` for the island. |

## Build

| To | Run |
|---|---|
| Test | `python -m pytest`, and `cargo test` in `desktop`. The tests use their own home folder and made-up answers. |
| Build the island | `cargo build --release` in `desktop`. The program is `target/release/bobu-desktop.exe`. |
| Build the installer | `python installer/build.py`. It needs [Rust](https://rustup.rs) and [Inno Setup 6](https://jrsoftware.org/isdl.php), and packs the Python that runs it. |
| Prepare a release | Push a tag such as `v0.2.0`. GitHub builds the installer. |
| Draw the pictures again | `python docs/record.py` |

An island you built yourself needs `bobu` on the `PATH`. Otherwise, name the command in `config.json` in the island folder. This is not the same file as the one for quotas.

```json
{"feed": ["C:/path/to/python.exe", "-m", "bobu", "feed"]}
```
