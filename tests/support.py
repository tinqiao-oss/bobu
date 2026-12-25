"""Use ordinary workspace directories even on hosts with restricted temp ACLs."""

import os
import shutil
import unittest
import uuid
from pathlib import Path


# Only what the system itself brings: a test must never start an installed agent.
SYSTEM_PATH = os.path.join(os.environ.get("SystemRoot", ""), "System32") if os.name == "nt" else "/usr/bin:/bin"


class LocalCase(unittest.TestCase):
    def setUp(self):
        self.home = Path.cwd() / (".tmp-test-" + uuid.uuid4().hex)
        self.home.mkdir()
        self.addCleanup(shutil.rmtree, self.home)
        self.root = self.home / "state"
        for key, value in {"BOBU_HOME": str(self.root), "HOME": str(self.home),
                           "USERPROFILE": str(self.home), "LOCALAPPDATA": str(self.home / "local"), "PATH": SYSTEM_PATH}.items():
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ[key])
            else:
                self.addCleanup(os.environ.pop, key, None)
            os.environ[key] = value
        for key in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME"):
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ.pop(key))
