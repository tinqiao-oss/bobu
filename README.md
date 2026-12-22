# Glancery

Glancery is a local task and quota board for Claude Code, OpenAI Codex, Google Antigravity and scripts. It uses Python 3.10+ and the standard library at runtime. No daemon, hosted service or frontend build is required.

## Quick start

From the project directory, install into a stable Python environment. The hook commands reference that environment by absolute path.

```sh
python -m pip install .
glancery install claude
glancery install codex
glancery install antigravity
glancery doctor
glancery serve
```

Install just the providers you use, or run `glancery install all`. **Run `/hooks` inside Codex to review and trust the hooks.** Start a new agent session after installation. Open [the local board](http://127.0.0.1:8765/) and stop the server with Ctrl+C. Use `glancery status` for passive JSON output without the server. Every command also works through `python -m glancery`.

The board polls only its local state every 2.5 seconds while visible. Expand a card for events, child runs and metadata. **Recent** groups inactive tasks. Approval prompts older than two minutes are marked unconfirmed. Cards use the session's own title and fall back to the folder name. Without verified process identity, an interactive turn becomes stale after ten minutes without activity and the timer freezes at the last observation. A disconnected worker stopped before reporting a finish, or its PID was reused.

## Live feed, without hooks

`glancery feed` needs no installed integration and changes no configuration. Once a second it reads the records that the three tools already keep on this machine, and writes one JSON line to standard output when something changed. The [desktop island](desktop/README.md) uses it. It ends when its standard input closes.

- Claude Code: busy, waiting for you and idle, from `~/.claude/sessions/*.json`.
- Codex: turn starts and ends and the weekly limit, from session files. They do not record approval prompts, so a waiting turn still shows as running.
- Antigravity: last activity, from its conversation index. After a quiet minute a conversation shows as stopped, which can mean finished or waiting for you.

None of these formats is documented, so an update to a tool may break them. The board and `glancery status` still use the hooks below.

## Data and coverage

| Integration | Configuration relative to home | Observations |
| --- | --- | --- |
| Claude Code | `.claude/settings.json` | Session and turn events, failures, permission prompts, background task counts and passive quota windows |
| Codex | `.codex/hooks.json` | Session and turn events, interruptions and manual quota reads |
| Antigravity | `.gemini/config/hooks.json` and `.gemini/antigravity-cli/settings.json` | IDE and CLI hooks cover session starts and stops. The CLI status line can additionally report activity, approval waits and quota. |

Glancery **never reads credentials** or calls provider APIs directly. There is no automatic provider polling. Hook records use selected identifiers, timestamps, project paths, model names, process identity and lifecycle metadata. Prompts, assistant replies, tool inputs, environment dumps and email addresses are excluded. Hooks do not report when an approval was answered, when Claude was interrupted or whether a long turn is still moving. For that the board reads the end of the Claude Code transcript and the Codex session title index, and takes only the session title, timestamps and whether the turn was interrupted. Nothing else from them is stored or shown. Agents generate titles from the conversation, so a title can reveal what a task is about. A pre-existing status line receives its original bytes and its output passes through unchanged. Its command is saved locally for restoration. Only configure trusted commands. Configuration backups contain the previous settings and should be kept private.

The server binds only to IPv4 loopback, checks the Host header, and requires the page token and matching origin for refreshes. Other local programs can read board state. Only use it on a trusted machine. Log paths can be copied, but Glancery never opens the logs. Avoid putting sensitive text in labels, paths or IDs.

## Quota

Missing windows show **Unknown**. The board displays remaining percentages, reset times and snapshot age. Claude also updates with each supported status line. **Refresh Quota** requests all three through the installed official CLIs. To request just one, run its command. Writing `refresh` to the standard input of `glancery feed` refreshes quotas older than ten minutes.

```sh
glancery refresh-quota claude
glancery refresh-quota codex
glancery refresh-quota antigravity
```

Codex uses `codex app-server` with `account/rateLimits/read`. Antigravity uses `agy usage --json`. Claude uses `claude -p "/usage"`, which calls no model. The CLIs handle their own authentication and may contact their providers. Requests time out after 15 seconds for Codex and 30 for the others. A failed attempt preserves the previous snapshot. Each provider has a persisted cooldown of at least 300 seconds, including failed attempts. Increase it with `--cooldown 600` on `serve` or `refresh-quota`.

An external script can pipe a normalized JSON object into `glancery emit --quota-codex`. The same format works in `snapshots/manual/codex.json` with a required capture time for direct file writes.

```json
{"captured_at":"2026-01-01T10:00:00Z","windows":[{"window":"3h","used_percent":24,"resets_at":"2026-01-01T13:00:00Z"}]}
```

## Report script runs

```sh
glancery emit --kind run_start --run-id build-1 --label "Build" --cwd . --auto-parent
glancery emit --kind run_update --run-id build-1 --role compiler
glancery emit --kind run_end --run-id build-1 --outcome error --exit-code 1
glancery emit --kind run_start --run-id build-2 --retry-of build-1 --label "Build again"
glancery emit --kind run_end --run-id build-2 --exit-code 0 --answer-present --outcome ok
```

Use unique run IDs. Supply `--pid` while the process is alive to check creation time and detect PID reuse. Use `--parent-run` or `--parent-session` with optional `--parent-source` for explicit nesting. Automatic attribution uses a single unambiguous provider family. A missing or ambiguous parent leaves a standalone card. Only `--retry-of` creates a retry link. Set `GLANCERY_WRAPPED_RUN_ID` for the wrapped agent process to suppress duplicate hook events. See `glancery emit --help` for all fields.

## Storage and removal

Set an absolute `GLANCERY_HOME` consistently for the installer, agent processes and board to override these defaults.

- Windows uses `%LOCALAPPDATA%\glancery`.
- macOS uses `~/Library/Application Support/glancery`.
- Linux uses `$XDG_STATE_HOME/glancery` or `~/.local/state/glancery`.

The state directory holds UTC event folders, snapshots, cooldowns and `install_state.json`. On startup, `serve` prunes event folders older than seven days. The board reads two UTC dates by default. Change these with `glancery serve --days 3 --retention-days 14 --port 8765`.

The installer backs up changed settings beside the originals as `*.glancery-*.bak`. Codex configuration and notification settings are left alone. Run `glancery uninstall all` before removing the package or state directory. This removes Glancery handlers and restores wrapped status lines, preserving later user replacements. Local history and backups remain. Use `python -m pip uninstall glancery` to remove the package.

## Development

Run `python -m unittest discover -s tests` after installation or `python -m pytest` from a checkout with pytest available. Tests isolate home directories and use simulated provider responses. The build backend is Hatchling. Released under the [MIT License](LICENSE).
