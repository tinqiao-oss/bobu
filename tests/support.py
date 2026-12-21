"""Use ordinary workspace directories even on hosts with restricted temp ACLs."""

import os
import shutil
import unittest
import uuid
from pathlib import Path


class LocalCase(unittest.TestCase):
    def setUp(self):
        self.home = Path.cwd() / (".tmp-test-" + uuid.uuid4().hex)
        self.home.mkdir()
        self.addCleanup(shutil.rmtree, self.home)
        self.root = self.home / "state"
        for key, value in {"GLANCERY_HOME": str(self.root), "HOME": str(self.home),
                           "USERPROFILE": str(self.home), "GLANCERY_WRAPPED_RUN_ID": ""}.items():
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ[key])
            else:
                self.addCleanup(os.environ.pop, key, None)
            os.environ[key] = value
