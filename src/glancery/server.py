"""Loopback-only board with a fixed route table."""

import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .quota import cooldowns, read_quotas, refresh_quota
from .state import get_cards
from .store import iso, prune

ASSETS = Path(__file__).with_name("assets")
NOTES = [
    "Passive by default. Glancery never reads credentials or contacts provider APIs.",
    "Antigravity IDE hooks show session starts and stops. CLI statusLine adds activity and approvals.",
]


def current_state(days=2):
    return {"server_time": iso(time.time()), "cards": get_cards(days),
            "quotas": read_quotas(), "cooldowns": cooldowns(), "coverage_notes": NOTES}


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def reply(self, code, content=b"", mime="application/json"):
        if not isinstance(content, bytes):
            content = json.dumps(content, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)
        # A close with unread POST bytes can reset the TCP connection on Windows.
        if code >= 400 and self.command == "POST" and not getattr(self, "consumed", False):
            length = self.headers.get("Content-Length", "")
            if length.isdecimal() and len(length) < 9:
                self.connection.settimeout(0.2)
                try:
                    self.rfile.read(min(int(length), 8192))
                except OSError:
                    pass

    def valid_host(self):
        port = self.server.server_port
        return self.headers.get_all("Host") in ([f"127.0.0.1:{port}"], [f"localhost:{port}"])

    def unsupported(self):
        self.reply(404 if self.valid_host() else 403)

    do_HEAD = do_PUT = do_DELETE = do_OPTIONS = do_PATCH = unsupported

    def do_GET(self):
        if not self.valid_host():
            return self.reply(403)
        if self.path in ("/", "/?mode=compact"):
            html = (ASSETS / "index.html").read_bytes()
            return self.reply(200, html.replace(b"__TOKEN__", self.server.token.encode()), "text/html")
        if self.path in ("/assets/app.css", "/assets/app.js"):
            mime = "text/css" if self.path.endswith(".css") else "text/javascript"
            return self.reply(200, (ASSETS / self.path[8:]).read_bytes(), mime)
        if self.path == "/api/state":
            return self.reply(200, current_state(self.server.days))
        self.reply(404)

    def do_POST(self):
        if not self.valid_host():
            return self.reply(403)
        if self.path != "/api/refresh-quota":
            return self.reply(404)
        token = self.headers.get_all("X-Glancery-Token") or []
        if (self.headers.get_all("Origin") != ["http://" + self.headers["Host"]]
                or len(token) != 1 or not secrets.compare_digest(token[0].encode(), self.server.token.encode())):
            return self.reply(403)
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or not lengths[0].isdecimal() or "Transfer-Encoding" in self.headers:
            return self.reply(400)
        if len(lengths[0]) > 8 or int(lengths[0]) > 4096:
            return self.reply(413)
        if self.headers.get_content_type() != "application/json":
            return self.reply(400)
        try:
            self.consumed = True
            body = json.loads(self.rfile.read(int(lengths[0])))
            if not isinstance(body, dict) or set(body) != {"provider"}:
                return self.reply(400)
            provider = body["provider"]
        except (ValueError, RecursionError):
            return self.reply(400)
        if provider not in ("all", "claude", "codex", "antigravity"):
            return self.reply(400)
        names = ("claude", "codex", "antigravity") if provider == "all" else (provider,)
        self.reply(200, {name: refresh_quota(name, self.server.cooldown) for name in names})


def create_server(port=8765, days=2, cooldown=300):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.token = secrets.token_hex(32)
    server.days = days
    server.cooldown = max(300, cooldown)
    return server


def serve(port=8765, days=2, retention_days=7, cooldown=300):
    prune(retention_days)
    with create_server(port, days, cooldown) as server:
        print(f"Glancery at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
