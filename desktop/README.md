# Bobu desktop island

A small liquid-glass island on the desktop. It shows which agent waits for you, what just
finished, what is running and how much of each weekly quota is left. Windows only for now.

It runs `bobu feed`, which changes no agent configuration. The [installer](../README.md#install-on-windows) brings
that along. Without it, if `bobu` is not on `PATH`, name the command in `%APPDATA%\dev.bobu.desktop\config.json`:

```json
{"feed": ["C:/path/to/python.exe", "-m", "bobu", "feed"]}
```

Quotas are refreshed through the official command-line tools when the island starts or opens and
every half hour, and only if they are more than ten minutes old.

On each quota bar, the tick shows how much of the week is left and white is the quota left for it.
Green beyond the tick is spare. Orange before the tick was used up faster than the week passes: at this
pace the quota runs out before it resets. The indented Claude row is Antigravity's separate pool for Claude and GPT models.

A row turns grey and says how old it is when its quota was not refreshed for an hour. A yellow line tells when
an agent's state or quota can no longer be read, usually because an update changed the format.

- Rest the cursor on the pill, or press `Ctrl+Alt+G`, to open it. Move away to close it.
- Right-click the open panel or the tray icon for the [settings](#settings).
- Drag the open panel anywhere. Let go near an edge and it attaches there; let go in the open and it floats.
  It stays where you put it, except that the shortcut brings an attached one to the screen with the cursor. The place is remembered
  (`%APPDATA%\dev.bobu.desktop\place.json`); the tray menu moves it back to the top.
- Closed, it is a small pill with one logo each for Claude, Codex, Antigravity and Grok, stacked on the left and right edges. Clicks go through it.
  Work of others, such as MiniMax, has a dot instead of a logo.
  - A light circles the logo while that agent works, with a number when several of its conversations do.
    Otherwise the logo is grey.
  - Small logos with a number next to an agent are the subagents it is running, by who does the work.
  - The ring is the weekly quota left, clockwise from the top. Green and orange mean the same as on the bars.
    Without a weekly quota, as with an API key or Grok before version 2, there is no ring and no bar.
  - A dot shows that it waits for you (orange), or for ten minutes that it finished (green), that a
    [reported run](../README.md#report-your-own-runs) failed or was cut off (red), or that it stopped
    without a complete reply (yellow, Antigravity and Grok only: failed, for example).
  - A reported run is shown next to the agent that started it. If that is unknown, it counts for the agent that its `by` names,
    such as `Review · GPT`; without one it appears only in the open panel.
- The open panel names the model of each task, and of its subagents while there is a free line. Otherwise it only counts them.
  It leaves out what the logo says already: `6.3 Astra`, `Neon`.
- It hides from full-screen windows and does not open while a mouse button is held.
- An agent that was never used on this computer is left out.

## Settings

They are all in the menu, take effect at once and are kept in `%APPDATA%\dev.bobu.desktop\settings.json`.

- **Size**: small, normal or large. It gets smaller by itself where the panel would not fit on the screen.
- **Agents**: one that is switched off is not shown, and its quota is not asked for.
- **Show**: always, or only while something runs, waits for you or has just finished. In between, the shortcut
  or starting Bobu again opens it.
- **Shortcut**: `Ctrl+Alt+G`, `Ctrl+Alt+B`, `Ctrl+Shift+Alt+B` or none. A yellow line in the panel tells when another
  program has it. VS Code uses `Ctrl+Alt+B` for its secondary side bar.
- Start with Windows, and English or Chinese. At first it is Chinese if the display language or the region of Windows is.

## How it draws

The glass bends and blurs the pixels behind the window. They are read from the screen only while
the island is visible, used by the shader and dropped; nothing is stored or sent. To avoid
filming itself, the island is excluded from capture, so it does not appear in screenshots or recordings.

The logos belong to Anthropic, OpenAI and Google and only name their products. The files come from
[lobehub/lobe-icons](https://github.com/lobehub/lobe-icons) (MIT).

```
cargo build --release
target/release/bobu-desktop.exe
```
