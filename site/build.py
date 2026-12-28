"""Put bobu.tools together: python site/build.py Bobu-0.1.35-setup.exe [--fonts FOLDER] [--serve]

Writes build/site, ready to be uploaded. The island on the page is the one of the program, and the version is that
of the installer. --fonts cuts InterVariable.ttf and NotoSansSC-VF.woff2 down to the characters of the page: needed
when it gets new ones, and needs fonttools and brotli. --serve shows the page on this computer.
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


def cut(fonts):
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    text = set((SITE / "index.html").read_text("utf-8") + (SITE / "host.js").read_text("utf-8")) | set(map(chr, range(32, 127)))
    for name, source in {"latin": "InterVariable.ttf", "han": "NotoSansSC-VF.woff2"}.items():
        options = subset.Options(flavor="woff2", layout_features=["kern", "liga", "calt", "tnum"])
        cutter = subset.Subsetter(options)
        cutter.populate(text="".join(c for c in text if (ord(c) < 0x2E80) == (name == "latin")))
        font = TTFont(fonts / source, recalcTimestamp=False)
        cutter.subset(font)
        font = instancer.instantiateVariableFont(font, {"wght": (400, 700)})
        font.flavor = "woff2"
        font.save(SITE / f"{name}.woff2")


def main():
    parser = argparse.ArgumentParser(description="Build bobu.tools")
    parser.add_argument("setup", type=Path)
    parser.add_argument("--fonts", type=Path)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    version = re.fullmatch(r"Bobu-(\d+\.\d+\.\d+)-setup\.exe", args.setup.name)[1]
    if args.fonts:
        cut(args.fonts)
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(REPO / "desktop/ui", OUT / "island", ignore=shutil.ignore_patterns("logos", "index.html"))
    shutil.copytree(REPO / "desktop/ui/logos", OUT / "logos")
    for name in ("host.js", "latin.woff2", "han.woff2", "fonts-LICENSE.txt"):
        shutil.copy2(SITE / name, OUT)
    shutil.copy2(REPO / "icon/black.svg", OUT)
    (OUT / "download").mkdir()
    shutil.copy2(args.setup, OUT / "download")
    data = args.setup.read_bytes()
    text = (SITE / "index.html").read_text("utf-8")
    # The page is its screen, so the island is part of the page.
    island = re.search(r"<main (id=\"island\".*)</main>", (REPO / "desktop/ui/index.html").read_text("utf-8"), re.S)[1]
    assert "<!-- island -->" in text
    text = text.replace("<!-- island -->", f"<div {island}</div>")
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
