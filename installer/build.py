"""Build the Windows installer: python installer/build.py

Needs Rust and Inno Setup 6. The Python that runs this script is the one that gets bundled, cut down
to what Glancery uses, so users need no Python of their own.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "build" / "installer"
VERSION = re.search(r'^__version__ = "(.+)"', (REPO / "src/glancery/__init__.py").read_text(encoding="utf-8"), re.M)[1]
SKIP = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "venv", "lib2to3", "pydoc_data", "site-packages", "__pycache__",
        "distutils", "msilib", "unittest", "curses", "dbm", "multiprocessing", "asyncio", "xmlrpc", "wsgiref"}
BINARIES = ("_ctypes.pyd", "_sqlite3.pyd", "sqlite3.dll", "select.pyd", "_socket.pyd")


def runtime(folder):
    base, digits = Path(sys.base_prefix), f"{sys.version_info[0]}{sys.version_info[1]}"
    folder.mkdir(parents=True)
    for name in ("python.exe", f"python{digits}.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(base / name, folder)
    for name in BINARIES:
        shutil.copy2(base / "DLLs" / name, folder)
    for ffi in (base / "DLLs").glob("libffi-*.dll"):
        shutil.copy2(ffi, folder)
    shutil.copy2(next(base.glob("LICENSE*")), folder / "PYTHON-LICENSE.txt")
    library = base / "Lib"
    with zipfile.ZipFile(folder / f"python{digits}.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(library.rglob("*.py")):
            part = path.relative_to(library)
            if not SKIP.intersection(part.parts):
                archive.write(path, part.as_posix())
    # With this file Python ignores its environment variables and every other installation.
    (folder / f"python{digits}._pth").write_text(f"python{digits}.zip\n.\n", encoding="ascii")
    shutil.copytree(REPO / "src/glancery", folder / "glancery", ignore=shutil.ignore_patterns("__pycache__"))
    # Compile now and never check again, so that nothing is written there after the installation.
    subprocess.run([folder / "python.exe", "-c", "import compileall, py_compile, sys; sys.exit(not compileall.compile_dir("
                    "'glancery', quiet=1, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH))"], cwd=folder, check=True)


def compiler():
    found = shutil.which("ISCC")
    roots = (os.environ.get(k) for k in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"))
    places = [Path(root) / part / "Inno Setup 6/ISCC.exe" for root in roots if root for part in ("Programs", ".")]
    found = found or next((str(p) for p in places if p.is_file()), None)
    return found or sys.exit("Inno Setup 6 is missing: https://jrsoftware.org/isdl.php")


def main():
    parser = argparse.ArgumentParser(description="Build the Windows installer")
    parser.add_argument("--exe", type=Path, help="Use this island instead of building it")
    args = parser.parse_args()
    iscc = compiler()
    shutil.rmtree(OUT, ignore_errors=True)
    if not args.exe:
        subprocess.run(["cargo", "build", "--release", "--locked"], cwd=REPO / "desktop", check=True)
        args.exe = Path(os.environ.get("CARGO_TARGET_DIR", REPO / "desktop/target")) / "release/glancery-desktop.exe"
    runtime(OUT / "files/runtime")
    shutil.copy2(args.exe, OUT / "files/Glancery.exe")
    shutil.copy2(REPO / "LICENSE", OUT / "files/LICENSE.txt")
    subprocess.run([iscc, "/Qp", f"/DVersion={VERSION}", f"/DOut={OUT}", str(REPO / "installer/glancery.iss")], check=True)
    print(next(OUT.glob("*.exe")))


if __name__ == "__main__":
    main()
