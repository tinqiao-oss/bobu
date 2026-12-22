# Glancery desktop island

A small liquid-glass island on the desktop. It shows which agent waits for you, what just
finished, what is running and how much of each weekly quota is left. Windows only for now.

It runs `glancery feed`, which changes no agent configuration. If `glancery`
is not on `PATH`, name the command in `%APPDATA%\dev.glancery.desktop\config.json`:

```json
{"feed": ["C:/path/to/python.exe", "-m", "glancery", "feed"]}
```

Quotas are refreshed through the official command-line tools when the island starts or opens,
and only if they are more than ten minutes old.

On each quota bar, the tick shows how much of the week is left and white is the quota left for it.
Green beyond the tick is spare. Orange before the tick was used up faster than the week passes: at this
pace the quota runs out before it resets. The indented Claude row is Antigravity's separate pool for Claude and GPT models.

- Push the cursor against the top centre of any screen, or press `Ctrl+Alt+G`, to open it. Move away to close it.
- Drag the open panel anywhere. Let go near an edge and it attaches there, and opens from that edge from then on.
  Let go in the open and it floats as a pill; rest the cursor on it to open it. The place is remembered
  (`%APPDATA%\dev.glancery.desktop\place.json`); the tray menu moves it back to the top.
- A small pill stays visible while an agent waits for you (orange), or in the ten minutes after one finished (green) or a
  [reported run](../README.md#report-your-own-runs) failed or was cut off (red), or one went
  quiet (yellow, Antigravity only: it may be done or may need you). Clicks go through it. Otherwise the island is hidden.
- It stays out of the way of full-screen windows and while a mouse button is held.
- Quit from the tray icon.

The glass bends and blurs the pixels behind the window. They are read from the screen only while
the island is visible, used by the shader and dropped; nothing is stored or sent. To avoid
filming itself, the island is excluded from capture, so it does not appear in screenshots or recordings.

```
cargo build --release
target/release/glancery-desktop.exe
```
