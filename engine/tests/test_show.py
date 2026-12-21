import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.log import read_eval_log, write_eval_log
from inspect_ai.model import ChatMessageAssistant, ChatMessageTool, ChatMessageUser
from inspect_ai.tool import ToolCall, ToolCallError
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import run as run_module
from gg_eval import show as show_module
from gg_eval.cli import app


# Made up for these tests: the eval's own questions must not be in this repository.
def small_eval(_grader: str) -> Task:
    samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 4)]
    return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())


@pytest.fixture(autouse=True)
def use_small_eval(monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    n = int(q.split()[2])\n    return str(n + n)\n")
    (tmp_path / "broken.py").write_text("def answer(q):\n    raise RuntimeError('no key')\n")
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
  - {{name: broken, type: python, entry: "broken:answer", python: '{sys.executable}'}}
""")
    return tmp_path


def run(repo: Path, agent: str = "bot") -> str:
    """Runs the eval, and gives back the run's log as `results` lists it."""
    CliRunner().invoke(app, ["run", "simpleqa_verified", "--repo", str(repo), "--agent", agent])
    [log] = (repo / ".gg-eval/logs").glob("*.eval")
    return str(log)


def show(repo: Path, *args: str):
    return CliRunner().invoke(app, ["show", *args, "--repo", str(repo)])


def shown(repo: Path, *args: str) -> dict:
    result = show(repo, *args, "--json")
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_each_task_with_its_question_answer_and_grade(repo, gg_login):
    log = run(repo)
    found = shown(repo, log)
    assert (found["log"], found["eval"], found["agent"]) == (log, "simpleqa_verified", "bot")
    # In the order the run picked them in, as `results` lists them.
    assert [t["id"] for t in found["tasks"]] == ["2", "3", "1"]
    first = found["tasks"][2]
    assert first["outcome"] == "correct"
    assert first["input"] == {"text": "What is 1 plus 1?", "cut": False}
    assert first["answer"] == {"text": "2", "cut": False}
    assert first["target"] == {"text": "2", "cut": False}
    assert json.loads(first["score"]["value"]["text"]) == {"correct": 1.0, "incorrect": 0.0, "not_attempted": 0.0}
    assert first["score"]["answer"] == {"text": "2", "cut": False}
    # SimpleQA's scorer keeps only the grader's verdict, in the value.
    assert first["score"]["explanation"] is None
    assert first["error"] is None
    assert first["tokens"] == {"gg-login/claude-sonnet-5-5": 15}
    assert [(s["role"], s["text"]["text"]) for s in first["steps"]] == [
        ("user", "What is 1 plus 1?"),
        ("assistant", "2"),
    ]
    assert first["steps_cut"] is False
    assert first["left_out"] is False


def test_only_what_the_tasks_said_and_never_how_models_were_called(repo, gg_login):
    found = shown(repo, run(repo))
    assert set(found) == {"log", "eval", "agent", "tasks"}
    keys = {"id", "epoch", "outcome", "input", "answer", "target", "score", "error", "tokens", "steps", "steps_cut"}
    assert set(found["tasks"][0]) == keys | {"left_out"}
    # The grader's request, as it was sent to gg-login, stays in the log.
    assert "x-gg-login-client" not in json.dumps(found)
    assert "events" not in json.dumps(found)


def test_one_task_by_its_id_from_the_logs_name(repo, gg_login):
    log = Path(run(repo))
    found = shown(repo, log.name, "--task", "2")
    assert [(t["id"], t["epoch"], t["answer"]["text"]) for t in found["tasks"]] == [("2", 1, "4")]
    assert shown(repo, log.name, "--task", "2", "--epoch", "1")["tasks"][0]["id"] == "2"
    missing = show(repo, log.name, "--task", "9")
    assert missing.exit_code == 1
    assert "The run has no task 9." in missing.output
    assert "The run has no task 2 in epoch 2." in show(repo, log.name, "--task", "2", "--epoch", "2").output


def test_a_task_that_failed_says_why(repo, gg_login):
    found = shown(repo, run(repo, "broken"))
    first = found["tasks"][0]
    assert first["outcome"] == "error"
    assert "no key" in first["error"]["text"]
    assert first["answer"] is None
    assert first["score"] is None


def test_only_logs_of_this_repositorys_runs(repo, gg_login, tmp_path_factory):
    log = Path(run(repo))
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    copy = elsewhere / log.name
    copy.write_bytes(log.read_bytes())
    for given in (str(copy), f"../../../{elsewhere.name}/{log.name}", "../results", str(log.with_suffix(".txt"))):
        result = show(repo, given)
        assert result.exit_code == 1
        assert "isn't the log of a run in this repository." in result.output
    link = log.parent / "link.eval"
    link.symlink_to(copy)
    assert show(repo, link.name).exit_code == 1


def test_not_a_log(repo, gg_login):
    log = Path(run(repo))
    (log.parent / "junk.eval").write_bytes(b"not a zip")
    result = show(repo, "junk.eval")
    assert result.exit_code == 1
    assert "junk.eval can't be read as a log." in result.output


def steps_log(repo: Path, log: Path) -> Path:
    """The run's log with the first task's messages as an agent with tools would have them."""
    read = read_eval_log(str(log))
    assert read.samples
    long = "x" * (show_module.MOST_TEXT + 5)
    sample = next(x for x in read.samples if x.id == 1)
    sample.messages = [
        ChatMessageUser(content="What is 1 plus 1?"),
        ChatMessageAssistant(
            content="Let me add.",
            tool_calls=[ToolCall(id="c1", function="calculate", arguments={"expression": "1 + 1"})],
        ),
        ChatMessageTool(content="2", tool_call_id="c1", function="calculate"),
        ChatMessageTool(
            content="", tool_call_id="c2", function="lookup", error=ToolCallError("unknown", "No such thing")
        ),
        ChatMessageAssistant(content=long),
    ]
    scores = sample.scores
    assert scores
    next(iter(scores.values())).explanation = "The answer matches."
    made = log.with_name("with-steps.eval")
    write_eval_log(read, str(made))
    return made


def test_the_steps_with_tool_calls_and_long_text_cut(repo, gg_login):
    made = steps_log(repo, Path(run(repo)))
    task = shown(repo, made.name, "--task", "1")["tasks"][0]
    assert task["score"]["explanation"] == {"text": "The answer matches.", "cut": False}
    steps = task["steps"]
    assert steps[1]["tool_calls"] == [
        {"name": "calculate", "arguments": {"text": '{"expression": "1 + 1"}', "cut": False}}
    ]
    assert (steps[2]["role"], steps[2]["tool"], steps[2]["text"]["text"], steps[2]["error"]) == (
        "tool",
        "calculate",
        "2",
        None,
    )
    assert steps[3]["error"] == {"text": "No such thing", "cut": False}
    assert steps[4]["text"]["cut"] is True
    assert len(steps[4]["text"]["text"]) == show_module.MOST_TEXT
    assert "tool_calls" not in steps[0]


def test_a_large_run_leaves_out_what_doesnt_fit(repo, gg_login, monkeypatch):
    log = run(repo)
    monkeypatch.setattr(show_module, "MOST_CHARS", 1)
    tasks = shown(repo, log)["tasks"]
    assert tasks[0]["left_out"] is False
    assert tasks[1] == {"id": "3", "epoch": 1, "outcome": "correct", "left_out": True}
    # Asked for alone, a task left out is shown.
    assert shown(repo, log, "--task", "3")["tasks"][0]["left_out"] is False
    monkeypatch.setattr(show_module, "MOST_TASK_CHARS", 1)
    first = shown(repo, log, "--task", "1")["tasks"][0]
    assert (first["steps"], first["steps_cut"]) == ([], True)


def test_shown_as_text(repo, gg_login):
    result = show(repo, run(repo), "--task", "1")
    assert result.exit_code == 0, result.output
    assert "Task 1: correct\n  Question: What is 1 plus 1?\n  Answer: 2\n  Expected: 2\n" in result.output
