import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeGgLogin:
    """Speaks gg-login's HTTP API. `answer` takes a run's spec and returns the CLI's answer, or an exit error."""

    def __init__(self) -> None:
        self.runs: list[dict] = []
        self.busy = 0
        self.clis = ["claude"]
        self.answer = lambda spec: "A"
        # Claude Code's lines before its result, as stream-json gives them: its messages and tool calls.
        self.steps = lambda spec: []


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
            self._send(
                200,
                {"ok": True, "name": "gg-login", "clis": {x: {"found": x in fake.clis} for x in ("claude", "codex")}},
            )

        def do_POST(self):
            spec = json.loads(self.rfile.read(int(self.headers["content-length"])))
            if "x-gg-login-client" not in self.headers:
                return self._send(403, {"error": "not_allowed"})
            if fake.busy:
                fake.busy -= 1
                return self._send(429, {"error": "busy"})
            fake.runs.append(spec)
            answer = fake.answer(spec)
            # Where gg-login runs it, and how the CLI is set up, which only its first line says.
            init = {
                "type": "system",
                "subtype": "init",
                "cwd": f"/tmp/gg-login/{spec['workspace']}",
                "apiKeySource": "x",
            }
            steps = [init, *fake.steps(spec)] if spec["cli"] == "claude" else []
            if isinstance(answer, dict):
                return self._send(
                    200, *({"type": "line", "line": json.dumps(x)} for x in steps), {"type": "exit", **answer}
                )
            # Both report 15 tokens, 10 of them cached, each in its own way.
            if spec["cli"] == "claude":
                usage = {"input_tokens": 3, "output_tokens": 2, "cache_read_input_tokens": 10}
                result = {"type": "result", "is_error": False, "result": answer, "usage": usage, "total_cost_usd": 0.01}
                lines = [*steps, result]
            else:
                usage = {
                    "input_tokens": 13,
                    "cached_input_tokens": 10,
                    "output_tokens": 2,
                    "reasoning_output_tokens": 1,
                }
                messages = [{"type": "agent_message", "text": text} for text in ("Let me see.", answer)]
                lines = [{"type": "thread.started"}, *({"type": "item.completed", "item": m} for m in messages)]
                lines.append({"type": "turn.completed", "usage": usage})
            self._send(200, *({"type": "line", "line": json.dumps(x)} for x in lines), {"type": "exit", "error": None})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GG_LOGIN_PORT", str(server.server_port))
    monkeypatch.setattr("gg_eval.gg_login.BUSY_WAIT_S", 0.01)
    yield fake
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def own_cache(monkeypatch, tmp_path_factory):
    """Keeps what gg-eval remembers between runs out of the real user's folder."""
    folder = tmp_path_factory.mktemp("cache")
    monkeypatch.setenv("XDG_CACHE_HOME", str(folder))
    return folder


def assert_tasks_add_up(result) -> None:
    """A run's tasks are each there once, and their outcomes come to its scores and errors."""
    from collections import Counter

    assert result.tasks is not None
    outcomes = Counter(task["outcome"] for task in result.tasks)
    assert outcomes["correct"] == result.correct
    assert outcomes["incorrect"] == result.incorrect
    assert outcomes["not_attempted"] == (result.not_attempted or 0)
    assert outcomes["error"] == len(result.errors)
    assert set(outcomes) <= {"correct", "incorrect", "not_attempted", "error", "not_graded"}
    assert len({(task["id"], task.get("epoch")) for task in result.tasks}) == len(result.tasks)
    assert all(isinstance(task["id"], str) for task in result.tasks)
    # Each says its epoch, or none does.
    assert len({"epoch" in task for task in result.tasks}) <= 1


@pytest.fixture(autouse=True)
def tasks_add_up(monkeypatch):
    """Checks every result that a test's runs and logs make, whatever the test itself checks."""
    from gg_eval import run as run_module

    made = []
    result = run_module._result

    def kept(*args, **kwargs):
        made.append(result(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(run_module, "_result", kept)
    yield made
    for each in made:
        assert_tasks_add_up(each)
