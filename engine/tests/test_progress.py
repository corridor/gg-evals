"""What `run --progress` says while a run goes on."""

import asyncio
import json
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import run as run_module
from gg_eval.cli import app


# Made up for these tests: the eval's own questions must not be in this repository.
def small_eval(_grader: str) -> Task:
    samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 6)]
    return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())


@pytest.fixture(autouse=True)
def use_small_eval(monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    n = int(q.split()[2])\n    return str(n + n)\n")
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
""")
    return tmp_path


@pytest.fixture
def mixed(clis):
    """A grader that finds two answers right, one wrong and one not attempted, and fails on one."""
    failed = {"error": "Usage limit reached"}
    grades = {"What is 2 plus": "B", "What is 3 plus": "C", "What is 4 plus": failed}
    clis.answer = lambda spec: next((grade for q, grade in grades.items() if q in spec["prompt"]), "A")


MIXED = {"correct": 2, "incorrect": 1, "not_attempted": 1, "errors": 1}


def gg_eval(repo, *args):
    return CliRunner().invoke(app, ["run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo), *args])


def events(stdout: str) -> list[dict]:
    return [json.loads(line) for line in stdout.splitlines()]


def test_each_event_is_a_line_of_json(repo, mixed):
    result = gg_eval(repo, "--json", "--progress")
    assert result.exit_code == 0, result.output
    assert result.stdout.isascii()
    start, *tasks, last = events(result.stdout)
    assert start == {"event": "start", "eval": "simpleqa_verified", "agent": "bot", "tasks": 5}
    assert [task["done"] for task in tasks] == [1, 2, 3, 4, 5]
    for task in tasks:
        assert list(task) == ["event", "done", "tasks", "correct", "incorrect", "not_attempted", "errors"]
        assert task["event"] == "task" and task["tasks"] == 5
        # Each of these tasks was graded or failed, so the counts so far come to the tasks so far.
        assert task["correct"] + task["incorrect"] + task["not_attempted"] + task["errors"] == task["done"]
    assert tasks[-1] == {"event": "task", "done": 5, "tasks": 5, **MIXED}
    # The last task's counts are the result's.
    assert last["scores"] == {grade: MIXED[grade] for grade in ("correct", "incorrect", "not_attempted")}
    assert len(last["errors"]) == MIXED["errors"]

    # The result is what `run --json` prints without --progress, and says that it is the result.
    alone = gg_eval(repo, "--json")
    assert alone.stdout.count("\n") == 1
    assert list(last) == ["event", *json.loads(alone.stdout)]
    its_own = {name: last[name] for name in ("when", "seconds", "log")}
    assert last == {"event": "result", **json.loads(alone.stdout), **its_own}


GRAPH = """
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.graph import START, MessagesState, StateGraph

def reply(state):
    said = {"model_name": "gpt-4.1"} if SAYS in state["messages"][-1].text else {}
    message = AIMessage("4", response_metadata=said)
    return {"messages": [GenericFakeChatModel(messages=iter([message])).invoke(state["messages"])]}

graph = StateGraph(MessagesState).add_node(reply).add_edge(START, "reply").compile()
"""


# The last says it for one of the five tasks, which isn't all that the run used.
@pytest.mark.parametrize(("says", "names"), [("What", ["gpt-4.1"]), ("never", None), ("What is 1", None)])
def test_the_models_an_agent_says_it_called_are_in_the_progress_and_the_result(repo, clis, says, names):
    (repo / "graph.py").write_text(f"SAYS = {says!r}\n{GRAPH}")
    agent = f"{{name: bot, type: langgraph, graph: 'graph.py:graph', python: '{sys.executable}'}}"
    (repo / "gg-eval.yaml").write_text(f"agents:\n  - {agent}\n")
    ran = gg_eval(repo, "--json", "--progress")
    assert ran.exit_code == 0, ran.output
    _, *tasks, result = events(ran.stdout)
    assert (result["agent_model"], result["agent_models"]) == (None, names)
    assert tasks[-1].get("agent_models") == names
    # The same when it is read again.
    listed = CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"])
    assert json.loads(listed.stdout)[0]["agent_models"] == names


def test_the_tasks_to_run_are_those_of_the_limit(repo, clis):
    start, *tasks, _ = events(gg_eval(repo, "--json", "--progress", "--limit", "2").stdout)
    assert start["tasks"] == 2
    assert tasks == [
        {"event": "task", "done": n, "tasks": 2, "correct": n, "incorrect": 0, "not_attempted": 0, "errors": 0}
        for n in (1, 2)
    ]


def test_plain_progress_is_a_line_for_each_task_on_standard_error(repo, mixed):
    result = gg_eval(repo, "--progress")
    alone = gg_eval(repo)
    assert result.exit_code == alone.exit_code == 1
    said, failed = result.stderr.splitlines()[:5], result.stderr.splitlines()[5:]
    assert [line.split(" done: ")[0] for line in said] == [f"{n} of 5" for n in range(1, 6)]
    assert said[-1] == "5 of 5 done: 2 correct, 1 wrong, 1 not attempted, 1 failed"
    assert failed == alone.stderr.splitlines()

    def but_the_log(stdout: str) -> list[str]:
        return [line for line in stdout.splitlines() if not line.startswith("Log: ")]

    # Standard output is what it is without --progress.
    assert but_the_log(result.stdout) == but_the_log(alone.stdout)
    assert "2 of 4 correct, 1 wrong, 1 not attempted" in result.stdout


def test_an_error_is_plain_text_with_no_result(repo):
    result = gg_eval(repo, "--agent", "nobody", "--json", "--progress")
    assert result.exit_code == 1 and result.stdout == "" and "nobody" in result.stderr


def run(repo: Path, progress) -> run_module.Result:
    return run_module.run("simpleqa_verified", "bot", repo=repo, grader=None, limit=5, progress=progress)


def counts(result: run_module.Result) -> dict:
    scores = result.as_json()["scores"]
    return {**scores, "errors": len(result.errors)}


def test_a_reader_that_has_gone_doesnt_change_the_run(repo, mixed):
    told = []

    def gone(event: dict) -> None:
        told.append(event)
        raise BrokenPipeError

    result = run(repo, gone)
    # Told once, and no more after that.
    assert [event["event"] for event in told] == ["start"]
    assert counts(result) == MIXED
    assert run_module.results(repo) == [result]


def test_a_failure_while_counting_doesnt_change_the_run(repo, mixed, monkeypatch):
    def fails(self, data):
        raise RuntimeError("made up")

    monkeypatch.setattr(run_module._Watch, "ended", fails)
    told = []
    result = run(repo, told.append)
    assert [event["event"] for event in told] == ["start"]
    assert counts(result) == MIXED


def test_a_task_with_no_grade_and_no_error_is_done_and_not_counted(repo, clis, monkeypatch):
    add = run_module._Tally.add

    def no_grade_for_one(self, s, customer):
        add(self, s.model_copy(update={"scores": None}) if s.id == 3 else s, customer)

    monkeypatch.setattr(run_module._Tally, "add", no_grade_for_one)
    told = []
    result = run(repo, told.append)
    assert [task["outcome"] for task in result.tasks or [] if task["id"] == "3"] == ["not_graded"]
    assert told[-1] == {
        "event": "task",
        "done": 5,
        "tasks": 5,
        "correct": 4,
        "incorrect": 0,
        "not_attempted": 0,
        "errors": 0,
    }


def test_a_task_that_inspect_runs_again_is_counted_once(repo, monkeypatch):
    """Inspect can put a task that failed back in its queue, and the log then keeps only the last time it ran."""
    # Inspect's own, and private: the first is what `inspect ctl sample requeue` calls.
    from inspect_ai._control.requeue import requeue_sample
    from inspect_ai.log._samples import sample_active
    from inspect_ai.model import Model, ModelOutput

    failed_once = False

    async def grade(self, *args, **kwargs) -> ModelOutput:
        nonlocal failed_once
        active = sample_active()
        assert active and active.eval_id
        if active.sample.id == 1 and not failed_once:
            failed_once = True
            raise RuntimeError("made up")
        if active.sample.id == 2:
            # Kept going until the first task has failed and is to run again, since a run with nothing left ends.
            for _ in range(200):
                again = await requeue_sample(active.eval_id, "1", 1)
                if again and again.get("changed"):
                    break
                await asyncio.sleep(0.05)
        return ModelOutput.from_content("made-up", "A")

    monkeypatch.setattr(Model, "generate", grade)
    result = gg_eval(repo, "--grader", "mockllm/model", "--json", "--progress")
    assert result.exit_code == 0, result.output
    _, *tasks, last = events(result.stdout)
    # Six endings for five tasks: the one that failed is in the counts until it ends again.
    done = [task["done"] for task in tasks]
    assert len(done) == 6 and done == sorted(done) and set(done) == {1, 2, 3, 4, 5}
    assert any(task["errors"] == 1 for task in tasks)
    assert tasks[-1] == {"event": "task", "done": 5, "tasks": 5, "correct": 5, "incorrect": 0, "not_attempted": 0} | {
        "errors": 0
    }
    assert (last["scores"]["correct"], last["graded"], last["errors"]) == (5, 5, [])
    # Once, as it last ended.
    assert sorted((task["id"], task["outcome"]) for task in last["tasks"]) == [(str(n), "correct") for n in range(1, 6)]


def test_a_task_that_a_dataset_adds_in_another_epoch_says_which(repo, monkeypatch):
    """A dataset that adds tasks as it goes can add one in an epoch of its own, though the run has only one."""
    from inspect_ai import SampleSource, enqueue_sample
    from inspect_ai.log._samples import sample_active
    from inspect_ai.model import Model, ModelOutput

    def adds_an_epoch(_grader: str) -> Task:
        return Task(dataset=SampleSource.from_samples(list(small_eval("").dataset)), scorer=simpleqa_scorer())

    async def grade(self, *args, **kwargs) -> ModelOutput:
        active = sample_active()
        assert active
        if active.sample.id == 1 and active.epoch == 1:
            enqueue_sample(small_eval("").dataset[0], epoch=2)
        return ModelOutput.from_content("made-up", "B" if active.epoch == 2 else "A")

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=adds_an_epoch)
    )
    monkeypatch.setattr(Model, "generate", grade)
    result = gg_eval(repo, "--grader", "mockllm/model", "--json")
    assert result.exit_code == 0, result.output
    run = json.loads(result.stdout)
    assert run["scores"] == {"correct": 5, "incorrect": 1, "not_attempted": 0}
    assert [task for task in run["tasks"] if task["id"] == "1"] == [
        {"id": "1", "outcome": "correct", "epoch": 1},
        {"id": "1", "outcome": "incorrect", "epoch": 2},
    ]
    assert run_module.results(repo)[0].as_json() == run


def test_one_runs_progress_says_nothing_of_another(repo, mixed):
    first = events(gg_eval(repo, "--json", "--progress", "--limit", "2").stdout)
    assert run_module._watched is None
    # A run without --progress, after one with it, in the same Python.
    assert gg_eval(repo, "--json").stdout.count("\n") == 1
    assert gg_eval(repo).stderr.startswith("1 task failed and was not graded.\n")
    second = events(gg_eval(repo, "--json", "--progress").stdout)
    assert [event["event"] for event in first] == ["start", "task", "task", "result"]
    assert [event.get("done") for event in second] == [None, 1, 2, 3, 4, 5, None]
    assert second[-2] == {"event": "task", "done": 5, "tasks": 5, **MIXED}


def test_no_run_is_watched_once_it_has_failed(repo, clis, monkeypatch):
    def fails(*args, **kwargs):
        assert run_module._watched is not None
        raise run_module.PrerequisiteError("made up")

    monkeypatch.setattr(run_module, "inspect_eval", fails)
    with pytest.raises(run_module.RunError):
        run(repo, lambda event: None)
    assert run_module._watched is None


# gg-eval in a Python of its own, as the desktop app starts it, with the made-up eval above.
FRESH = """
import sys
from dataclasses import replace

import test_progress
from gg_eval import run as run_module
from gg_eval.cli import app

runner = replace(run_module.TASKS["simpleqa_verified"], task=test_progress.small_eval)
run_module.TASKS["simpleqa_verified"] = runner
app(sys.argv[1:])
"""


def fresh(repo, *args) -> list[str]:
    return [
        sys.executable,
        "-c",
        FRESH,
        "run",
        "simpleqa_verified",
        "--agent",
        "bot",
        "--repo",
        str(repo),
        "--agree-folder",
        *args,
    ]


def test_inspect_says_nothing_of_its_own_in_a_python_that_has_just_started(repo, clis):
    """The first time Inspect starts in a Python, it prints a line about its hooks if any is registered by then."""

    def printed(*args) -> tuple[list[str], list[str]]:
        done = subprocess.run(
            fresh(repo, *args), cwd=Path(__file__).parent, capture_output=True, text=True, timeout=300
        )
        assert done.returncode == 0, done.stderr
        return [line for line in done.stdout.splitlines() if not line.startswith("Log: ")], done.stderr.splitlines()

    alone, nothing = printed()
    with_progress, said = printed("--progress")
    assert with_progress == alone and alone[0] == "5 of 5 correct, 0 wrong, 0 not attempted"
    assert nothing == []
    assert said == [f"{n} of 5 done: {n} correct, 0 wrong, 0 not attempted" for n in range(1, 6)]


def test_a_closed_standard_error_doesnt_change_how_the_run_ends(repo, clis):
    if sys.platform == "win32":
        pytest.skip("a closed pipe is another error on Windows")
    first, rest = threading.Lock(), threading.Event()

    def grade(spec: dict) -> str:
        # One answer is graded at once, and the others when the reader has gone.
        assert first.acquire(blocking=False) or rest.wait(60)
        return "A"

    clis.answer = grade
    command = fresh(repo, "--progress")
    with subprocess.Popen(command, cwd=Path(__file__).parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as going:
        assert going.stdout and going.stderr
        assert going.stderr.readline() == b"1 of 5 done: 1 correct, 0 wrong, 0 not attempted\n"
        going.stderr.close()
        rest.set()
        printed, _ = going.communicate(timeout=300)
    assert printed.startswith(b"5 of 5 correct, 0 wrong, 0 not attempted")
    # Python ends with 120 when it can't write what is left for standard error.
    assert going.returncode == 0


def test_a_closed_standard_output_doesnt_change_the_run(repo, clis):
    if sys.platform == "win32":
        pytest.skip("a closed pipe is another error on Windows")
    command = fresh(repo, "--json", "--progress")
    with subprocess.Popen(command, cwd=Path(__file__).parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as going:
        assert going.stdout
        going.stdout.close()
        _, errors = going.communicate(timeout=300)
    # As it ends without --progress, when the result can't be written.
    assert going.returncode == 1 and errors == b""
    [kept] = (repo / ".gg-eval/results").glob("*.json")
    result = json.loads(kept.read_text(encoding="utf-8"))
    assert result["scores"] == {"correct": 5, "incorrect": 0, "not_attempted": 0} and result["errors"] == []
    assert Path(result["log"]).is_file()
