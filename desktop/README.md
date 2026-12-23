# Glancery desktop island

A small liquid-glass island on the desktop. It shows which agent waits for you, what just
finished, what is running and how much of each weekly quota is left. Windows only for now.

It runs `glancery feed`, which changes no agent configuration. The [installer](../README.md#install-on-windows) brings
that along. Without it, if `glancery` is not on `PATH`, name the command in `%APPDATA%\dev.glancery.desktop\config.json`:

```json
{"feed": ["C:/path/to/python.exe", "-m", "glancery", "feed"]}
```

Quotas are refreshed through the official command-line tools when the island starts or opens and
every half hour, and only if they are more than ten minutes old.

On each quota bar, the tick shows how much of the week is left and white is the quota left for it.
Green beyond the tick is spare. Orange before the tick was used up faster than the week passes: at this
pace the quota runs out before it resets. The indented Claude row is Antigravity's separate pool for Claude and GPT models.

A row turns grey and says how old it is when its quota was not refreshed for an hour. A yellow line tells when
an agent's state or quota can no longer be read, usually because an update changed the format.

- Push the cursor against the top centre of any screen, or press `Ctrl+Alt+G`, to open it. Move away to close it.
- Drag the open panel anywhere. Let go near an edge and it attaches there, and opens from that edge from then on.
  Let go in the open and it floats as a pill; rest the cursor on it to open it. The place is remembered
  (`%APPDATA%\dev.glancery.desktop\place.json`); the tray menu moves it back to the top.
- Closed, it is a small pill with one logo each for Claude, Codex, Antigravity and Grok, stacked on the left and right edges. Clicks go through it.
  Work of others, such as MiniMax, has a dot instead of a logo.
  - A light circles the logo while that agent works, with a number when several of its conversations do.
    Otherwise the logo is grey.
  - Small logos with a number next to an agent are the subagents it is running, by who does the work.
  - The ring is the weekly quota left, clockwise from the top. Green and orange mean the same as on the bars.
    Grok's ring stays empty before version 2, which does not tell its quota.
  - A dot shows that it waits for you (orange), or for ten minutes that it finished (green), that a
    [reported run](../README.md#report-your-own-runs) failed or was cut off (red), or that it stopped
    without a complete reply (yellow, Antigravity and Grok only: failed, for example).
  - A reported run is shown next to the agent that started it. If that is unknown, it counts for the agent that its `by` names,
    such as `Review · GPT`; without one it appears only in the open panel.
- The open panel names the model of each task, and of its subagents while there is a free line. Otherwise it only counts them.
  It leaves out what the logo says already: `6.3 Astra`, `Neon`.
- It hides from full-screen windows and does not open while a mouse button is held.
- An agent that was never used on this computer is left out.
- The tray menu starts it with Windows, switches between English and Chinese, moves it back to the top and quits.
  At first it is Chinese if the display language or the region of Windows is.

The glass bends and blurs the pixels behind the window. They are read from the screen only while
the island is visible, used by the shader and dropped; nothing is stored or sent. To avoid
filming itself, the island is excluded from capture, so it does not appear in screenshots or recordings.

The logos belong to Anthropic, OpenAI and Google and only name their products. The files come from
[lobehub/lobe-icons](https://github.com/lobehub/lobe-icons) (MIT).

```
cargo build --release
target/release/glancery-desktop.exe
```
