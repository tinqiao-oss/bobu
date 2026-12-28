"""Put bobu.tools together: python site/build.py Bobu-0.1.34-setup.exe [--font NotoSansSC-VF.woff2] [--serve]

Writes build/site, ready to be uploaded. The island on the page is the one of the program, and the version is that
of the installer. --font cuts the font of the titles down to the characters of the page: needed when a title gets
new ones, and needs fonttools and brotli. --serve shows the page on this computer.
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
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    titles = [m[0] for m in re.finditer(r"<(h1|h2|fieldset|div class=\"scale\")[ >].*?</(?:\1|div)>", (SITE / "index.html").read_text("utf-8"), re.S)]
    options = subset.Options(flavor="woff2", layout_features=["kern", "liga", "palt", "halt"])
    cutter = subset.Subsetter(options)
    cutter.populate(text="".join(titles) + "".join(map(chr, range(32, 127))))
    small = instancer.instantiateVariableFont(TTFont(font), {"wght": 560})
    cutter.subset(small)
    subset.save_font(small, SITE / "title.woff2", options)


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
    shutil.copytree(REPO / "desktop/ui", OUT / "island", ignore=shutil.ignore_patterns("logos", "index.html"))
    shutil.copytree(REPO / "desktop/ui/logos", OUT / "logos")
    for name in ("host.js", "title.woff2", "title-LICENSE.txt"):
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
