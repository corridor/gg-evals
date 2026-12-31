"""A grader or customer whose server on this computer stops, starts again or is slow while a run goes on."""

import importlib
import json
import socket
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.resources import files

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
from gg_eval.agents import AgentError
from gg_eval.cli import app
from gg_eval.first_tasks import FirstTasks

__all__ = ["started", "tasks_file"]
MODEL = "openai-api/my-box/llama"
TASKS = 12
OWN = {**run_module.TASKS}
# Where a test says so, all but the two that ask first have to be stopped.
BOT = """
import os, time
def answer(q):
    turn = 1
    while True:
        try:
            open(f"{turn}.asked", "x").close()
            break
        except OSError:
            turn += 1
    if os.environ.get("GETS_STUCK") and turn > 2:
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
                if server.http is None:
                    return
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
    assert time.monotonic() - began < 60 and len([*repo.glob("*.asked")]) < TASKS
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


def questions(**metadata) -> MemoryDataset:
    return MemoryDataset([Sample(input="Q", target="A", id=n, metadata=metadata) for n in (1, 2)])


def made_up(eval: str, monkeypatch, tasks_file) -> None:
    """Has an eval's own task run on tasks made up here."""
    if eval == "simpleqa_verified":
        monkeypatch.setattr("gg_eval.simpleqa_verified.simpleqa_verified_dataset", questions)
    elif eval == "deepsearchqa":
        made = questions(answer_type="Single Answer")
        monkeypatch.setattr("gg_eval.deepsearchqa.pinned_dataset", lambda *_args: made)
    elif eval == "browse_comp":
        published = importlib.import_module("inspect_evals.browse_comp.browse_comp")
        monkeypatch.setattr(published, "download", lambda *_args: None)
        monkeypatch.setattr(published, "load_csv_dataset", lambda *_args, **_more: questions())
    elif eval.startswith("tau2_"):
        published = importlib.import_module("inspect_evals.tau2.tau2")
        if eval == "tau2_telecom":
            # Which has ids of its own.
            split = files("inspect_evals.tau2") / "data" / "domains" / "telecom" / "split_tasks.json"
            [task, *_] = json.loads(tasks_file.read_text())
            tasks_file.write_text(json.dumps([task | {"id": json.loads(split.read_text("utf-8"))["base"][0]}]))
        monkeypatch.setattr(published, eval, partial(getattr(published, eval), tasks_file_override=str(tasks_file)))
    else:
        pytest.fail(f"Say here how {eval} runs on made-up tasks, to see that it ends when its model's server stops.")


ASK_A_MODEL = [eval for eval, runner in OWN.items() if runner.customer or not runner.tools]


@pytest.mark.parametrize("eval", ASK_A_MODEL)
def test_every_eval_ends_when_its_model_never_answers(repo, server, tasks_file, monkeypatch, eval):
    """With the eval's own task, as each can take its grader or customer in its own way."""
    monkeypatch.setattr(local_server, "GONE_AFTER_S", 0.3)
    monkeypatch.setitem(run_module.TASKS, eval, OWN[eval])
    made_up(eval, monkeypatch, tasks_file)
    server.does = lambda _count: server.stop()
    asks = ["--agent", "tools", "--user-model"] if OWN[eval].customer else ["--agent", "bot", "--grader"]
    ended = []
    ran = threading.Thread(target=lambda: ended.append(gg_eval("run", eval, *asks, MODEL, repo=repo)), daemon=True)
    ran.start()
    ran.join(240)
    assert ended, "It still waits"
    assert ended[0].exit_code == 1 and f"The server at {server.address} stopped, so {MODEL} can't" in words(ended[0])
    [log] = (repo / ".gg-eval" / "logs").glob("*.eval")
    assert "hunter2pass" not in read_eval_log(str(log)).model_dump_json() + ended[0].output
    # Inspect's log has no results when nothing was graded.
    assert json.loads(gg_eval("results", "--json", repo=repo).stdout) == []


def test_nothing_goes_on_being_graded_once_the_run_has_ended(server, monkeypatch):
    """Inspect ends no task that is being graded."""
    over = threading.Event()
    server.does = lambda _count: over.wait(60)
    first = FirstTasks("bot")
    model = run_module._until_it_stops(MODEL, "grade", first)
    assert isinstance(model, local_server.Watched)

    async def grading() -> None:
        with pytest.raises(AgentError, match="The server stopped"):
            await model.generate("Q")

    async def both() -> None:
        with anyio.fail_after(20):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(grading)
                while not server.asked:
                    await anyio.sleep(0.01)
                with pytest.raises(AgentError):
                    first.end("The server stopped")

    try:
        anyio.run(both)
    finally:
        over.set()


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
            model = local_server.Watched(
                get_model(MODEL, base_url="http://127.0.0.1:1/v1", memoize=False), gone, anyio.Event()
            )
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
    # Windows takes about 2 seconds to refuse, for each of the two addresses of localhost.
    assert local_server._refuses(url) and local_server._refuses(url.replace("127.0.0.1", "localhost"))


def test_only_a_model_on_this_computer_is_watched(monkeypatch):
    monkeypatch.setenv("MY_BOX_API_KEY", "none")
    for url, here in [("http://localhost:1/v1", True), ("https://models.example.com/v1", False)]:
        monkeypatch.setenv("MY_BOX_BASE_URL", url)
        model = run_module._until_it_stops(MODEL, "grade", FirstTasks("bot"))
        assert isinstance(model, local_server.Watched) if here else model == MODEL


@pytest.mark.parametrize("provider", ["openai", "anthropic", "ollama", "openai-api/acme"])
def test_a_server_is_watched_however_its_address_is_given(monkeypatch, provider):
    name = provider.rpartition("/")[2].upper()
    monkeypatch.setenv(f"{name}_API_KEY", "none")
    monkeypatch.setenv(f"{name}_BASE_URL", "http://127.0.0.1:1234/v1")
    model = run_module._until_it_stops(f"{provider}/llama", "grade", FirstTasks("bot"))
    assert isinstance(model, local_server.Watched) and models.where(model.url) == "127.0.0.1:1234"


def test_a_model_that_inspect_loads_itself_isnt_loaded_twice(monkeypatch):
    monkeypatch.setattr(run_module, "get_model", lambda *_args, **_more: pytest.fail("It was loaded"))
    assert run_module._until_it_stops("hf/org/llama", "grade", FirstTasks("bot")) == "hf/org/llama"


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
