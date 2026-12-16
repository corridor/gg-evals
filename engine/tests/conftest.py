import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeGgLogin:
    """Speaks gg-login's HTTP API. `answer` takes a run's spec and returns Claude Code's answer, or an exit error."""

    def __init__(self) -> None:
        self.runs: list[dict] = []
        self.busy = 0
        self.claude_found = True
        self.answer = lambda spec: "A"


@pytest.fixture
def gg_login(monkeypatch):
    fake = FakeGgLogin()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send(self, status: int, *messages: dict) -> None:
            self.send_response(status)
            self.end_headers()
            for message in messages:
                self.wfile.write(json.dumps(message).encode() + b"\n")

        def do_GET(self):
            self._send(200, {"ok": True, "name": "gg-login", "clis": {"claude": {"found": fake.claude_found}}})

        def do_POST(self):
            spec = json.loads(self.rfile.read(int(self.headers["content-length"])))
            if "x-gg-login-client" not in self.headers:
                return self._send(403, {"error": "not_allowed"})
            if fake.busy:
                fake.busy -= 1
                return self._send(429, {"error": "busy"})
            fake.runs.append(spec)
            answer = fake.answer(spec)
            if isinstance(answer, dict):
                return self._send(200, {"type": "exit", **answer})
            usage = {"input_tokens": 3, "output_tokens": 2, "cache_read_input_tokens": 10}
            result = {"type": "result", "is_error": False, "result": answer, "usage": usage}
            lines = [{"type": "system", "subtype": "init"}, result]
            self._send(200, *({"type": "line", "line": json.dumps(x)} for x in lines), {"type": "exit", "error": None})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GG_LOGIN_PORT", str(server.server_port))
    monkeypatch.setattr("gg_eval.gg_login.BUSY_WAIT_S", 0.01)
    yield fake
    server.shutdown()
    server.server_close()
