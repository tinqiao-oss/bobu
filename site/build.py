"""Put bobu.tools together: python site/build.py Bobu-0.1.34-setup.exe [--font ResourceHanRoundedCN-Heavy.ttf] [--serve]

Writes build/site, ready to be uploaded. The island on the page is the one of the program, and the version is that
of the installer. --font cuts the font of the titles down to the characters of the page: needed when a title gets
new ones, and needs fonttools. --serve shows the page on this computer.
"""

import argparse
import functools
import hashlib
import http.server
import re
import shutil
from pathlib import Path

SITE = Path(__file__).resolve().parent
REPO = SITE.parent
OUT = REPO / "build/site"


def cut(font):
    from fontTools import subset
    text = "".join(sorted(set((SITE / "index.html").read_text("utf-8")) | {chr(c) for c in range(32, 127)}))
    subset.main([str(font), f"--text={text}", "--flavor=woff", "--layout-features=*", f"--output-file={SITE / 'title.woff'}"])


def main():
    parser = argparse.ArgumentParser(description="Build bobu.tools")
    parser.add_argument("setup", type=Path)
    parser.add_argument("--font", type=Path)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    version = re.fullmatch(r"Bobu-(\d+\.\d+\.\d+)-setup\.exe", args.setup.name)[1]
    if args.font:
        cut(args.font)
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(REPO / "desktop/ui", OUT / "island")
    page = OUT / "island/index.html"
    html = page.read_text("utf-8")
    assert '<script type="module"' in html
    page.write_text(html.replace('<script type="module"', '<script src="../host.js"></script>\n<script type="module"'), "utf-8")
    for name in ("host.js", "title.woff", "title-LICENSE.txt", "wallpaper.svg"):
        shutil.copy2(SITE / name, OUT)
    for name in ("black.svg", "white.svg"):
        shutil.copy2(REPO / "icon" / name, OUT)
    (OUT / "download").mkdir()
    shutil.copy2(args.setup, OUT / "download")
    data = args.setup.read_bytes()
    text = (SITE / "index.html").read_text("utf-8")
    for key, value in {"version": version, "size": f"{len(data) / 1e6:.1f}", "sha256": hashlib.sha256(data).hexdigest()}.items():
        text = text.replace("{{" + key + "}}", value)
    assert "{{" not in text
    (OUT / "index.html").write_text(text, "utf-8")
    print(OUT)
    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(OUT))
        print("http://127.0.0.1:8321", flush=True)
        http.server.ThreadingHTTPServer(("127.0.0.1", 8321), handler).serve_forever()


if __name__ == "__main__":
    main()
