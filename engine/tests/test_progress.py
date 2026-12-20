"""What `run --progress` says while a run goes on."""

import json
import subprocess
import sys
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
def mixed(gg_login):
    """A grader that finds two answers right, one wrong and one not attempted, and fails on one."""
    failed = {"error": "failed", "message": "Usage limit reached"}
    grades = {"What is 2 plus": "B", "What is 3 plus": "C", "What is 4 plus": failed}
    gg_login.answer = lambda spec: next((grade for q, grade in grades.items() if q in spec["prompt"]), "A")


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
    assert last == {"event": "result", **json.loads(alone.stdout), "when": last["when"], "log": last["log"]}


def test_the_tasks_to_run_are_those_of_the_limit(repo, gg_login):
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
    *said, failed = result.stderr.splitlines()
    assert [line.split(" done: ")[0] for line in said] == [f"{n} of 5" for n in range(1, 6)]
    assert said[-1] == "5 of 5 done: 2 correct, 1 wrong, 1 not attempted, 1 failed"
    assert [failed] == alone.stderr.splitlines()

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


def test_a_task_with_no_grade_and_no_error_is_done_and_not_counted(repo, gg_login, monkeypatch):
    add = run_module._Tally.add

    def no_grade_for_one(self, s, customer):
        if s.id != 3:
            add(self, s, customer)

    monkeypatch.setattr(run_module._Tally, "add", no_grade_for_one)
    told = []
    run(repo, told.append)
    assert told[-1] == {
        "event": "task",
        "done": 5,
        "tasks": 5,
        "correct": 4,
        "incorrect": 0,
        "not_attempted": 0,
        "errors": 0,
    }


def test_one_runs_progress_says_nothing_of_another(repo, mixed):
    first = events(gg_eval(repo, "--json", "--progress", "--limit", "2").stdout)
    assert run_module._watched is None
    # A run without --progress, after one with it, in the same Python.
    assert gg_eval(repo, "--json").stdout.count("\n") == 1
    assert gg_eval(repo).stderr.count("\n") == 1
    second = events(gg_eval(repo, "--json", "--progress").stdout)
    assert [event["event"] for event in first] == ["start", "task", "task", "result"]
    assert [event.get("done") for event in second] == [None, 1, 2, 3, 4, 5, None]
    assert second[-2] == {"event": "task", "done": 5, "tasks": 5, **MIXED}


def test_no_run_is_watched_once_it_has_failed(repo, gg_login, monkeypatch):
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
    return [sys.executable, "-c", FRESH, "run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo), *args]


def test_inspect_says_nothing_of_its_own_in_a_python_that_has_just_started(repo, gg_login):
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


def test_a_closed_standard_output_doesnt_change_the_run(repo, gg_login):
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
