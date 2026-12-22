import json
import subprocess
import sys
import threading
import time
from datetime import datetime
from unittest.mock import patch

from glancery import cli, quota, store
from support import LocalCase


def script(program):
    return patch.object(quota, "binary", return_value=[sys.executable, "-I", "-S", "-c", program])


class Quotas(LocalCase):
    def test_claude_usage_text(self):
        now = datetime(2026, 12, 28, 9).timestamp()
        text = ("Current session: 4% used \u00b7 resets Dec 28, 4:50pm (Asia/Singapore)\n"
                "Current week (all models): 12.5% used \u00b7 resets Jan 2, 12:30am (Asia/Singapore)\n"
                "Current week (Fable): 99% used \u00b7 resets Jan 3, 12pm (Asia/Singapore)\n")
        self.assertEqual(quota.parse_claude(text, now),
                         {"claude": {"left": 87.5, "resets": int(datetime(2027, 1, 2, 0, 30).timestamp())}})
        self.assertIsNone(quota.parse_claude("Current week (all models): 0% used")["claude"]["resets"])
        with self.assertRaises(ValueError):
            quota.parse_claude("Please log in")
        for words, expected in {"Dec 29, 12pm (X)": datetime(2026, 12, 29, 12), "Dec 29 at 4:05pm": datetime(2026, 12, 29, 16, 5),
                                "Feb 30, 1am": None, "Mar 1, 1am": None, "tomorrow": None}.items():
            self.assertEqual(quota.claude_reset(words, now), expected and expected.timestamp())

    def test_requests_leave_the_calling_session_behind(self):
        program = "import os; print('Current week (all models): %d%% used' % ('CLAUDECODE' in os.environ))"
        with script(program), patch.dict("os.environ", {"CLAUDECODE": "1"}):
            self.assertEqual(quota.request("claude")["claude"]["left"], 100)

    def test_codex_weekly_window(self):
        live = {"primary": {"windowDurationMins": 300, "usedPercent": 1, "resetsAt": 5},
                "secondary": {"windowDurationMins": 10080, "usedPercent": 3, "resetsAt": 9}}
        expected = {"codex": {"left": 97, "resets": 9}}
        self.assertEqual(quota.parse_codex({"rateLimitsByLimitId": {"codex": live}, "rateLimits": {}}), expected)
        self.assertEqual(quota.parse_codex({"rateLimits": live}), expected)
        self.assertEqual(quota.codex_week({"primary": {"window_minutes": 10080, "used_percent": 3, "resets_at": 9}}),
                         expected["codex"])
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

    def test_failed_refresh_keeps_the_old_value_and_cools_down(self):
        pools = {"codex": {"left": 20, "resets": None}}
        store.atomic_json(quota.path("codex"), {"at": 1, "pools": pools})
        with patch.object(quota, "request", side_effect=TimeoutError) as request:
            self.assertIn("Timed out", quota.refresh_quota("codex"))
            self.assertIn("Cooldown", quota.refresh_quota("codex"))
            request.assert_called_once()
        self.assertEqual(quota.read_quotas(), {"codex": (pools, 1)})
        with patch.object(quota, "request", return_value={"claude": {"left": 7, "resets": 8}}), patch("builtins.print"):
            self.assertEqual(cli.main(["refresh-quota", "claude"]), 0)
            self.assertEqual(cli.main(["refresh-quota", "claude"]), 1)
        saved, at = quota.read_quotas()["claude"]
        self.assertEqual(saved, {"claude": {"left": 7, "resets": 8}})
        self.assertLess(abs(time.time() - at), 5)

    def test_timeout_targets_only_the_launched_child(self):
        with patch.object(quota, "binary", return_value=["agy", "usage", "--json"]), \
                patch("subprocess.Popen") as spawn, patch.object(quota, "stop_tree") as stop:
            child = spawn.return_value.__enter__.return_value
            child.communicate.side_effect = subprocess.TimeoutExpired("agy", 15)
            with self.assertRaises(subprocess.TimeoutExpired):
                quota.request("antigravity")
            stop.assert_called_once_with(child)

    def test_single_flight(self):
        started, release = threading.Event(), threading.Event()

        def block(provider):
            started.set()
            release.wait(3)
            return {"codex": {"left": 10, "resets": None}}

        with patch.object(quota, "request", side_effect=block) as request:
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
