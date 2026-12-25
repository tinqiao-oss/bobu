"""Draw the pictures of the README again: python docs/record.py

Shows the real page of the island with invented tasks in Microsoft Edge, on a clock of its own, so that every
frame comes out the same. Needs ffmpeg, and the Python packages Pillow and websockets.
"""

import asyncio
import base64
import functools
import http.server
import io
import json
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import websockets
from PIL import Image

DOCS = Path(__file__).resolve().parent
UI = DOCS.parent / "desktop/ui"
EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
DAY, NIGHT = (127, 166, 201), (32, 48, 74)
FRAME = 40
TITLES = {"en": ("New sign-in page", "Fix a flaky test", "Write API docs"),
          "zh": ("登录页改版", "修复支付测试", "整理接口文档")}
# In place of Tauri. Time only moves when it is told to, also for what the style sheet animates.
PAGE = """(() => {
  let clock = 0, scene, send, pill = [200, 44], frames = [];
  const start = 1800000000, born = new WeakMap(), day = 86400;
  performance.now = () => clock;
  Date.now = () => start * 1000;
  window.requestAnimationFrame = (f) => frames.push(f);
  window.setInterval = () => 0;
  const hold = () => { for (const a of document.getAnimations()) {
    if (!born.has(a)) born.set(a, clock);
    a.pause();
    a.currentTime = clock - born.get(a);
  } };
  const quota = (left, days) => ({ left, resets: start + days * day, at: start });
  const state = () => ({ dragging: false, bounds: null, hidden: [], taken: null, pill, panel: [0, 0], ...scene, data: {
    agents: ['claude', 'codex', 'antigravity', 'grok'], unreadable: { state: [], quota: [] },
    rows: scene.rows.map((r) => ({ ...r, since: start - r.minutes * 60 })),
    quota: { claude: quota(74, 3.6), codex: quota(38, 4.2), antigravity: quota(66, 3.9), antigravity_claude: quota(82, 3.1), grok: quota(91, 5.1) } } });
  window.stage = async (next) => {
    scene = next;
    while (!send) await new Promise((r) => setTimeout(r, 20));
    document.getElementById('island').style.top = `${scene.middle}px`;
    send({ payload: state() });
    await new Promise((r) => setTimeout(r, 20));
    await Promise.all([...document.images].map((i) => i.decode()));
    hold();
  };
  window.pass = (ms) => {
    clock += ms;
    const due = frames;
    frames = [];
    for (const f of due) f(clock);
    hold();
  };
  window.__TAURI__ = {
    core: { invoke: async (name, a) => {
      if (name === 'fit') { pill = [a.length, a.thick]; setTimeout(() => send({ payload: state() })); }
      return null;
    } },
    event: { listen: async (_, f) => { send = f; } },
  };
})()"""


def rows(lang, *names):
    waiting, running, other = TITLES[lang]
    haiku = {"source": "claude", "model": "Haiku 5.5"}
    every = {
        "waiting": {"source": "antigravity", "title": waiting, "state": "waiting", "minutes": 2, "model": "Gemini 4 Neon",
                    "context": {"used": 298000, "line": 512000}},
        "claude": {"source": "claude", "title": running, "state": "running", "minutes": 21, "model": "Opus 5.6",
                   "context": {"used": 216000, "line": 367000}, "subs": [haiku, haiku, {"source": "codex", "model": "GPT 6.3 Astra"}]},
        "codex": {"source": "codex", "title": other, "state": "running", "minutes": 4, "model": "GPT 6.3 Astra",
                  "context": {"used": 121000, "line": 450000}}}
    return [{"id": name, **every[name]} for name in names]


class Browser:
    def __init__(self, socket, url):
        self.socket, self.url, self.sent = socket, url, 0

    async def call(self, method, **params):
        self.sent += 1
        await self.socket.send(json.dumps({"id": self.sent, "method": method, "params": params}))
        while True:
            answer = json.loads(await self.socket.recv())
            if answer.get("id") == self.sent:
                if "error" in answer or "exceptionDetails" in answer["result"]:
                    raise RuntimeError(answer)
                return answer["result"]

    async def run(self, code):
        return (await self.call("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True))["result"].get("value")

    async def open(self, width, height, ground, still):
        await self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2, mobile=False)
        await self.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce" if still else "no-preference"}])
        await self.call("Emulation.setDefaultBackgroundColorOverride", color=dict(zip("rgba", ground)))
        await self.call("Page.navigate", url="about:blank")
        await self.call("Page.navigate", url=self.url)
        while not await self.run("document.readyState === 'complete' && !!window.stage"):
            await asyncio.sleep(0.05)

    async def stage(self, **scene):
        await self.run(f"stage({json.dumps(scene)})")

    async def settle(self):
        await self.run("for (let i = 0; i < 100; i++) pass(40)")
        cut = await self.run("[...document.querySelectorAll('#panel .name, #title, #label')].filter((e) => e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 4).map((e) => e.textContent)")
        if cut:
            raise RuntimeError(f"Does not fit: {cut}")

    async def shot(self):
        return base64.b64decode((await self.call("Page.captureScreenshot", format="png"))["data"])


async def film(browser, lang, folder):
    """Claude begins, Antigravity needs an answer, and the panel opens."""
    look = {"lang": lang, "look": "plain", "theme": "dark", "edge": "top", "middle": 36, "panel": [0, 76]}
    scenes = {0: ("pill", "codex"), 920: ("pill", "claude", "codex"), 2320: ("pill", "waiting", "claude", "codex"),
              3320: ("open", "waiting", "claude", "codex")}
    await browser.open(880, 262, (*DAY, 1), still=False)
    for i, at in enumerate(range(0, 8600, FRAME)):
        if at in scenes:
            view, *names = scenes[at]
            await browser.stage(view=view, rows=rows(lang, *names), **look)
            if not at:
                await browser.settle()
        (folder / f"{i:04}.png").write_bytes(await browser.shot())
        await browser.run(f"pass({FRAME})")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(1000 // FRAME), "-i", folder / "%04d.png", "-lavfi",
                    "split[a][b];[a]palettegen[p];[b][p]paletteuse=dither=none:diff_mode=rectangle", "-loop", "0", DOCS / f"bobu.{lang}.gif"], check=True)


async def styles(browser, lang):
    """The four styles, each closed and open."""
    sheet = Image.new("RGB", (2960, 1280))
    for i, (look, theme, ground) in enumerate((("plain", "light", DAY), ("dial", "dark", NIGHT), ("notch", "dark", NIGHT), ("discs", "light", DAY))):
        part = Image.new("RGBA", (1480, 640), (*ground, 255))
        for view, edge, top in ("pill", "top", 0 if look == "notch" else 16), ("open", "free", 100):
            await browser.open(740, 320, (0, 0, 0, 0), still=True)
            await browser.stage(view=view, edge=edge, middle=top + (98 if view == "open" else 18 if look == "notch" else 22), look=look, theme=theme, lang=lang, rows=rows(lang, "waiting", "claude", "codex"))
            await browser.settle()
            part.alpha_composite(Image.open(io.BytesIO(await browser.shot())).convert("RGBA"))
        sheet.paste(part.convert("RGB"), (i % 2 * 1480, i // 2 * 640))
    sheet.save(DOCS / f"styles.{lang}.png", optimize=True)


async def main():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(UI)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    folder = Path(tempfile.mkdtemp(prefix="bobu-docs-"))
    edge = subprocess.Popen([EDGE, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={folder / 'profile'}", "--no-first-run",
                             "--hide-scrollbars", "about:blank"], stderr=subprocess.DEVNULL)
    try:
        port = folder / "profile/DevToolsActivePort"
        while not port.is_file() or not port.read_text():
            time.sleep(0.1)
        with urllib.request.urlopen(f"http://127.0.0.1:{port.read_text().split()[0]}/json") as answer:
            tab = next(t for t in json.load(answer) if t["type"] == "page")
        async with websockets.connect(tab["webSocketDebuggerUrl"], max_size=None) as socket:
            browser = Browser(socket, f"http://127.0.0.1:{server.server_port}/index.html")
            await browser.call("Page.enable")
            await browser.call("Page.addScriptToEvaluateOnNewDocument", source=PAGE)
            for lang in TITLES:
                await styles(browser, lang)
                (folder / lang).mkdir()
                await film(browser, lang, folder / lang)
            await browser.call("Browser.close")
    finally:
        try:
            edge.wait(10)
        except subprocess.TimeoutExpired:
            edge.kill()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
