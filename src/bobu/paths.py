import os
import sys
from pathlib import Path


def state_dir():
    if override := os.getenv("BOBU_HOME"):
        return Path(override).expanduser().absolute()
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local") / "bobu"
    if sys.platform == "darwin":
        return home / "Library/Application Support/bobu"
    return Path(os.getenv("XDG_STATE_HOME") or home / ".local/state") / "bobu"
