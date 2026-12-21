import io
import json
import os
from contextlib import redirect_stdout
from unittest.mock import patch

from glancery import cli, proc, quota
from support import LocalCase


class Commands(LocalCase):
    def invoke(self, *args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(cli.main(args), 0)
        return stream.getvalue()

    def test_process_identity(self):
        pid = os.getpid()
        start = proc.process_started_at(pid)
        self.assertIsNotNone(start)
        self.assertTrue(proc.is_process_alive(pid, start))
        self.assertFalse(proc.is_process_alive(pid, start + 1))
        self.assertFalse(proc.is_process_alive(-1))

    def test_parents(self):
        for name in ["CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID",
                     "ANTIGRAVITY_CONVERSATION_ID"]:
            self.assertEqual(cli.auto_parent({name: "x"})["parent_session_id"], "x")
        self.assertEqual(cli.auto_parent({"CODEX_THREAD_ID": "a", "CLAUDE_CODE_SESSION_ID": "b"}),
                         {"caller_ambiguous": True})
        self.assertEqual(cli.auto_parent({"CODEX_THREAD_ID": "a", "CODEX_SESSION_ID": "b"})["parent_source"], "codex")

    def test_emit_and_status(self):
        pid = os.getpid()
        event = json.loads(self.invoke("emit", "--kind", "run_start", "--run-id", "x", "--pid", str(pid),
                                       "--parent-session", "abc", "--auto-parent", "--label", "example"))
        self.assertEqual(event["process_started_at"], proc.process_started_at(pid))
        self.assertEqual(event["parent_session_id"], "abc")
        self.invoke("emit", "--kind", "run_end", "--run-id", "x", "--no-answer-present", "--exit-code", "0")
        card = json.loads(self.invoke("status"))["cards"][0]
        self.assertEqual(card["warning"], "empty_answer")

    def test_cached_quota(self):
        with patch("sys.stdin", io.StringIO('{"windows":[{"window":"1h","used_percent":20}]}')):
            self.invoke("emit", "--quota-codex")
        self.assertEqual(quota.read_quotas()["codex"]["windows"][0]["remaining_percent"], 80)

    def test_install_message(self):
        self.assertIn("/hooks", self.invoke("install", "codex"))
        self.assertIn("OK", self.invoke("doctor", "codex"))
        self.assertIn("Uninstalled", self.invoke("uninstall", "codex"))
