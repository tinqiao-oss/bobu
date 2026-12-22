import json
import subprocess
import sys
import threading
from unittest.mock import patch

from glancery import quota, store
from support import LocalCase


class Quotas(LocalCase):
    def test_passive_selection(self):
        path = quota.snapshots() / "claude"
        store.atomic_json(path / "one.json", {"captured_at": 1, "five_hour": {"used_percent": 1},
                                               "seven_day": {"used_percent": 98}})
        store.atomic_json(path / "two.json", {"captured_at": 2, "five_hour": {"used_percent": 42}})
        with patch("subprocess.Popen", side_effect=AssertionError):
            values = quota.read_quotas()["claude"]
        self.assertEqual(values["five_hour"]["used_percent"], 42)
        self.assertEqual(values["seven_day"]["remaining_percent"], 2)

    def test_claude_usage_text(self):
        text = ("You are currently using your subscription\n\n"
                "Current session: 4% used \u00b7 resets Dec 22, 4:50pm (Asia/Singapore)\n"
                "Current week (all models): 12.5% used \u00b7 resets Dec 29, 12pm (Asia/Singapore)\n"
                "Current week (Fable): 99% used \u00b7 resets Dec 29, 12pm (Asia/Singapore)\n")
        args = [sys.executable, "-I", "-S", "-c", f"import sys; sys.stdout.buffer.write({text.encode()!r})"]
        with patch.object(quota, "binary", return_value=args):
            values = quota.refresh_quota("claude")["snapshot"]
        self.assertEqual(values["five_hour"]["used_percent"], 4)
        self.assertEqual((values["seven_day"]["remaining_percent"], values["seven_day"]["source"]), (87.5, "manual"))
        with self.assertRaises(ValueError):
            quota.parse_claude("Please log in")

    def test_requests_leave_the_calling_session_behind(self):
        program = "import os; print('Current session: %d%% used' % ('CLAUDECODE' in os.environ), os.getcwd())"
        with patch.object(quota, "binary", return_value=[sys.executable, "-I", "-S", "-c", program]), \
                patch.dict("os.environ", {"CLAUDECODE": "1"}):
            self.assertEqual(quota.request("claude")["windows"][0]["used_percent"], 0)

    def test_passive_or_manual(self):
        quota.save_manual("antigravity", {"captured_at": 50, "windows": [{"remaining_percent": 20}]})
        path = quota.snapshots() / "antigravity/one.json"
        for stamp, source in [(40, "manual"), (60, "passive_statusline")]:
            store.atomic_json(path, {"captured_at": stamp, "quota": [{"remaining_fraction": .2}]})
            self.assertEqual(quota.read_quotas()["antigravity"]["source"], source)

    def test_dynamic_codex_windows(self):
        payload = {"primary": {"windowDurationMins": 180, "usedPercent": 1, "resetsAt": 5},
                   "secondary": {"windowDurationMins": 10080, "usedPercent": 3},
                   "rateLimitResetCredits": {"availableCount": 2}}
        result = quota.parse_codex({"rateLimitsByLimitId": {"codex": payload}, "rateLimits": {}})
        self.assertEqual([w["window"] for w in result["windows"]], ["3h", "7d"])
        self.assertEqual(result["available_count"], 2)
        self.assertEqual(result, quota.parse_codex({"rateLimits": payload}))
        self.assertEqual(quota.duration(45), "45m")

    def test_responds_to_rpc_in_sequence(self):
        program = """
import json,sys
for method in ("initialize", "initialized", "account/rateLimits/read"):
    message = json.loads(sys.stdin.readline())
    assert message["method"] == method
    if "id" in message:
        print("WARNING: non-json noise on stdout", flush=True)
        print(json.dumps({"id": message["id"], "method": "server/ping"}), flush=True)
        print(json.dumps({"method": "notice"}), flush=True)
        print(json.dumps({"id": message["id"], "result": {
            "rateLimits": {"primary": {"usedPercent": 40, "windowDurationMins": 300}}
        }}), flush=True)
"""
        with patch.object(quota, "binary", return_value=[sys.executable, "-I", "-S", "-c", program]):
            result = quota.request("codex")
        self.assertEqual(result["windows"][0]["window"], "5h")

    def test_usage_command(self):
        b1 = {"id": "gemini-weekly", "name": "Weekly Limit Remaining", "window": "weekly",
              "remaining_fraction": 0.8858636, "reset_time": "2026-02-01T12:00:00Z"}
        b2 = {"id": "3p-weekly", "name": "Weekly Limit Remaining", "window": "weekly",
              "remaining_fraction": 0.81961405, "reset_time": "2026-02-01T12:00:00Z"}
        data = {"command": {"data": {"groups": [
            {"name": "Gemini Models", "buckets": [b1]},
            {"name": "Claude and GPT models", "buckets": [b2]},
        ]}}}
        args = [sys.executable, "-I", "-S", "-c", f"print({json.dumps(data)!r})"]
        with patch.object(quota, "binary", return_value=args):
            result = quota.request("antigravity")
        self.assertEqual([w["group"] for w in result["windows"]], ["Gemini Models", "Claude and GPT models"])
        self.assertEqual(result["windows"][0]["remaining_percent"], 88.59)
        self.assertEqual(result["windows"][0]["used_percent"], 11.41)

    def test_failed_refresh_and_cooldown(self):
        quota.save_manual("codex", {"windows": [{"remaining_percent": 20}]})
        with patch.object(quota, "request", side_effect=TimeoutError) as request:
            result = quota.refresh_quota("codex", 1)
            self.assertIn("error", result)
            self.assertEqual(result["snapshot"]["windows"][0]["remaining_percent"], 20)
            self.assertGreaterEqual(quota.refresh_quota("codex")["cooldown_remaining_s"], 299)
            request.assert_called_once()
            self.assertEqual(quota.cooldowns()["antigravity"], 0)

    def test_timeout_targets_only_the_launched_child(self):
        with patch.object(quota, "binary", return_value=["agy", "usage", "--json"]), \
                patch("subprocess.Popen") as spawn, patch.object(quota, "stop_tree") as stop:
            child = spawn.return_value.__enter__.return_value
            child.communicate.side_effect = subprocess.TimeoutExpired("agy", 15)
            with self.assertRaises(subprocess.TimeoutExpired):
                quota.request("antigravity")
            child.communicate.assert_called_once_with(timeout=30)
            stop.assert_called_once_with(child)

    def test_single_flight(self):
        started, release = threading.Event(), threading.Event()

        def block(provider):
            started.set()
            release.wait(3)
            return {"windows": [{"remaining_percent": 10}]}

        with patch.object(quota, "request", side_effect=block) as request:
            worker = threading.Thread(target=quota.refresh_quota, args=("codex",))
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                self.assertIn("progress", quota.refresh_quota("codex")["note"])
                request.assert_called_once()
            finally:
                release.set()
                worker.join(4)
        self.assertIsNotNone(quota.read_quotas()["codex"])
