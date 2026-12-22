import http.client
import json
import threading
from unittest.mock import patch

from glancery import server
from support import LocalCase


class Routes(LocalCase):
    def setUp(self):
        super().setUp()
        self.server = server.create_server(0)
        self.host = f"127.0.0.1:{self.server.server_port}"
        thread = threading.Thread(target=self.server.serve_forever, args=(.01,))
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.headers = {"Origin": "http://" + self.host, "X-Glancery-Token": self.server.token,
                        "Content-Type": "application/json"}

    def call(self, path, method="GET", body=None, **headers):
        conn = http.client.HTTPConnection(self.host, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def post(self, body='{"provider":"all"}', **overrides):
        return self.call("/api/refresh-quota", "POST", body, **{**self.headers, **overrides})[0]

    def test_fixed_routes(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.call("/", Host="example.invalid")[0], 403)
        for path in ("/", "/?mode=compact"):
            status, page = self.call(path)
            self.assertEqual(status, 200)
            self.assertIn(self.server.token.encode(), page)
        self.assertEqual(self.call("/?mode=other")[0], 404)
        for path in ("/assets/app.js", "/assets/app.css"):
            self.assertEqual(self.call(path)[0], 200)
        for path in ("/logs", "/assets/", "/assets/../store.py", "/api/refresh-quota"):
            self.assertEqual(self.call(path)[0], 404)

    def test_passive_only(self):
        with patch("subprocess.Popen", side_effect=AssertionError):
            status, body = self.call("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(set(json.loads(body)), {"server_time", "cards", "quotas", "cooldowns", "coverage_notes"})

    def test_origin_and_token(self):
        with patch.object(server, "refresh_quota", side_effect=AssertionError):
            self.assertEqual(self.post(Host="invalid"), 403)
            self.assertEqual(self.post(Origin="https://example.invalid"), 403)
            self.assertEqual(self.post(**{"X-Glancery-Token": "bad"}), 403)
            self.assertEqual(self.call("/api/refresh-quota", "POST", "{}")[0], 403)
            self.assertEqual(self.post("x" * 4097), 413)
            for bad in ["[]", "{", '{"provider":"other"}', '{"provider":"all","extra":1}']:
                self.assertEqual(self.post(bad), 400)

    def test_authorized_refresh(self):
        with patch.object(server, "refresh_quota", return_value={}) as refresh:
            self.assertEqual(self.post(), 200)
            self.assertEqual([c.args[0] for c in refresh.call_args_list], ["claude", "codex", "antigravity"])
