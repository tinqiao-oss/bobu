# Bobu desktop island

English · [中文](README.zh-CN.md)

A small island on the desktop. It shows which agent waits for you, what just
finished, what is running and how much of each weekly quota is left. Windows only for now.

It runs `bobu feed`, which changes no agent configuration. The [installer](../README.md#install) brings
that along. Without it, if `bobu` is not on `PATH`, name the command in `%APPDATA%\tools.bobu.desktop\config.json`:

```json
{"feed": ["C:/path/to/python.exe", "-m", "bobu", "feed"]}
```

**Claude quota checks are off by default.** Tasks and context appear right away from local files.
Right-click the tray icon, choose **Claude quota** and confirm to let Bobu run Claude Code in the
background. It may contact Anthropic. To keep checks off and hide the hint, put
`{"commands":{"claude":null}}` in the [quota `config.json`](../README.md#quotas) in Bobu's state folder.
The `feed` file above is separate.

A proxy set only in a terminal or in Windows system settings usually won't apply. The proxy in
`~/.claude/settings.json` under `env` may take effect too late during startup. Bobu can show the type
of proxy it detects in its environment but can't verify your actual exit IP. Restart Bobu after changing Windows environment variables.

Enabled quotas are refreshed through the official command-line tools when the island starts or opens and
every half hour, and only if they are more than ten minutes old.

Every quota is drawn the same way, as a bar or as a ring. The tick shows how much of the week is left. White (black on a
light ground) is the quota left for it, green beyond the tick is spare, and a thin yellow line before the tick is what is
already gone, used up faster than the week passes: at this pace the quota runs out before it resets. The Claude quota that hangs on Antigravity is its
separate pool for Claude and GPT models.

When the 5-hour limit of a quota is used up, the open panel draws what is left of the week broken and grey, since it
cannot be had for now, and tells when it comes back, such as `5h 1:20` in red. The pill does not change.

A quota that was not refreshed for an hour turns grey, on the pill as well, and the open panel says how old it is. A yellow line tells when
an agent's state or quota can no longer be read, usually because an update changed the format.

"Quota needs the agy command-line tool" next to Antigravity means that only its desktop app is there. [Install `agy`](../README.md#install)
and the quota appears. If you would rather not, set `antigravity` to `null` in the [`config.json`](../README.md#quotas) and the line is gone.

- Rest the cursor on the pill, or press `Ctrl+Alt+G`, to open it. Move away to close it.
- Right-click the island or the tray icon for the [settings](#settings).
- Drag it anywhere, corners included. You can take the pill at once, before it opens; the open panel turns into the pill as soon as you drag it.
  Let go near an edge and it attaches there; let go in the open and it floats. It then stays small until the cursor has left it.
  It stays where you put it, except that the shortcut brings an attached one to the screen with the cursor. The place is remembered
  (`%APPDATA%\tools.bobu.desktop\place.json`); the tray menu moves it back to the top.
- Closed, it is a small pill with one logo each for Claude, Codex, Antigravity and Grok, stacked on the left and right edges.
  Work of others, such as MiniMax, has a dot instead of a logo.
  - The logo is bright while that agent works, with a number when several of its conversations do. Otherwise it is grey.
    It springs up once when the agent begins.
  - Small logos with a number next to an agent are the subagents it is running, by who does the work.
  - The ring or bar is the weekly quota left. Without one, as with an API key, models of others or Grok before version 2, there is none.
  - A dot shows that it waits for you (orange), or for ten minutes that it finished (green), that a
    [reported run](../README.md#report-your-own-runs) failed or was cut off (red), or that it stopped
    without a complete reply (yellow, Antigravity and Grok only: failed, for example).
    Codex does not record that it waits for approval, so it still looks as if it were running then.
  - A reported run is shown next to the agent that started it. If that is unknown, it counts for the agent that its `by` names,
    such as `Review · GPT`; without one it appears only in the open panel.
- In the open panel, the logos of running tasks move. It names the model of each task, and of its subagents while there is a free line. Otherwise it only counts them.
  It leaves out what the logo says already: `6.3 Astra`, `Neon`.
- The ring and number next to a task (`216k`) are the tokens its conversation holds. When the ring is full, the agent compacts the conversation; from 85% on it is yellow.
  For the task that finished or waits for you, a bar also names that limit: `341k ▬ 367k`. Without a ring the limit is not known, as with models of others in Claude Code.
- It hides from full-screen windows and does not open while a mouse button is held.
- An agent that was never used on this computer is left out, unless none was.

## Settings

They are all in the menu, take effect at once and are kept in `%APPDATA%\tools.bobu.desktop\settings.json`.

- **Appearance**: plain, dial (figures like on an instrument), notch (black, grown out of the edge of the screen) or discs
  (each agent on its own). As Windows is set, dark or light; the notch is always black.
  Small, normal or large; it gets smaller by itself where the panel would not fit on the screen.
- **Show**: what has a tick is shown.
  - The agents: one without a tick is not shown, its files are not read and its quota is not asked for.
  - **Task titles**: without, for example while you record the screen, tasks only carry the name of the agent.
  - **Also when idle**: without, the island is only there while something runs, waits for you or has just finished. In between, the shortcut
    or starting Bobu again opens it.
- **Claude quota**: off by default; asks for confirmation before running Claude Code in the background, and hides cached Claude quota when switched off.
- **Sounds**: off at first. One is for when you are needed: an agent waits for you, or a reported run has failed or was
  cut off. A softer one, if you want it too, is for a finished task that took a minute or more. Nothing sounds when work begins, for a
  subagent, or while a full-screen window is in front, and what happens within a few seconds makes one sound. Bobu has its own
  slider in the volume mixer of Windows, but does not know about "do not disturb". Codex does not record that it waits for
  approval, so there is no sound for that.
- **Shortcut**: `Ctrl+Alt+G`, `Ctrl+Alt+B`, `Ctrl+Shift+Alt+B` or none. A yellow line in the panel tells when another
  program has it. VS Code uses `Ctrl+Alt+B` for its secondary side bar.
- **More**: start with Windows, move back to the top of the screen, and English or Chinese. At first it is Chinese if the display language or
  the region of Windows is.
  - **Check for updates** opens [bobu.tools](https://bobu.tools) in the browser, which tells whether there is a newer version. Bobu itself never
    asks for one, and your version is only compared in the browser, not sent.
  - **Report a problem** writes `report.txt` next to the settings and opens it: versions, settings, the state of each agent without
    titles, and the last errors, which are kept in `errors.txt`.

Apart from a logo that springs up, nothing moves while it is closed. It then takes about 1% of one processor core, and at any time 90 to 130 MB of memory, most of it for the web view that draws it. Nothing is read from the screen.

The logos belong to Anthropic, OpenAI, Google and xAI and only name their products. The files come from
[lobehub/lobe-icons](https://github.com/lobehub/lobe-icons) (MIT). The sounds are `notification-success-warm` and
`notification-alert-clear` from [SFX Kit by Wyzowl](https://github.com/wyzowl/sfx-kit) (CC0), at another volume.

```
cargo build --release
target/release/bobu-desktop.exe
```
