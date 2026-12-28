<picture><source media="(prefers-color-scheme: dark)" srcset="icon/white.svg"><img src="icon/black.svg" width="96" alt=""></picture>

# Bobu

English · [中文](README.zh-CN.md)

A small island on the Windows desktop. It shows which coding agent is waiting for you, what is running, and whether your weekly quotas will last.

![The closed island lights up when Claude begins to work, shows that Antigravity waits, and opens into a panel with the tasks and quotas](docs/bobu.en.gif)

- **Claude Code, OpenAI Codex, Google Antigravity and Grok Build** in one place, with their subagents.
- **Will the week last?** The tick on each quota is the time left until it resets. Green beyond it is spare. A thin yellow line before it is what was used up too fast.
- **Is the conversation getting long?** Each task shows how many tokens it holds. When its ring is full, the agent compacts the conversation.
- **Keeps to itself.** It installs no hooks, changes no agent configuration, reads no login credentials and sends nothing anywhere itself.
- **Quiet.** While it is closed nothing moves, except that a logo springs up once when its agent begins, and it takes about 1% of one processor core. Four styles, dark and light, English and Chinese.

![The four styles: plain, dial, notch and discs](docs/styles.en.png)

## Install

Download the setup file from the [latest release](https://github.com/tinqiao-oss/bobu/releases/latest) and run it. It is for 64-bit Windows 11, or 10 from version 2004, and needs no Python and no administrator rights.

It is not signed yet. Windows may warn about an unknown publisher (choose "More info", then "Run anyway"), and Smart App Control may block it where that is switched on. GitHub [builds every release](.github/workflows/build.yml) from this source; `SHA256SUMS.txt` next to it has the checksum.

Rest the cursor on the island, or press `Ctrl+Alt+G`, to open it. Everything else is in the menu of its tray icon and explained in the [guide](desktop/README.md).

- Bobu never looks for updates by itself. **Look for a newer version** in the menu opens the release page.
- Claude Code and Codex may also run on an API key or on models of others, such as DeepSeek, Kimi or GLM. The island then shows the name of that model and no quota.
- **Claude quota checks are off by default.** Claude tasks and context show up right away from local files. To check quota too, right-click the tray icon, choose **Claude quota** and confirm. [Check your proxy settings first](#quotas) if you rely on one.
- Bobu runs the official command-line tools in the background for enabled quotas at startup, when the panel opens and every half hour. To disable a provider, set it to `null` in [`config.json`](#quotas) before starting Bobu.
- With only the desktop app of Antigravity, you see its tasks but no quota. That comes from its command-line tool `agy`, which the app does not bring along: [install it](https://antigravity.google/docs/getting-started) as well. It normally uses the sign-in of the app; otherwise run `agy login` once.
- It does not see agents that run in WSL, in a container or on another computer.
- Uninstalling keeps the settings, the last quotas and the error log. To remove these as well, delete the folders `%APPDATA%\tools.bobu.desktop` and `%LOCALAPPDATA%\bobu`, which also hold any `config.json` of your own.

## If something is wrong

**Report a problem** in the menu writes down what works and what does not, and opens it as a text file. It should hold no titles, folders or names, but have a look before you add it to an [issue](https://github.com/tinqiao-oss/bobu/issues/new). Please also name the version of the agent it is about: an update often changes the files Bobu reads.

## Use without the island

The part that reads the state is a Python 3.10+ package without dependencies. It also runs on macOS and Linux.

```sh
python -m pip install .
bobu status
```

- `bobu status` prints the current state as JSON.
- `bobu feed` prints one JSON line whenever something changes and ends when its standard input closes. The island runs this. Writing `refresh` to its standard input refreshes quotas older than ten minutes. After `hide grok codex` it no longer reads these agents, and after `hide` it reads all of them again.
- `bobu doctor` tells what works and what does not, for a bug report.
- `bobu refresh-quota [claude|codex|antigravity|grok]` asks the official command-line tools directly. With no provider it asks all of them, including Claude, unless disabled in `config.json`. The tray setting only controls the feed.
- `bobu claude-check` reports the command source and proxy hints locally, without running Claude Code or printing proxy values.

```json
{"agents": ["claude", "codex"],
 "rows": [{"id": "claude:…", "source": "claude", "title": "Fix the build", "state": "running", "since": 1800000000,
           "model": "Opus 5.6", "context": {"used": 216000, "line": 367000}}],
 "quota": {"claude": {"left": 87.5, "resets": 1800400000, "at": 1799999940, "short": {"left": 0, "resets": 1800010000}}},
 "unreadable": {"state": [], "quota": []}}
```

`agents` lists those that were ever used on this computer. `bobu feed` also has `missing` for command-line tools it could not find and `claude_disabled` for an explicit Claude opt-out in `config.json`. The feed omits Claude quota by default. Set `BOBU_CLAUDE_QUOTA=1` at startup or write `claude-quota on` or `claude-quota off` to its standard input.

A state is `running`, `waiting`, `done` or `stopped`, or for [reported runs](#report-your-own-runs) `running`, `failed` or `lost`. Finished and failed ones are listed for ten minutes, an unanswered question in Antigravity for up to a day.

`context` is how many tokens the conversation held after the last answer, in thousands, and at how many the agent compacts it. The `line` is missing where it is not known, as for other models in Claude Code.

A row with running subagents lists them as `subs`, each with a `source` and a `title`. Both a row and a subagent carry a `model` when it is known: the one of the last answer or the one chosen for the session. A reported run is listed there too, and so are Codex, Claude Code and Antigravity when another agent starts them as a command (`codex exec`, `claude -p`, `agy -p`). The session that started them is found through their parent processes. A Codex that a script gave its own `CODEX_HOME` is not seen, but that script can [report the run](#report-your-own-runs). Antigravity and Codex serve several conversations from one process, so there it goes to the one that was active last. Finished subagents disappear.

## Where the state comes from

- Claude Code: busy, waiting for you and idle, from `~/.claude/sessions/*.json`.
- Codex: turn starts and ends and the weekly limit, from session files. Its index of sessions tells which older ones were resumed. They do not record approval prompts, so a waiting turn still shows as running.
- Antigravity: last activity and whether something still runs, from its conversation index, and the status of the last steps, from the conversation's own database. A conversation that ended without a complete reply, for example because it was cancelled or failed, shows as stopped.
- Grok: the open sessions, from `~/.grok/active_sessions.json`. Grok 1 writes each turn, approval and question to the session's `events.jsonl`. For Grok 2, turns come from `~/.grok/logs/unified.jsonl`, and approvals and questions from the log of its background service; writing a file for over three seconds counts as waiting for approval. An MCP tool that waits for approval there still shows as running. Runs with `-p` are left out.

How full the context is comes from the same files:

| | Used | Compacted at |
|---|---|---|
| Claude Code | the last answer in the transcript | by [the rules in its documentation](https://code.claude.com/docs/en/model-config#set-the-auto-compact-window): 367,000 for current models unless you change it. Only your own `settings.json` and environment are looked at, not those of a project or the command line. |
| Codex | the session file | 90% of the window, or `model_auto_compact_token_limit` in `config.toml` |
| Antigravity | the conversation's own database | the limit written there |
| Grok | `signals.json` of the session, for Grok 2 the log of its background service | 85% of the window, or what `models_cache.json` says (Grok 1) |

Agents may also compact earlier, for example a conversation that was left alone for long.

None of these formats is documented, so an update to a tool may break them. `unreadable` then names the tools whose `state` files have looked unfamiliar for a minute, or whose last `quota` answer could not be understood (for two weeks at most: the account may have changed to one without a weekly limit). A value that keeps its form but changes its meaning goes unnoticed. The `at` of a quota is when it was read.

## Report your own runs

A script that starts agents or other long jobs can show up too. It writes one small file per run, `runs/<id>.json`, in the folder named under [Privacy](#privacy), and rewrites it when the run is over:

```json
{"title": "Review the inbox change", "by": "Review · GPT", "pid": 4711, "started": 1800000000,
 "session": "01a29c48-…", "ended": 1800000300, "ok": false}
```

`title`, `pid` and `started` (Unix time) are enough to begin with. `ended` and `ok` close the run. A failed one shows as `failed`, a successful one disappears. If the process is gone and there is no `ended`, the run shows as `lost`. `session` names the Codex or Antigravity session that does the work, so that it is not listed a second time. `model` names the model from the start, as an id such as `gpt-6.3-astra` or as a name; without it, the run shows the model of its `session` once that is known. The script removes its old files itself.

## Quotas

The island shows weekly limits. Grok gives it out since version 2. Antigravity has two pools: `antigravity` for Gemini models and `antigravity_claude` for the Claude and GPT models it offers.

Where a pool also has a 5-hour limit and says when it ends, as Claude, Antigravity and some Codex plans do, it is in `short`, with the same `left` and `resets`. The island only shows it while it is used up.

Codex is asked through `codex app-server`, Antigravity through `agy usage --json`, Grok through `grok usage --json` and Claude through `claude -p "/usage"`, which calls no model. These tools handle their own sign-in and may contact their providers. Each is asked at most once every five minutes, failed attempts included. A failed attempt keeps the last value.

**Before enabling Claude quota**, check how Claude Code will connect. A proxy set only in a terminal or in Windows system settings usually won't apply. Proxy variables in the `env` section of `~/.claude/settings.json` may take effect too late during startup. The confirmation shows what Bobu inherited. Bobu can't verify your actual exit IP. Restart Bobu after changing Windows environment variables.

To use a different binary or wrapper, put an optional `config.json` in the [state folder](#privacy). `bobu feed`, `bobu refresh-quota`, `bobu claude-check` and `bobu doctor` accept `--config <path>` to require a specific file instead.

```json
{"commands": {"claude": ["/absolute/path/to/wrapper", "--flag"], "codex": null}}
```

Start each command with an absolute path to an executable. On Windows, use an executable directly because batch files can change quoted arguments. Bobu appends the usual quota arguments. Use `null` to disable refreshes for a provider, or omit it to keep the usual lookup. An invalid or unreadable file, or a missing required file, blocks all quota commands.

`{"commands":{"claude":null}}` keeps Claude quota off even from the tray and hides the panel hint. Antigravity's separate Claude pool is unaffected.

**Optional prompt for Codex, Antigravity or Grok** (use a different agent from Claude)

> Help me draft a Bobu `config.json` entry for a Windows wrapper that sets the proxy for Claude Code alone and forwards Bobu's arguments. Advice and a draft only. Don't edit files, run `claude` to test, or change system proxy or firewall rules. Never ask me to paste proxy passwords or include them in the draft.

## Privacy

Bobu never reads login credentials and sends nothing anywhere itself. It reads the files above, conversations included, and takes from them only titles (the name of the folder where there is none), what subagents were started for, models, times, states, quotas and the size of the context. To find out who started a command, it looks at the names, start times and parents of running processes. A title can reveal what a task is about; the island can [hide them](desktop/README.md#settings). An agent that is switched off there is not read at all. The `settings.json` of Claude Code and the `config.toml` of Codex may hold keys: Bobu opens them, but keeps only the few values that tell when a conversation is compacted.

Its folder holds the last quotas and when they were asked for, the optional `config.json` and the run files that other programs put there. It is `%LOCALAPPDATA%\bobu` on Windows, `~/Library/Application Support/bobu` on macOS and `~/.local/state/bobu` (or in `XDG_STATE_HOME`) on Linux. Set `BOBU_HOME` to move this.

## Development

Run `python -m pytest`, and `cargo test` in `desktop`. Tests use a separate home directory and simulated provider replies.

`python installer/build.py` builds the installer with [Rust](https://rustup.rs) and [Inno Setup 6](https://jrsoftware.org/isdl.php). It bundles the Python that runs the script. A tag such as `v0.2.0` makes GitHub build one and prepare a release. `python docs/record.py` draws the pictures above again.

Released under the [MIT License](LICENSE). Bobu is not affiliated with Anthropic, OpenAI, Google or xAI. Their names and logos only show which product is meant.
