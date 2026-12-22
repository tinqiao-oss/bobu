from glancery import installer, store
from support import LocalCase


class Setup(LocalCase):
    def test_round_trip(self):
        original = {"type": "command", "command": "echo existing", "padding": 3, "refreshInterval": 5}
        other = {"hooks": [{"type": "command", "command": "echo user"}]}
        for provider in installer.EVENTS:
            path, settings = installer.config_paths(provider)
            config = ({"guard": {"Stop": []}} if provider == "antigravity"
                      else {"hooks": {"Stop": [other]}, "unrelated": 5})
            if path == settings:
                config["statusLine"] = original
            store.atomic_json(path, config)
            if settings and settings != path:
                store.atomic_json(settings, {"statusLine": original})
            installer.install(provider)
            first = path.read_bytes()
            installer.install(provider)
            self.assertEqual(first, path.read_bytes())
            self.assertEqual(installer.doctor(provider), "OK")
            self.assertEqual(len(list(path.parent.glob(path.name + "*.bak"))), 1)
            current = store.read_json(path)
            if provider == "antigravity":
                self.assertEqual(current["glancery"]["Stop"][0]["type"], "command")
                self.assertEqual(current["guard"], config["guard"])
            else:
                self.assertEqual(current["hooks"]["Stop"][0], other)
            if settings:
                wrapped_sl = store.read_json(settings)["statusLine"]
                self.assertIn("--chain-id " + provider, wrapped_sl["command"])
                self.assertEqual((wrapped_sl["padding"], wrapped_sl["refreshInterval"]), (3, 5))
                if provider == "antigravity":
                    self.assertTrue(wrapped_sl.get("enabled"))
            installer.uninstall(provider)
            installer.uninstall(provider)
            self.assertEqual(store.read_json(path), config)
            if settings:
                self.assertEqual(store.read_json(settings)["statusLine"], original)

    def test_no_statusline_and_user_changes(self):
        installer.install("claude")
        path, _ = installer.config_paths("claude")
        data = store.read_json(path)
        self.assertNotIn("--chain-id", data["statusLine"]["command"])
        self.assertEqual(data["hooks"]["Notification"][0]["matcher"], "permission_prompt")
        installer.uninstall("claude")
        self.assertEqual(store.read_json(path), {})
        installer.install("claude")
        data["statusLine"] = {"command": "echo new"}
        store.atomic_json(path, data)
        self.assertIn("changed", installer.doctor("claude"))
        installer.uninstall("claude")
        self.assertEqual(store.read_json(path)["statusLine"], data["statusLine"])

    def test_preserve_handler_added_after_install(self):
        installer.install("codex")
        path, _ = installer.config_paths("codex")
        data = store.read_json(path)
        new_handler = {"type": "command", "command": "echo later"}
        data["hooks"]["Stop"][0]["hooks"].append(new_handler)
        store.atomic_json(path, data)
        installer.uninstall("codex")
        self.assertEqual(store.read_json(path)["hooks"]["Stop"], [{"hooks": [new_handler]}])

    def test_unmanaged_group_and_invalid_json(self):
        path, _ = installer.config_paths("antigravity")
        store.atomic_json(path, {"glancery": {"custom": 1}})
        with self.assertRaises(ValueError):
            installer.install("antigravity")
        with open(path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write("broken")
        with self.assertRaises(ValueError):
            installer.install("antigravity")
        self.assertEqual(path.read_text(encoding="utf-8"), "broken")
