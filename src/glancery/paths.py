import os
import sys
from pathlib import Path


def state_dir():
    if override := os.getenv("GLANCERY_HOME"):
        return Path(override).expanduser().absolute()
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local") / "glancery"
    if sys.platform == "darwin":
        return home / "Library/Application Support/glancery"
    return Path(os.getenv("XDG_STATE_HOME") or home / ".local/state") / "glancery"
