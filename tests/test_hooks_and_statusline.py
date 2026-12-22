import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from glancery import hook_entry, installer, store
from support import LocalCase


class Isolated(LocalCase):
    def invoke(self, provider, data, *args, script="hook", **env):
        path = Path(hook_entry.__file__).with_name(script + "_entry.py")
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        keys = ("GLANCERY_HOME", "HOME", "USERPROFILE", "SYSTEMROOT", "COMSPEC", "PATH", "TEMP", "TMP")
        base = {key: os.environ[key] for key in keys if key in os.environ}
        run = subprocess.run([sys.executable, "-I", "-S", "-B", str(path), provider, *args],
                             env={**base, **env}, input=raw, capture_output=True,
                             timeout=6, check=True, cwd=self.home)
        self.assertEqual(run.stderr, b"")
        if script == "hook":
            self.assertEqual(run.stdout, b"{}\n")
        return run.stdout

    def snapshot(self, provider, session="abc"):
        key = hashlib.sha256(session.encode()).hexdigest()[:16]
        return self.root / "snapshots" / provider / f"{key}.json"

    def test_fail_open_and_wrapped(self):
        self.invoke("codex", b"broken")
        self.invoke("claude", {"session_id": "a"}, "Stop", GLANCERY_WRAPPED_RUN_ID="x")
        self.invoke("antigravity", {"session_id": "wrong"}, "SessionStart")
        self.assertFalse(self.root.exists())

    def test_claude(self):
        data = {"session_id": "abc", "prompt_id": "tt", "background_tasks": ["private"],
                "prompt": "private", "last_assistant_message": "private",
                "cwd": "user@example.invalid", "tool_input": "private", "transcript_path": "C:/t.jsonl"}
        for name in ["SessionStart", "UserPromptSubmit", "Notification", "Stop", "StopFailure", "SessionEnd"]:
            self.invoke("claude", data, name, CLAUDE_PID=str(os.getpid()))
        events = list(store.read_events())
        self.assertEqual({e["kind"] for e in events}, {"session_start", "turn_start", "waiting_approval",
                                                      "turn_end", "turn_failed", "session_end"})
        self.assertNotIn("private", str(events))
        self.assertNotIn("@", str(events))
        stop = next(e for e in events if e["kind"] == "turn_end")
        self.assertEqual(stop["turn_id"], "tt")
        self.assertEqual(stop["transcript_path"], "C:/t.jsonl")
        self.assertEqual(stop["background_tasks"], 1)
        self.assertGreater(stop["process_started_at"], 0)

    def test_codex(self):
        for name in ("SessionStart", "UserPromptSubmit", "Interrupt", "Stop", "SessionEnd"):
            self.invoke("codex", {"hook_event_name": name, "session_id": "session", "turn_id": "turn"})
        self.assertEqual({e["kind"] for e in store.read_events()},
                         {"session_start", "turn_start", "turn_interrupted", "turn_end", "session_end"})

    def test_antigravity(self):
        for reason in ("ERROR", "USER_CANCELED", "DONE"):
            self.invoke("antigravity", {"conversationId": "child", "rootConversationId": "wrong",
                        "hookEventName": "Stop", "terminationReason": reason, "fullyIdle": False},
                        ANTIGRAVITY_ROOT_CONVERSATION_ID="outer")
        events = list(store.read_events())
        self.assertEqual({e["kind"] for e in events}, {"turn_end", "turn_failed", "turn_interrupted"})
        self.assertEqual({e["session_id"] for e in events}, {"child"})
        self.assertFalse(next(e for e in events if e["kind"] == "turn_end")["fully_idle"])

    def test_claude_windows(self):
        payload = {"session_id": "abc", "model": {"id": "fast"}, "lastUserInput": "secret",
                   "rate_limits": {"five_hour": {"used_percentage": 0, "resets_at": 100}}}
        self.invoke("claude", payload, script="statusline")
        path = self.snapshot("claude")
        saved = store.read_json(path)
        self.assertEqual(saved["five_hour"]["remaining_percent"], 100)
        self.assertEqual(saved["five_hour"]["resets_at"], "1970-01-01T00:01:40.000000Z")
        self.assertIsNone(saved["seven_day"])
        self.assertNotIn("secret", str(saved))
        self.invoke("claude", {"session_id": "abc", "rate_limits": {}}, script="statusline")
        self.assertEqual(store.read_json(path), saved)
        payload["rate_limits"]["five_hour"]["resets_at"] = "2026-02-01T03:00:00+03:00"
        self.invoke("claude", payload, script="statusline")
        self.assertIn("T00:00:00", store.read_json(path)["five_hour"]["resets_at"])

    def test_debounce(self):
        payload = {"conversationId": "abc", "agentState": "working", "toolConfirmationPending": True,
                   "quota": [{"name": "base", "remainingFraction": .7}], "lastUserInput": "secret"}
        self.invoke("antigravity", payload, script="statusline")
        path = self.snapshot("antigravity")
        first = path.stat().st_mtime_ns
        self.invoke("antigravity", payload, script="statusline")
        self.assertEqual(first, path.stat().st_mtime_ns)
        self.assertNotIn("secret", path.read_text(encoding="utf-8"))
        self.assertEqual(store.read_json(path)["quota"][0]["remaining_percent"], 70)
        payload["toolConfirmationPending"] = False
        self.invoke("antigravity", payload, script="statusline")
        self.assertFalse(store.read_json(path)["tool_confirmation_pending"])
        # Active Antigravity CLI state refreshes heartbeat once older than 60s
        old = store.read_json(path)
        old["captured_at"] = "2020-01-01T00:00:00.000000Z"
        store.atomic_json(path, old)
        self.invoke("antigravity", payload, script="statusline")
        self.assertNotEqual(store.read_json(path)["captured_at"], "2020-01-01T00:00:00.000000Z")

    def test_scoped_at_paths_allowed_but_emails_rejected(self):
        self.assertEqual(store.clean(r"E:\repos\@scope\pkg"), r"E:\repos\@scope\pkg")
        self.assertEqual(store.clean("Fix @mentions bug"), "Fix @mentions bug")
        self.assertIsNone(store.clean("user@example.com"))
        self.assertIsNone(store.clean("mail alice@corp.invalid now"))

    def test_real_chains_preserve_bytes_even_on_bad_input(self):
        command = f'"{sys.executable}" -I -S -B -c "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"'
        raw = b'  { "lastUserInput": "abc" }\r\n\xff'
        for provider in ("claude", "antigravity"):
            settings = installer.config_paths(provider)[1]
            store.atomic_json(settings, {"statusLine": {"command": command}})
            installer.install(provider)
            output = self.invoke(provider, raw, "--chain-id", provider, script="statusline")
            self.assertEqual(output, raw)

    @unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Needs Git Bash on Windows")
    def test_claude_chain_uses_bash_syntax_on_windows(self):
        settings = installer.config_paths("claude")[1]
        store.atomic_json(settings, {"statusLine": {"command": "X=ok; printf '%s' \"$X\" | tr a-z A-Z"}})
        installer.install("claude")
        output = self.invoke("claude", b"{}", "--chain-id", "claude", script="statusline")
        self.assertEqual(output, b"OK")
