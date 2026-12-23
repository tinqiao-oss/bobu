"""Collect the licences of everything that goes into the installer besides Rust and Python, which bring their own."""

import json
import subprocess
import sys
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
TARGET = "x86_64-pc-windows-msvc"
# These crates name nobody. It is in the LICENSE of github.com/wravery/webview2-rs.
UNNAMED = dict.fromkeys(("webview2-com", "webview2-com-macros", "webview2-com-sys"), "Copyright (c) 2021 Bill Avery")
# Linked into the island by webview2-com-sys, which only carries its own licence.
WEBVIEW2 = """Copyright (C) Microsoft Corporation. All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

   * Redistributions of source code must retain the above copyright
notice, this list of conditions and the following disclaimer.
   * Redistributions in binary form must reproduce the above
copyright notice, this list of conditions and the following disclaimer
in the documentation and/or other materials provided with the
distribution.
   * The name of Microsoft Corporation, or the names of its contributors
may not be used to endorse or promote products derived from this
software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE."""


def crates():
    """Every crate that is compiled in, those that only help to build it included."""
    data = json.loads(subprocess.run(["cargo", "metadata", "--format-version", "1", "--locked", "--filter-platform", TARGET],
                                     cwd=DESKTOP, check=True, capture_output=True).stdout)
    nodes = {node["id"]: node for node in data["resolve"]["nodes"]}
    seen, todo = set(), [data["resolve"]["root"]]
    while todo:
        if (name := todo.pop()) not in seen:
            seen.add(name)
            todo += [d["pkg"] for d in nodes[name]["deps"] if any(kind["kind"] is None for kind in d["dep_kinds"])]
    seen.remove(data["resolve"]["root"])
    return sorted((p for p in data["packages"] if p["id"] in seen), key=lambda p: (p["name"], p["version"]))


def texts(package):
    folder = Path(package["manifest_path"]).parent
    files = [f for f in folder.rglob("*") if f.is_file() and f.suffix.lower() not in (".rs", ".toml", ".json", ".html", ".py", ".js")
             and f.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "UNLICENSE", "COPYRIGHT"))]
    return ["\n".join(line.rstrip() for line in f.read_text("utf-8", "replace").strip().splitlines()) for f in sorted(files)]


def collect():
    listed, found = [], {"\n".join(line.rstrip() for line in WEBVIEW2.splitlines()): ["Microsoft Edge WebView2 SDK"],
                         (DESKTOP / "ui/logos/LICENSE.txt").read_text("utf-8").strip(): ["the logo files, from lobehub/lobe-icons"]}
    for package in crates():
        name, own = f"{package['name']} {package['version']}", texts(package)
        by = "by " + ", ".join(package["authors"]) if package["authors"] else UNNAMED.get(package["name"])
        if not own and not by:
            sys.exit(f"{name} brings no licence text and names nobody. Look it up and add it to UNNAMED.")
        listed.append(f"{name}: {package['license']}{'' if own else ', ' + by}\n    https://crates.io/crates/{package['name']}/{package['version']}")
        for text in own:
            found.setdefault(text, []).append(name)
    parts = ["Bobu contains the following software. The source of each crate is at the address below it.\n"
             "Where authors are named, the crate brings no text; that of its licence is below, with another one.\n\n" + "\n".join(listed),
             "The sounds are from SFX Kit by Wyzowl, https://github.com/wyzowl/sfx-kit (CC0 1.0, no rights reserved)."]
    parts += [f"{', '.join(names)}\n\n{text}" for text, names in found.items()]
    return ("\n\n" + "=" * 100 + "\n\n").join(parts) + "\n"


if __name__ == "__main__":
    print(collect())
