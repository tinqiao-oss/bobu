from unittest.mock import patch

from glancery import store
from glancery.paths import state_dir
from support import LocalCase


class Storage(LocalCase):
    def test_event_and_paths(self):
        self.assertEqual(state_dir(), self.root)
        event = store.write_event({"kind": "run_start", "label": "Tést"})
        self.assertEqual(list(store.read_events()), [event])
        path, = self.root.glob("events/*/*.json")
        self.assertEqual(path.parent.name, event["ts"][:10])
        self.assertNotIn(b"\r", path.read_bytes())
        self.assertIn("Tést".encode(), path.read_bytes())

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
        self.assertEqual(list(store.records(self.home)), [])
        self.assertIsNone(store.read_json(self.home / "absent.json"))

    def test_atomic_failure(self):
        target = self.home / "value.json"
        store.atomic_json(target, {"old": True})
        with patch("os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            store.atomic_json(target, {"new": True})
        self.assertEqual(store.read_json(target), {"old": True})
        self.assertEqual(list(self.home.glob("*.tmp")), [])

    def test_prune_only_old_days(self):
        old = self.root / "events/2000-01-01"
        store.atomic_json(old / "a.json", {})
        store.write_event({"kind": "run_start"})
        store.prune()
        self.assertFalse(old.exists())
        self.assertEqual(len(list(store.read_events())), 1)
