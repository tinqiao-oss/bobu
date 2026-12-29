import errno
import json
import os
import stat
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bobu import cli, doctor, feed, live, proc, quota, store
from support import LocalCase


def script(program):
    return patch.object(quota, "binary", return_value=[sys.executable, "-I", "-S", "-c", program])


GONE = "FileNotFoundError, " + ("WinError 2" if os.name == "nt" else "errno 2")


class Isolation(LocalCase):
    def test_no_installed_agent_can_be_found(self):
        for provider in quota.PROVIDERS:
            with self.assertRaises(FileNotFoundError):
                quota.binary(provider)


class Commands(LocalCase):
    def setUp(self):
        super().setUp()
        self.root.mkdir()
        self.config = self.root / "config.json"

    def test_wrapper_receives_the_official_arguments_in_the_state_folder(self):
        wrapper = self.home / "quota wrapper.py"
        wrapper.write_text("""
import json, os, sys
with open("received.json", "w", encoding="utf-8") as out:
    json.dump([os.getcwd(), sys.argv[1:]], out)
print("Current week (all models): 17% used")
""", encoding="utf-8")
        cmd = [sys.executable, "-I", "-S", str(wrapper), "--flag"]
        store.atomic_json(self.config, {"commands": dict.fromkeys(quota.PROVIDERS, cmd)})
        self.assertEqual(quota.request("claude"), {"claude": {"left": 83, "resets": None}})
        cwd, args = json.loads((self.root / "received.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(cwd), self.root)
        self.assertEqual(args, ["--flag", "-p", "/usage", "--no-session-persistence", "--strict-mcp-config",
                                "--settings", '{"disableAllHooks": true}'])
        self.assertEqual(quota.binary("codex"), [*cmd, "app-server"])
        self.assertEqual(quota.binary("antigravity"), [*cmd, "usage", "--json"])

    def test_wrapper_forwards_eof_and_output(self):
        child = self.home / "child.py"
        child.write_text("""
import sys
assert sys.stdin.read() == ""
assert sys.argv[-1] == '{"disableAllHooks": true}'
print("Current week (all models): 12.5% used")
""", encoding="utf-8")
        wrapper = self.home / "wrapper.py"
        wrapper.write_text("""
import os, subprocess, sys
sys.exit(subprocess.run([sys.executable, "-I", "-S", *sys.argv[1:]],
                        stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0).returncode)
""", encoding="utf-8")
        cmd = [sys.executable, "-I", "-S", str(wrapper), str(child)]
        store.atomic_json(self.config, {"commands": {"claude": cmd}})
        self.assertIsNone(quota.refresh_quota("claude"))
        self.assertEqual(quota.read_quotas()["claude"][0], {"claude": {"left": 87.5, "resets": None}})

    def assert_closed(self, config=None, error=ValueError):
        with patch.object(quota, "_command") as lookup, patch("subprocess.Popen") as spawn:
            self.assertEqual(quota.claude_check(config)["command"], "invalid")
            with self.assertRaises(error):
                quota.binary("claude", config=config)
            self.assertIn("Failed", quota.refresh_quota("claude", config=config))
            lookup.assert_not_called()
            spawn.assert_not_called()

    def test_required_config(self):
        self.assert_closed(self.config, FileNotFoundError)
        for config in ("", False, 1, b"config.json"):
            with self.subTest(config=config):
                self.assert_closed(config)

    def test_invalid_config(self):
        for raw in [b"{", b"[]", b'{"command":{}}', b'{"commands":null}', b'{"commands":[]}',
                    b'{"commands":{"other":null}}', b'{"commands":{"claude":null},"commands":{}}',
                    b'{"commands":{"codex":null,"codex":null}}', b'{"commands":{"codex":NaN}}',
                    b'{"commands":{"codex":"\xff"}}', b"{}" + b" " * 65535]:
            with self.subTest(raw=raw[:80]):
                self.config.write_bytes(raw)
                self.assert_closed()
        for cmd in [[], "tool", [sys.executable, 2], [sys.executable, "\x00"], [""], ["tool"],
                    [str(self.home / "missing")]]:
            with self.subTest(cmd=cmd):
                store.atomic_json(self.config, {"commands": {"codex": cmd}})
                self.assert_closed()

    def test_config_must_be_a_readable_file(self):
        self.config.mkdir()
        self.assert_closed()
        self.config.rmdir()
        self.config.write_bytes(b"{}")
        for error in (FileNotFoundError, PermissionError):
            with patch("os.open", side_effect=error):
                self.assert_closed(error=error)

    def test_reparse_point_or_replaced_config(self):
        self.config.write_bytes(b"{}")
        for mode, attributes in [(stat.S_IFLNK, 0), (stat.S_IFREG, 0x400)]:
            info = SimpleNamespace(st_mode=mode, st_file_attributes=attributes)
            with patch("os.lstat", return_value=info), patch("os.open") as opened:
                self.assert_closed()
                opened.assert_not_called()
        other = self.home / "other.json"
        other.write_bytes(b"{}")
        with patch("os.fstat", return_value=other.stat()):
            self.assert_closed()

    def test_symlinked_config(self):
        target = self.home / "target.json"
        target.write_bytes(b"{}")
        try:
            self.config.symlink_to(target)
        except OSError as error:
            if error.errno == errno.EPERM or getattr(error, "winerror", None) == 1314:
                self.skipTest(str(error))
            raise
        self.assert_closed()
        target.unlink()
        self.assert_closed()

    def test_a_command_that_nobody_may_look_at(self):
        """The file is there, but Windows does not let anybody look: no permission, a locked drive, a virus scanner."""
        look, locked = Path.is_file, set()

        def refuse(path, **more):
            if path.parent in locked:
                raise PermissionError(13, "Access is denied", str(path), 5)
            return look(path, **more)

        home = self.home / ".local/bin"
        folders = [self.home / name for name in ("first", "second")] if os.name == "nt" else []
        for folder in (*folders, home):
            folder.mkdir(parents=True)
            (folder / "claude.exe").touch()
        with patch.object(Path, "is_file", refuse), patch.dict(os.environ, PATH=os.pathsep.join(map(str, folders))):
            for folder in (*folders, home):
                self.assertEqual(Path(quota.binary("claude")[0]).parent, folder)
                locked.add(folder)
            self.assertEqual(quota.command_kind("claude"), "not found")
            self.assertEqual(quota.refresh_quota("claude"), quota.MISSING)
        # At its start the feed only wants to know what the config file says.
        with patch.object(quota, "_command", side_effect=PermissionError) as lookup:
            self.assertFalse(quota.switched_off("claude"))
            store.atomic_json(self.config, {"commands": {"claude": None}})
            self.assertTrue(quota.switched_off("claude"))
            lookup.assert_not_called()

    def test_batch_commands_on_windows(self):
        if os.name != "nt":
            self.skipTest("Windows batch files")
        for suffix in (".CMD", ".bat"):
            file = self.home / ("wrapper" + suffix)
            file.touch()
            store.atomic_json(self.config, {"commands": {"claude": [str(file)]}})
            self.assert_closed()

    def test_a_batch_file_in_an_odd_folder(self):
        if os.name != "nt":
            self.skipTest("Windows batch files")
        for name in ("with space", "a&b", "a^b", "a(1)", "a & (b)"):
            with self.subTest(name=name):
                folder = self.home / name
                folder.mkdir()
                (folder / "show.py").write_text("import json, sys; print(json.dumps(sys.argv[1:]))", encoding="utf-8")
                (folder / "claude.cmd").write_text(f'@"{sys.executable}" "%~dp0show.py" %*\n', encoding="utf-8")
                with patch.dict(os.environ, {"PATH": str(folder)}):
                    command = quota.binary("claude")
                self.assertEqual(json.loads(subprocess.run(command, capture_output=True).stdout), quota._ARGS["claude"])

    def test_bom_and_partial_config(self):
        exe = self.home / "codex.exe"
        exe.touch()
        with patch.dict(os.environ, {"PATH": str(self.home)}), patch("shutil.which", return_value=str(exe)):
            self.assertEqual(quota.binary("codex"), [str(exe), "app-server"])
            data = {"commands": {"claude": [sys.executable]}}
            self.config.write_text(json.dumps(data), encoding="utf-8-sig")
            self.assertEqual(quota.binary("claude")[0], sys.executable)
            self.assertEqual(quota.binary("codex"), [str(exe), "app-server"])

    def test_finds_antigravity_where_its_installer_puts_it(self):
        # Each one goes before the last.
        for folder in (".local/bin", "local/agy/bin", ".gemini/bin"):
            tool = self.home / folder / "agy.exe"
            tool.parent.mkdir(parents=True)
            tool.touch()
            self.assertEqual(quota.binary("antigravity"), [str(tool), "usage", "--json"])

    def test_a_missing_tool_starts_no_cooldown(self):
        with patch.object(quota, "_run", return_value={"antigravity": {"left": 7, "resets": None}}) as request:
            self.assertEqual(quota.refresh_quota("antigravity"), quota.MISSING)
            self.assertEqual(quota.attempts(), {})
            request.assert_not_called()
            store.atomic_json(self.config, {"commands": {"antigravity": [sys.executable]}})
            self.assertIsNone(quota.refresh_quota("antigravity"))
            self.assertEqual(quota.refresh_quota("antigravity"), "Cooldown active")

    def test_disabled_skips_cooldown(self):
        store.atomic_json(self.config, {"commands": {"claude": None}})
        with patch("subprocess.Popen") as spawn:
            with self.assertRaisesRegex(ValueError, "disabled"):
                quota.binary("claude")
            self.assertEqual(quota.refresh_quota("claude"), "Disabled")
            attempts = self.root / "quota/attempts.json"
            self.assertFalse(attempts.exists())
            store.atomic_json(attempts, {"claude": time.time()})
            self.assertEqual(quota.refresh_quota("claude"), "Disabled")
            spawn.assert_not_called()

    def test_cli_required_config(self):
        path = self.home / "explicit.json"
        args = ["refresh-quota", "claude", "--config", str(path)]
        store.atomic_json(self.config, {"commands": {"claude": None}})
        with patch("builtins.print") as output, patch("subprocess.Popen") as spawn:
            self.assertEqual(cli.main(args), 1)
            output.assert_called_once_with(f"claude: Failed ({GONE}). Check the config file.")
            spawn.assert_not_called()
        cmd = [sys.executable, "-I", "-S", "-c", "print('Current week (all models): 15% used')"]
        store.atomic_json(path, {"commands": {"claude": cmd}})
        with patch("builtins.print") as output:
            self.assertEqual(cli.main(args), 0)
            output.assert_called_once_with("claude: OK")
        self.assertEqual(quota.read_quotas()["claude"][0]["claude"]["left"], 85)

    def test_claude_check_never_runs_or_quotes_a_command(self):
        secret = "https://private:password@proxy"
        with patch("subprocess.Popen") as spawn, patch.object(os, "environ", {"HTTPS_PROXY": secret}):
            for commands, expected in [({"claude": [sys.executable, secret]}, "config"), ({"claude": None}, "disabled"),
                                       ({"codex": [secret]}, "invalid"), ({}, "missing")]:
                store.atomic_json(self.config, {"commands": commands})
                with patch.object(quota, "_command", side_effect=FileNotFoundError) as lookup:
                    self.assertEqual(quota.claude_check(self.config),
                                     {"command": expected, "proxy": "http", "no_proxy_bypass": False})
                    self.assertEqual(lookup.call_count, int(expected == "missing"))
            with patch.object(quota, "_command", return_value=[sys.executable, secret]) as lookup:
                self.assertEqual(quota.claude_check(self.config),
                                 {"command": "default", "proxy": "http", "no_proxy_bypass": False})
                lookup.assert_called_once_with("claude", [])
            spawn.assert_not_called()

    def test_claude_check_proxy_precedence_and_bypass(self):
        http, socks = " https://user:password@host ", " SoCkS5h://user:password@host "
        store.atomic_json(self.config, {"commands": {"claude": None}})
        cases = [({}, "none"), ({"https_proxy": http, "HTTPS_PROXY": socks}, "http"),
                 ({"HTTPS_PROXY": socks, "http_proxy": http}, "socks"),
                 ({"https_proxy": "  ", "http_proxy": http, "HTTP_PROXY": socks}, "http"),
                 ({"HTTP_PROXY": http, "ALL_PROXY": socks}, "http"), ({"ALL_PROXY": "socks5://host"}, "socks"),
                 ({"all_proxy": http, "ALL_PROXY": socks}, "none"), ({"all_proxy": socks}, "socks")]
        with patch("subprocess.Popen") as spawn:
            for env, kind in cases:
                for bypass, expected in [("*", True), ("anthropic.com", True), ("localhost .Anthropic.com:443", True),
                                         ("*.anthropic.com", True), ("::1,api.anthropic.com", True), ("claude.ai:80", True),
                                         (".CLAUDE.AI", True), ("*.claude.ai:443", True),
                                         ("localhost,127.0.0.1", False), ("[::1]:443 ::1 evilanthropic.com", False)]:
                    with self.subTest(proxy=kind, bypass=bypass), patch.object(os, "environ", {**env, "NO_PROXY": bypass}):
                        self.assertEqual(quota.claude_check(self.config),
                                         {"command": "disabled", "proxy": kind, "no_proxy_bypass": expected})
            with patch.object(os, "environ", {"no_proxy": "localhost", "NO_PROXY": "*"}):
                self.assertFalse(quota.claude_check(self.config)["no_proxy_bypass"])
            spawn.assert_not_called()

    def test_claude_check_cli(self):
        config = self.home / "other.json"
        with patch("subprocess.Popen") as spawn, patch.object(threading, "excepthook"), patch.object(os, "environ", {}):
            for expected in ("invalid", "disabled"):
                with patch("builtins.print") as output:
                    self.assertEqual(cli.main(["claude-check", "--config", str(config)]), 0)
                    self.assertEqual(json.loads(output.call_args.args[0]),
                                     {"command": expected, "proxy": "none", "no_proxy_bypass": False})
                store.atomic_json(config, {"commands": {"claude": None}})
            spawn.assert_not_called()

    def test_doctor_names_no_folder_title_or_account(self):
        store.atomic_json(self.config, {"commands": {"codex": [sys.executable, "secret"], "grok": None}})
        for name in ("claude/projects", "claude/sessions", "codex/sessions"):
            (self.home / f".{name}").mkdir(parents=True)
        (self.home / f".claude/sessions/{os.getpid()}.json").write_text(json.dumps(
            {"sessionId": "secret-1", "status": "busy", "pid": os.getpid(), "cwd": "C:/secret", "name": "secret",
             "statusUpdatedAt": time.time() * 1000, "startedAt": 0}), encoding="utf-8")
        quota.atomic_json(quota.path("codex"), {"at": time.time() - 7300, "pools": {"codex": {"left": 5, "resets": None}}, "unreadable": time.time()})
        store.atomic_json(self.root / "quota/attempts.json", {"codex": time.time() - 180, "grok": "x"})
        with patch.dict(os.environ, {"HTTPS_PROXY": "https://user:secret@host"}), patch("builtins.print") as output, \
                patch.object(quota, "_start") as spawn:
            os.environ.pop("BOBU_CLAUDE_QUOTA", None)
            self.assertEqual(cli.main(["doctor", "--config", str(self.config)]), 0)
            self.assertNotIn("quota checks off", output.call_args.args[0])
            os.environ["BOBU_CLAUDE_QUOTA"] = "0"
            off = doctor.report()
            self.assertRegex(off, "claude: .*; command: not found; quota checks off")
            self.assertEqual(off.count("quota checks off"), 1)
            self.assertNotIn("secret", off)
            spawn.assert_not_called()
        text = output.call_args.args[0]
        self.assertIn("codex: idle; quota read 2 h ago; asked 3 min ago; answer not understood 0 min ago; command: from the config file", text)
        self.assertRegex(text, "claude: .*; quota never read; command: not found")
        self.assertIn("grok: not used here", text)
        for private in ("secret", str(self.home), self.home.name, Path.home().name):
            self.assertNotIn(private, text)
        self.assertIn("command: invalid config file (JSONDecodeError)", self.with_config("{"))
        self.assertIn(f"command: invalid config file ({GONE})", doctor.report(str(self.home / "none")))
        quota.atomic_json(quota.path("claude"), {"at": time.time(), "pools": {}})
        self.assertIn("no weekly limit read 0 min ago", doctor.report())

    def with_config(self, text):
        self.config.write_text(text, encoding="utf-8")
        return doctor.report()

    def test_an_error_is_told_without_its_message(self):
        with patch.object(live.Claude, "rows", side_effect=KeyError("C:/secret")), patch.object(live.Claude, "present", return_value=True):
            text = doctor.report()
        self.assertRegex(text, r"claude: idle; state unreadable: KeyError at .*live\.py:\d+")
        self.assertNotIn("secret", text)
        def in_a_thread(config):
            thread = threading.Thread(target=quota.pool, args=("secret", 0))
            thread.start()
            thread.join()

        for action, broken, target in (("feed", OSError("C:/secret"), (cli, "feed")), ("doctor", OSError("C:/secret"), (doctor, "report")),
                                       ("claude-check", OSError("https://user:secret@host"), (quota, "claude_check")),
                                       ("feed", in_a_thread, (cli, "feed"))):
            with patch.object(*target, side_effect=broken), patch("builtins.print") as output, patch.object(threading, "excepthook"):
                self.assertEqual(cli.main([action]), None if broken is in_a_thread else 1)
            self.assertRegex(output.call_args.args[0], r"^(OSError at .*cli|ValueError at quota)\.py:\d+")
            self.assertNotIn("secret", output.call_args.args[0])

    def test_the_island_hears_about_failed_quotas_but_not_about_missing_tools(self):
        for problem, heard in (("Timed out. Check the official CLI.", 1), ("Cooldown active", 0), (None, 0),
                               (quota.MISSING, 0),
                               ("Failed (FileNotFoundError). Check the config file.", 1)):
            with patch.object(feed, "refresh_quota", return_value=problem), patch("builtins.print") as output:
                feed.ask("claude")
            self.assertEqual(output.call_count, heard, problem)

    def test_feed_config(self):
        with patch.object(cli, "feed") as stream:
            cli.main(["feed", "--config", "settings.json"])
            stream.assert_called_once_with(config="settings.json")
        for options, providers in [({}, quota.PROVIDERS[1:]), ({"claude_quota": True}, quota.PROVIDERS),
                                   ({"claude_quota": True, "hidden": ["claude"]}, quota.PROVIDERS[1:])]:
            with patch.object(feed.threading, "Thread") as thread, patch("subprocess.Popen") as spawn:
                feed.refresh({}, time.time(), config="settings.json", **options)
                self.assertEqual([c.kwargs["args"][0] for c in thread.call_args_list], list(providers))
                self.assertEqual([c.kwargs["kwargs"] for c in thread.call_args_list], [{"config": "settings.json"}] * len(providers))
                self.assertEqual(thread.return_value.start.call_count, len(providers))
                spawn.assert_not_called()

    def test_feed_claude_switch_and_config_priority(self):
        store.atomic_json(quota.path("claude"), {"at": time.time(), "pools": {"claude": {"left": 40, "resets": None}}})
        for flag in (None, "1", "true"):
            store.atomic_json(self.config, {})
            with patch.dict(os.environ, {"BOBU_HIDDEN": ""}), patch.object(feed.threading, "Thread") as thread, \
                    patch.object(feed, "switched_off", wraps=quota.switched_off) as kind, patch.object(feed, "refresh") as refresh, \
                    patch("builtins.print") as output, patch.object(feed.time, "sleep") as sleep:
                os.environ.pop("BOBU_CLAUDE_QUOTA", None)
                if flag is not None:
                    os.environ["BOBU_CLAUDE_QUOTA"] = flag

                def send(*lines):
                    with patch.object(sys, "stdin", lines), patch.object(feed, "stop_all"), patch.object(os, "_exit"):
                        thread.call_args.kwargs["target"]()

                def state():
                    return json.loads(output.call_args.args[0])

                def steps():
                    self.assertEqual("claude" in state()["quota"], flag == "1")
                    yield  # An idle tick must not check config again.
                    self.assertEqual(kind.call_count, 1)
                    send("claude-quota on", "refresh")
                    yield
                    self.assertIn("claude", state()["quota"])
                    self.assertTrue(refresh.call_args.kwargs["claude_quota"])
                    send("claude-quota off")
                    yield
                    self.assertNotIn("claude", state()["quota"])
                    self.assertFalse(state()["claude_disabled"])
                    store.atomic_json(self.config, {"commands": {"claude": None}})
                    send("refresh")
                    yield
                    self.assertTrue(state()["claude_disabled"])
                    send("claude-quota on", "refresh")
                    yield
                    self.assertNotIn("claude", state()["quota"])
                    self.assertFalse(refresh.call_args.kwargs["claude_quota"])

                sleep.side_effect = steps()
                with self.assertRaises(StopIteration):
                    feed.feed(config=self.config)

    def test_claude_off_hides_only_its_own_quota(self):
        now = time.time()
        for provider, pool in [("claude", "claude"), ("antigravity", "antigravity_claude")]:
            store.atomic_json(quota.path(provider), {"at": now - 60, "unreadable": now,
                                                     "pools": {pool: {"left": 75, "resets": None}}})
        row = live.row("claude", "1", "task", "running", now, context=(23000, 367000))
        reader = live.Live()
        with patch.object(reader, "rows", return_value=[row]), patch.object(reader, "agents", return_value=["claude"]):
            state, saved = feed.snapshot(reader, now, claude_quota=False)
            self.assertEqual(list(saved), ["antigravity"])
            self.assertEqual(list(state["quota"]), ["antigravity_claude"])
            self.assertEqual(state["unreadable"]["quota"], ["antigravity"])
            self.assertEqual((state["agents"], state["rows"]), (["claude"], [row]))
            state, _ = feed.snapshot(reader, now)
            self.assertIn("claude", state["quota"])
            self.assertIn("claude", state["unreadable"]["quota"])


class Quotas(LocalCase):
    def test_claude_usage_text(self):
        now = datetime(2026, 12, 28, 9).timestamp()
        text = ("Current session: 4% used \u00b7 resets Dec 28, 1:50pm (Asia/Singapore)\n"
                "Current week (all models): 12.5% used \u00b7 resets Jan 2, 12:30am (Asia/Singapore)\n"
                "Current week (Fable): 99% used \u00b7 resets Jan 3, 12pm (Asia/Singapore)\n")
        self.assertEqual(quota.parse_claude(text, now),
                         {"claude": {"left": 87.5, "resets": int(datetime(2027, 1, 2, 0, 30).timestamp()),
                                     "short": {"left": 96.0, "resets": int(datetime(2026, 12, 28, 13, 50).timestamp())}}})
        # As it is written now, and used up.
        full = ("Current session: 100% used \u00b7 4h 53m of 5h \u00b7 resets Dec 28, 11:30am (Asia/Singapore)\n"
                "Current week (all models): 27% used \u00b7 day 4 of 7 \u00b7 resets Dec 29, 12pm (Asia/Singapore)\n")
        self.assertEqual(quota.parse_claude(full, now)["claude"]["short"],
                         {"left": 0.0, "resets": int(datetime(2026, 12, 28, 11, 30).timestamp())})
        # Without its end, or with one that cannot be, the 5-hour limit is left out, and the week stays.
        for session in ("Current session: 100% used\n", "Current session: 100% used \u00b7 resets Dec 29, 12pm\n"):
            self.assertEqual(quota.parse_claude(session + "Current week (all models): 27% used \u00b7 resets Dec 29, 12pm\n", now),
                             {"claude": {"left": 73.0, "resets": int(datetime(2026, 12, 29, 12).timestamp())}})
        # A little that is left is not none.
        self.assertEqual(quota.pool(5, 9, {"left": 0.003, "resets": 7})["short"], {"left": 0.01, "resets": 7})
        self.assertEqual(
            quota.parse_claude("Current week (all models): 2% used \u00b7 day 1 of 7 \u00b7 resets Jan 2, 12:30am (X)\n", now),
            {"claude": {"left": 98.0, "resets": int(datetime(2027, 1, 2, 0, 30).timestamp())}},
        )
        self.assertIsNone(quota.parse_claude("Current week (all models): 0% used\nOther · resets Jan 2, 12pm")["claude"]["resets"])
        # In the last days of a year.
        text = ("Current session: 15% used \u00b7 2h 35m of 5h \u00b7 resets Dec 29, 4pm (Asia/Singapore)\n"
                "Current week (all models): 1% used \u00b7 resets Jan 5, 2027, 12pm (Asia/Singapore)\n")
        self.assertEqual(quota.parse_claude(text, datetime(2026, 12, 29, 13, 35).timestamp())["claude"],
                         {"left": 99.0, "resets": int(datetime(2027, 1, 5, 12).timestamp()),
                          "short": {"left": 85.0, "resets": int(datetime(2026, 12, 29, 16).timestamp())}})
        with self.assertRaises(ValueError):
            quota.parse_claude("Please log in")
        for words, expected in {"Dec 29, 12pm (X)": datetime(2026, 12, 29, 12), "Dec 29 at 4:05pm": datetime(2026, 12, 29, 16, 5),
                                "Jan 2, 2027, 12pm (X)": datetime(2027, 1, 2, 12), "Jan 2, 2027 at 1:05am": datetime(2027, 1, 2, 1, 5),
                                "Jan 2, 2028, 12pm": None, "Dec 29, 2026, 12pm": datetime(2026, 12, 29, 12),
                                "Feb 30, 1am": None, "Mar 1, 1am": None, "tomorrow": None}.items():
            self.assertEqual(quota.claude_reset(words, now), expected and expected.timestamp())

    def test_requests_leave_the_calling_session_behind(self):
        program = "import os; print('Current week (all models): %d%% used' % ('CLAUDECODE' in os.environ))"
        with script(program), patch.dict("os.environ", {"CLAUDECODE": "1"}):
            self.assertEqual(quota.request("claude")["claude"]["left"], 100)

    def test_codex_weekly_window(self):
        live = {"primary": {"windowDurationMins": 300, "usedPercent": 1, "resetsAt": 5},
                "secondary": {"windowDurationMins": 10080, "usedPercent": 3, "resetsAt": 9}}
        expected = {"codex": {"left": 97, "resets": 9, "short": {"left": 99, "resets": 5}}}
        self.assertEqual(quota.parse_codex({"rateLimitsByLimitId": {"codex": live}, "rateLimits": {}}), expected)
        self.assertEqual(quota.parse_codex({"rateLimits": live}), expected)
        self.assertEqual(quota.codex_week({"primary": {"window_minutes": 10080, "used_percent": 3, "resets_at": 9}}),
                         {"left": 97, "resets": 9})
        # A 5-hour window without its end, or with nonsense, leaves the week alone.
        for odd in ({"window_minutes": 300, "used_percent": 100}, {"window_minutes": 300, "used_percent": 130, "resets_at": 5}, "unavailable"):
            self.assertEqual(quota.codex_week({"primary": odd, "secondary": {"window_minutes": 10080, "used_percent": 3, "resets_at": 9}}),
                             {"left": 97, "resets": 9})
        with self.assertRaises(ValueError):
            quota.parse_codex({"rateLimits": {"primary": live["primary"], "secondary": None}})

    def test_responds_to_rpc_in_sequence(self):
        with script("""
import json,sys
for method in ("initialize", "initialized", "account/rateLimits/read"):
    message = json.loads(sys.stdin.readline())
    assert message["method"] == method
    if "id" in message:
        print("WARNING: non-json noise on stdout", flush=True)
        print(json.dumps({"id": message["id"], "method": "server/ping"}), flush=True)
        print(json.dumps({"method": "notice"}), flush=True)
        print(json.dumps({"id": message["id"], "result": {
            "rateLimits": {"primary": {"usedPercent": 40, "windowDurationMins": 10080}}
        }}), flush=True)
"""):
            self.assertEqual(quota.request("codex"), {"codex": {"left": 60, "resets": None}})

    def test_antigravity_has_two_pools(self):
        def group(name, left):
            return {"name": name, "buckets": [{"window": "5h", "remaining_fraction": .01},
                                              {"window": "weekly", "remaining_fraction": left,
                                               "reset_time": "2027-01-15T08:00:00Z"}]}
        data = {"command": {"data": {"groups": [group("Gemini Models", .8858636), group("Claude and GPT models", .5)]}}}
        with script(f"print({json.dumps(data)!r})"):
            self.assertEqual(quota.request("antigravity"),
                             {"antigravity": {"left": 88.59, "resets": 1_800_000_000},
                              "antigravity_claude": {"left": 50, "resets": 1_800_000_000}})
        # As it answers now: the 5-hour limit with its end. One that makes no sense leaves the week alone.
        used_up = {"window": "5h", "remaining_fraction": 0, "reset_time": "2027-01-15T08:00:00Z"}
        data["command"]["data"]["groups"][0]["buckets"][0] = used_up
        data["command"]["data"]["groups"][1]["buckets"][0] = {"window": "5h", "remaining_fraction": "none", "reset_time": 5}
        self.assertEqual(quota.parse_antigravity(data),
                         {"antigravity": {"left": 88.59, "resets": 1_800_000_000, "short": {"left": 0, "resets": 1_800_000_000}},
                          "antigravity_claude": {"left": 50, "resets": 1_800_000_000}})

    def test_the_5_hour_limit_is_kept(self):
        short = {"left": 0, "resets": 1_800_000_000}
        store.atomic_json(quota.path("claude"), {"at": 1, "pools": {"claude": {"left": 40, "resets": 9, "short": short}}})
        self.assertEqual(quota.read_quotas()["claude"][0], {"claude": {"left": 40, "resets": 9, "short": short}})
        # A damaged one costs only itself.
        for odd in ({"left": 140, "resets": 5}, {"left": 0}, "used up", [0, 5]):
            store.atomic_json(quota.path("claude"), {"at": 1, "pools": {"claude": {"left": 40, "resets": 9, "short": odd}}})
            self.assertEqual(quota.read_quotas()["claude"][0], {"claude": {"left": 40, "resets": 9}})

    def test_grok_week(self):
        data = {"status": "ok", "plan": "Premium", "period": "weekly", "usedPercent": 0.021668472372697724,
                "resetsAt": "2027-01-15T08:00:00Z", "payAsYouGo": {"mode": "unlimited", "usedCents": 0}, "partialFailure": None}
        with script(f"print({json.dumps(data)!r})"):
            self.assertEqual(quota.request("grok"), {"grok": {"left": 99.98, "resets": 1_800_000_000}})
        self.assertEqual(quota.parse_grok({**data, "usedPercent": 130})["grok"]["left"], 0)
        store.atomic_json(quota.path("grok"), {"at": 1, "pools": {"grok": {"left": 5, "resets": None}}})
        self.assertEqual(self.refreshed("grok", json.dumps({**data, "status": "unavailable"})), (False, False))
        self.assertEqual(self.refreshed("grok", json.dumps({**data, "period": "monthly"})), (False, True))
        self.assertEqual(self.refreshed("grok", json.dumps(data)), (True, False))

    def refreshed(self, provider, output):
        store.atomic_json(self.root / "quota/attempts.json", {})
        program = f"import sys; sys.stdin.readline(); print({output!r}, flush=True); sys.stdin.read()" if provider == "codex" else f"print({output!r})"
        with patch.object(quota, "_command", return_value=[sys.executable, "-I", "-S", "-c", program]):
            problem = quota.refresh_quota(provider)
        return problem is None, quota.unreadable_since(provider) > 0

    def test_an_unknown_answer_is_marked(self):
        week = "Current week (all models): "
        self.assertEqual(self.refreshed("claude", "Weekly: 5%"), (False, False))  # nothing was ever read
        self.assertEqual(self.refreshed("claude", week + "0% used"), (True, False))
        self.assertEqual(self.refreshed("claude", week + "5% used, ends soon"), (True, True))
        self.assertEqual(self.refreshed("claude", "Weekly: 5%"), (False, True))
        self.assertEqual(quota.read_quotas()["claude"][0]["claude"]["left"], 95)
        self.assertEqual(self.refreshed("claude", week + "0% used"), (True, False))
        with patch.object(quota, "_command", return_value=[sys.executable, "-I", "-S", "-c", "raise SystemExit(1)"]):
            store.atomic_json(self.root / "quota/attempts.json", {})
            self.assertIn("Failed", quota.refresh_quota("claude"))
        self.assertEqual(quota.unreadable_since("claude"), 0)
        for provider, output in (("antigravity", "{}"), ("antigravity", "plain"), ("codex", '{"id": 1, "result": {}}\n{"id": 2, "result": {}}')):
            with self.subTest(provider=provider, output=output):
                store.atomic_json(quota.path(provider), {"at": 1, "pools": {provider: {"left": 5, "resets": None}}})
                self.assertEqual(self.refreshed(provider, output), (False, True))

    def test_an_account_without_a_weekly_limit(self):
        old = {"left": 95, "resets": None}
        refused = '{"id": 1, "result": {}}\n{"id": 2, "error": {"code": -32600, "message": "chatgpt authentication required to read rate limits"}}'
        for provider, output in (("claude", "Total cost:            $0.0000\nTotal duration (API):  0s"), ("codex", refused)):
            with self.subTest(provider=provider):
                store.atomic_json(quota.path(provider), {"at": 1, "pools": {provider: old}})
                self.assertEqual(self.refreshed(provider, output), (True, False))
                self.assertEqual(quota.read_quotas()[provider][0], {})
        # Offline, it only tells which account it uses.
        store.atomic_json(quota.path("claude"), {"at": 1, "pools": {"claude": old}})
        self.assertEqual(self.refreshed("claude", "You are currently using your subscription to power your Claude Code usage"), (False, False))
        self.assertEqual(quota.read_quotas()["claude"][0], {"claude": old})

    def test_failed_refresh_keeps_the_old_value_and_cools_down(self):
        pools = {"codex": {"left": 20, "resets": None}}
        store.atomic_json(quota.path("codex"), {"at": 1, "pools": pools})
        store.atomic_json(self.root / "config.json", {"commands": dict.fromkeys(quota.PROVIDERS, [sys.executable])})
        with patch.object(quota, "_run", side_effect=TimeoutError) as request:
            self.assertIn("Timed out", quota.refresh_quota("codex"))
            self.assertIn("Cooldown", quota.refresh_quota("codex"))
            request.assert_called_once()
        self.assertEqual(quota.read_quotas(), {"codex": (pools, 1)})
        with patch.object(quota, "_run", return_value={"claude": {"left": 7, "resets": 8}}), patch("builtins.print"):
            self.assertEqual(cli.main(["refresh-quota", "claude"]), 0)
            self.assertEqual(cli.main(["refresh-quota", "claude"]), 1)
        saved, at = quota.read_quotas()["claude"]
        self.assertEqual(saved, {"claude": {"left": 7, "resets": 8}})
        self.assertLess(abs(time.time() - at), 5)

    def test_timeout_targets_only_the_launched_child(self):
        with patch.object(quota, "binary", return_value=["agy", "usage", "--json"]), \
                patch("subprocess.Popen") as spawn, patch.object(quota, "stop_tree") as stop:
            child = spawn.return_value.__enter__.return_value
            child.wait.side_effect = subprocess.TimeoutExpired("agy", 15)
            with self.assertRaises(subprocess.TimeoutExpired):
                quota.request("antigravity")
            child.wait.assert_called_once_with(timeout=60)
            if os.name == "nt":
                self.assertEqual(spawn.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
            stop.assert_called_once_with(child)

    def test_what_a_command_leaves_running_does_not_hold_it_up(self):
        seen, end = self.home / "pid", self.home / "end"
        left = ("import os, sys, time\nuntil = time.time() + 15\n"
                "while time.time() < until and not os.path.exists(sys.argv[1]): time.sleep(.05)")
        program = ("import subprocess, sys\n"
                   f"child = subprocess.Popen([sys.executable, '-I', '-S', '-c', {left!r}, {str(end)!r}])\n"
                   f"open({str(seen)!r}, 'w').write(str(child.pid))\n"
                   "print('Current week (all models): 40% used')")
        try:
            with script(program):
                self.assertEqual(quota.request("claude"), {"claude": {"left": 60, "resets": None}})
            self.assertIsNotNone(proc.process_started_at(int(seen.read_text())))
        finally:
            end.touch()
            until = time.time() + 20
            while time.time() < until and proc.process_started_at(int(seen.read_text())):
                time.sleep(0.05)

    def test_single_flight(self):
        started, release = threading.Event(), threading.Event()

        def block(provider, command):
            started.set()
            release.wait(3)
            return {"codex": {"left": 10, "resets": None}}

        store.atomic_json(self.root / "config.json", {"commands": {"codex": [sys.executable]}})
        with patch.object(quota, "_run", side_effect=block) as request:
            worker = threading.Thread(target=quota.refresh_quota, args=("codex",))
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                self.assertIn("progress", quota.refresh_quota("codex"))
                request.assert_called_once()
            finally:
                release.set()
                worker.join(4)
        self.assertIn("codex", quota.read_quotas())
