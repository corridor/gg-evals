"""A grader or customer whose server on this computer stops, starts again or is slow while a run goes on."""

import json
import socket
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

import anyio
import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.log import read_eval_log
from inspect_ai.model import get_model
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from test_tau2 import ADDER, GRAPH, started, tasks_file
from typer.testing import CliRunner

from gg_eval import local_server, models
from gg_eval import run as run_module
from gg_eval.cli import app
from gg_eval.first_tasks import FirstTasks

__all__ = ["started", "tasks_file"]
MODEL = "openai-api/my-box/llama"
TASKS = 12
# Has to be stopped from the fourth task on, where a test says so.
BOT = """
import os, pathlib, time
def answer(q):
    pathlib.Path(f"{os.getpid()}.asked").touch()
    if os.environ.get("GETS_STUCK") and len([*pathlib.Path().glob("*.asked")]) > 3:
        time.sleep(300)
    return "A"
"""


class Server:
    """Answers one question at a time, as the simplest servers of models do."""

    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.does: Callable[[int], None] = lambda _count: None
        """What happens once it has been asked this many questions, before it answers."""
        self.http: HTTPServer | None = None
        self.port = 0

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    def start(self) -> None:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                asked = json.loads(self.rfile.read(int(self.headers["content-length"])))
                server.asked.append(asked)
                server.does(len(server.asked))
                message = {
                    "role": "assistant",
                    "content": "A" if len(asked["messages"]) == 1 else "Please add 2 and 3.",
                }
                said = {
                    **{"id": "1", "object": "chat.completion", "created": 1, "model": "llama"},
                    "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(said).encode())

        self.http = HTTPServer(("127.0.0.1", self.port), Handler)
        self.port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def stop(self) -> None:
        if self.http:
            http, self.http = self.http, None
            # Not from the thread that serves, which it waits for.
            threading.Thread(target=lambda: (http.shutdown(), http.server_close()), daemon=True).start()


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("MY_BOX_API_KEY", "made-up-key-0123456789")
    fake = Server()
    fake.start()
    # As someone's own variable can have it. One that is given to gg-eval alone can't.
    monkeypatch.setenv("MY_BOX_BASE_URL", f"http://ann:hunter2pass@{fake.address}/v1")
    yield fake
    fake.stop()


@pytest.fixture
def repo(tmp_path, monkeypatch, server, clis):
    def small(_grader: str) -> Task:
        samples = [Sample(input="Q", target="A", id=n + 1) for n in range(TASKS)]
        return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    (tmp_path / "bot.py").write_text(BOT)
    (tmp_path / "adder.py").write_text(ADDER, encoding="utf-8")
    (tmp_path / "graph.py").write_text(GRAPH, encoding="utf-8")
    python = f"python: '{sys.executable}'"
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", {python}}}
  - {{name: tools, type: langgraph, graph: "graph.py:idle", with_tools: "graph.py:with_tools", {python}}}
""")
    return tmp_path


def gg_eval(command, *args, repo):
    return CliRunner().invoke(app, [command, *args, "--repo", str(repo)])


def graded(repo, *args):
    return gg_eval("run", "simpleqa_verified", "--agent", "bot", "--grader", MODEL, "--full", *args, repo=repo)


def words(ran) -> str:
    return " ".join(ran.output.split())


def test_a_run_ends_without_a_score_once_its_graders_server_has_stopped(repo, server, monkeypatch):
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 0.3)
    server.does = lambda count: server.stop() if count == 2 else None
    monkeypatch.setenv("GETS_STUCK", "1")
    began = time.monotonic()
    ran = graded(repo)
    assert ran.exit_code == 1
    # Without waiting for the agents that are at work, or starting them for the tasks left.
    assert time.monotonic() - began < 120 and len([*repo.glob("*.asked")]) < TASKS
    assert words(ran).endswith(
        f"The server at {server.address} stopped, so {MODEL} can't grade and the run has no score. Start the server, "
        "then run again."
    )
    assert "agent" not in ran.output and "correct" not in ran.output
    # Not later from its log either.
    assert json.loads(gg_eval("results", "--json", repo=repo).stdout) == []
    [log] = (repo / ".gg-eval" / "logs").glob("*.eval")
    kept = read_eval_log(str(log)).model_dump_json()
    assert f"The server at {server.address} stopped" in kept
    assert "hunter2pass" not in kept + ran.output


def test_a_run_ends_without_a_score_once_its_customers_server_has_stopped(repo, server, tasks_file, monkeypatch):
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 0.3)
    server.does = lambda count: server.stop() if count == 2 else None
    ran = gg_eval("run", "tau2_airline", "--agent", "tools", "--user-model", MODEL, repo=repo)
    assert ran.exit_code == 1 and words(ran).endswith(
        f"The server at {server.address} stopped, so {MODEL} can't play the customer and the run has no score. Start "
        "the server, then run again."
    )
    # As the eval has it asked.
    assert {asked["temperature"] for asked in server.asked} == {0}


def test_a_server_that_starts_again_grades_the_rest(repo, server, monkeypatch):
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 25)

    def restart(count: int) -> None:
        if count == 2:
            server.stop()
            threading.Timer(1, server.start).start()

    server.does = restart
    ran = graded(repo, "--json")
    assert ran.exit_code == 0, ran.output
    said = json.loads(ran.stdout)
    assert (said["graded"], said["errors"], said["paid_by"]["grader"]) == (TASKS, [], "local")


def test_a_server_that_is_slow_grades_too(repo, server, monkeypatch):
    """However many wait for it, and whatever fails meanwhile."""
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 0.3)
    server.does = lambda count: time.sleep(2) if count == 1 else None
    ran = graded(repo, "--json")
    assert ran.exit_code == 0 and json.loads(ran.stdout)["graded"] == TASKS


def test_only_a_server_that_refuses_the_whole_time_has_stopped(monkeypatch):
    monkeypatch.setenv("MY_BOX_API_KEY", "none")
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 0.3)
    looks = 0

    def stops(refuses: Callable[[int], bool], failures: int = 1) -> bool:
        def look(_url: str) -> bool:
            nonlocal looks
            looks += 1
            return refuses(looks)

        async def ended() -> bool:
            model = local_server.Watched(get_model(MODEL, base_url="http://127.0.0.1:1/v1", memoize=False), gone)
            with anyio.move_on_after(2) as waited:
                async with anyio.create_task_group() as both:
                    both.start_soon(model._until_gone)
                    await anyio.sleep(0.1)
                    model.failures += failures
            return not waited.cancelled_caught

        def gone(_where: str):
            raise AssertionError

        nonlocal looks
        looks = 0
        monkeypatch.setattr(local_server, "_refuses", look)
        return anyio.run(ended)

    assert stops(lambda _look: True)
    assert not stops(lambda look: look % 3 != 0) and looks == 3
    # It isn't looked at while nothing has failed, as each look takes a place in its line.
    assert not stops(lambda _look: True, failures=0) and looks == 0


def test_a_refusal_is_told_from_a_server_that_is_there():
    with socket.create_server(("127.0.0.1", 0)) as there:
        url = f"http://ann:pass@127.0.0.1:{there.getsockname()[1]}/v1"
        assert not local_server._refuses(url)
    assert local_server._refuses(url)


def test_only_a_model_on_this_computer_is_watched(monkeypatch):
    monkeypatch.setenv("MY_BOX_API_KEY", "none")
    for url, here in [("http://localhost:1/v1", True), ("https://models.example.com/v1", False)]:
        monkeypatch.setenv("MY_BOX_BASE_URL", url)
        model = run_module._until_it_stops(MODEL, "grade", FirstTasks("bot"))
        assert isinstance(model, local_server.Watched) if here else model == MODEL


def test_an_address_is_shown_without_its_sign_in():
    for url, shown in [
        *[("http://ann:pass@127.0.0.1:8000/v1?key=x", "127.0.0.1:8000"), ("https://ann@example.com/v1", "example.com")],
        *[("http://ann:p@ss@[::1]:8000/v1", "[::1]:8000"), ("ann:pass@example.com:80/v1", "example.com:80")],
        ("http://ann:pass@example.com:port/v1", "its address"),
    ]:
        assert models.where(url) == shown


def test_a_server_that_isnt_there_is_said_without_its_sign_in(repo, server):
    server.stop()
    time.sleep(0.5)
    ran = graded(repo)
    assert ran.exit_code == 1 and f"Nothing answers at {server.address}." in words(ran)
    assert "hunter2pass" not in ran.output
