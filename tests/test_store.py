import re
from pathlib import Path
from unittest.mock import patch

from glancery import __version__, store
from glancery.paths import state_dir
from support import LocalCase


class Version(LocalCase):
    def test_both_parts_have_the_same(self):
        for name in ("Cargo.toml", "Cargo.lock"):
            text = (Path(__file__).parents[1] / "desktop" / name).read_text(encoding="utf-8")
            self.assertEqual(re.search(r'name = "glancery-desktop"\nversion = "(.+)"', text)[1], __version__)


class Storage(LocalCase):
    def test_paths_and_plain_text(self):
        self.assertEqual(state_dir(), self.root)
        path = self.root / "deep/a.json"
        store.atomic_json(path, {"label": "Tést"})
        self.assertNotIn(b"\r", path.read_bytes())
        self.assertIn("Tést".encode(), path.read_bytes())
        self.assertEqual([store.clean(x) for x in ("ok", "", "a\nb", "mail a@b.com", 5)], ["ok"] + [None] * 4)
        self.assertEqual(store.seconds("2027-01-15T08:00:00Z"), 1_800_000_000)
        self.assertIsNone(store.seconds("soon"))

    def test_reading_does_not_get_in_the_way(self):
        path = self.home / "a.json"
        path.write_text("old", encoding="utf-8")
        with store.open_shared(path) as stream:
            path.write_text("new", encoding="utf-8")
            path.unlink()
            self.assertEqual(stream.read(), b"new")
        with self.assertRaises(FileNotFoundError):
            store.open_shared(path)

    def test_tolerates_corrupt_and_large_files(self):
        for name, content in [("bad.json", "{"), ("big.json", " " * 65536 + "{}"),
                              ("wrong.json", "[]"), ("badnum.json", '{"n": NaN}'),
                              ("ignored.tmp", '{"a":1}')]:
            with open(self.home / name, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
            self.assertIsNone(store.read_json(self.home / name))
        self.assertIsNone(store.read_json(self.home / "absent.json"))

    def test_atomic_failure(self):
        target = self.home / "value.json"
        store.atomic_json(target, {"old": True})
        with patch("os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            store.atomic_json(target, {"new": True})
        self.assertEqual(store.read_json(target), {"old": True})
        self.assertEqual(list(self.home.glob("*.tmp")), [])
