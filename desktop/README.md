# Glancery desktop island (prototype)

A small liquid-glass island at the top of the screen. Windows only for now, and it
shows **demo data**: it is not connected to the board yet.

- Push the cursor against the top centre of any screen, or press `Ctrl+Alt+G`, to open it. Move away to close it.
- Drag the open panel anywhere. Let go near an edge and it attaches there, and opens from that edge from then on.
  Let go in the open and it floats as a pill; rest the cursor on it to open it. The place is remembered
  (`%APPDATA%\dev.glancery.desktop\place.json`); the tray menu moves it back to the top.
- While something waits for approval, a small pill stays visible. Clicks go through it. With nothing waiting, the island is hidden.
- It stays out of the way of full-screen windows and while a mouse button is held.
- Quit from the tray icon.

The glass bends and blurs the pixels behind the window. They are read from the screen only while
the island is visible, used by the shader and dropped; nothing is stored or sent. To avoid
filming itself, the island is excluded from capture, so it does not appear in screenshots or recordings.

```
cargo build --release
target/release/glancery-desktop.exe          # add --calm to start with nothing waiting
```
