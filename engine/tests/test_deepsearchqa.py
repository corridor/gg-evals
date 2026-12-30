import csv
import hashlib
import json
import re
import sys
from io import StringIO
from pathlib import Path

import httpx
import pytest
from inspect_ai.log import read_eval_log, write_eval_log
from typer.testing import CliRunner

from gg_eval import deepsearchqa
from gg_eval.cli import app
from gg_eval.deepsearchqa import Rating, rater_prompt, read_rating

# Made up for these tests. The dataset has answers that are the word None, too.
QUESTIONS = [
    ("Which two letters come before C?", "Science", "A, B", "Set Answer"),
    ("Which letter comes after C?", "Science", "D ", "Single Answer"),
    ("Which letters come after Z?", "Other", "None", "Set Answer"),
]


class Source:
    """Where the eval's file is downloaded from. `data` is what it gives, or None when it has nothing."""

    def __init__(self, data: bytes, kept: Path) -> None:
        self.data: bytes | None = data
        self.kept = kept
        self.asked: list[str] = []

    def reply(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(str(request.url))
        return httpx.Response(404) if self.data is None else httpx.Response(200, content=self.data)


def made(questions) -> bytes:
    file = StringIO()
    csv.writer(file).writerows([["problem", "problem_category", "answer", "answer_type"], *questions])
    return file.getvalue().encode()


@pytest.fixture(autouse=True)
def source(monkeypatch, tmp_path):
    """Gives a small file, written the way the eval's own is, in the place of the download."""
    data = made(QUESTIONS)
    source = Source(data, tmp_path / "cache" / "deepsearchqa" / "DSQA-full.csv")
    client = httpx.Client(transport=httpx.MockTransport(source.reply))
    monkeypatch.setattr("httpx.stream", lambda method, url, **said: client.stream(method, url))
    monkeypatch.setattr("inspect_evals.constants.INSPECT_EVALS_CACHE_PATH", tmp_path / "cache")
    monkeypatch.setattr(deepsearchqa, "DATA_SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(deepsearchqa, "QUESTIONS", len(QUESTIONS))
    yield source
    client.close()


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    return '' if 'after Z' in q else 'A and B'\n")
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
  - {{name: claude, type: claude-code, model: claude-test}}
""")
    return tmp_path


def gg_eval(repo, *args):
    return CliRunner().invoke(app, ["run", "deepsearchqa", "--repo", str(repo), *args])


def rated(details: object, excessive: object = (), explanation: object = "Compared them.") -> str:
    said = {"Explanation": explanation, "Correctness Details": details, "Excessive Answers": excessive}
    return f"```json\n{json.dumps({'Answer Correctness': said})}\n```"


def grading(spec: dict) -> bool:
    return spec["model"] != "claude-test"


def test_only_a_complete_answer_with_nothing_extra_is_correct(repo, clis):
    replies = {
        "before C": rated({"A": True, "B": True}),
        "comes after C": rated({"D": True}, ["E"]),
        "after Z": rated({"None": False}),
    }
    clis.answer = lambda s: next(r for q, r in replies.items() if q in s["prompt"]) if grading(s) else "Some answer"
    result = gg_eval(repo, "--agent", "claude")
    assert result.exit_code == 0, result.output
    assert "1 of 3 correct, 2 wrong\n" in result.output
    assert "Graded by claude-code/claude-sonnet-5-5." in result.output
    assert "--grader google/gemini-3.8-flash\n" in result.output
    assert "meant for agents that can browse the web" in result.output
    assert "Tokens: agent 45, grader 45\n" in result.output


def test_the_agent_gets_the_question_alone_and_the_grader_the_published_prompt(repo, clis):
    clis.answer = lambda spec: rated({"x": True}) if grading(spec) else " An answer {with} braces\n"
    assert "3 of 3 correct, 0 wrong\n" in gg_eval(repo, "--agent", "claude").output
    assert {r["prompt"] for r in clis.runs if not grading(r)} == {question for question, *_ in QUESTIONS}
    assert {r["prompt"] for r in clis.runs if grading(r)} == {
        rater_prompt(question, answer, type_, "An answer {with} braces") for question, _, answer, type_ in QUESTIONS
    }


def test_the_graders_prompt_is_filled_in_as_the_notebook_does():
    prompt = rater_prompt(" Q? ", "None", "Set Answer", "R {x}\n")
    # The first part is sent as it is, and only the second is filled in.
    assert '    *   Identify the "Prompt Type": "<prompt_type>".\n' in prompt
    assert '"```json\n{\n  "Answer Correctness": {\n' in prompt
    assert "<prompt>\nQ?\n</prompt>" in prompt
    assert "Prompt Type: Set Answer\n<answer>\nNone\n</answer>" in prompt
    assert prompt.endswith("<response>\nR {x}\n</response>\n\n--------------------\nRating:")


def test_the_questions_are_the_pinned_file(repo, clis, source, monkeypatch):
    """Whatever is in a folder of the dataset's name, which the datasets package would read in its place."""
    (repo / "google" / "deepsearchqa").mkdir(parents=True)
    (repo / "google" / "deepsearchqa" / "DSQA-full.csv").write_bytes(made([("Made up?", "x", "y", "Single Answer")]))
    monkeypatch.chdir(repo)
    clis.answer = lambda spec: rated({"x": True})
    assert "3 of 3 correct" in gg_eval(repo, "--agent", "claude").output
    assert source.asked == [deepsearchqa.DATA_URL]
    assert re.search(r"/google/deepsearchqa/resolve/[0-9a-f]{40}/", deepsearchqa.DATA_URL)


def test_a_kept_file_is_used_without_a_download(repo, clis, source):
    source.kept.parent.mkdir(parents=True)
    source.kept.write_bytes(source.data)
    source.data = None
    clis.answer = lambda spec: rated({"x": True})
    assert "3 of 3 correct" in gg_eval(repo, "--agent", "claude").output
    assert source.asked == []


def test_a_kept_file_that_has_changed_is_downloaded_again(repo, clis, source):
    source.kept.parent.mkdir(parents=True)
    source.kept.write_bytes(made(QUESTIONS[:1]))
    clis.answer = lambda spec: rated({"x": True})
    assert "3 of 3 correct" in gg_eval(repo, "--agent", "claude").output
    assert source.kept.read_bytes() == source.data


@pytest.mark.parametrize("given", [None, made(QUESTIONS[:1])], ids=["nothing", "another file"])
def test_a_download_that_goes_wrong_is_said_plainly(repo, clis, source, given):
    source.data = given
    result = gg_eval(repo, "--agent", "claude")
    assert result.exit_code == 1
    assert result.output.startswith("Couldn't get the questions of google/deepsearchqa: ")
    assert clis.runs == []


@pytest.mark.parametrize(
    "data",
    [
        made(QUESTIONS[:2]),
        made([*QUESTIONS[:2], QUESTIONS[0]]),
        made(QUESTIONS).replace(b"answer_type", b"kind"),
    ],
    ids=["too few", "one twice", "another column"],
)
def test_a_file_without_the_evals_questions_is_not_run(repo, clis, source, monkeypatch, data):
    source.data = data
    monkeypatch.setattr(deepsearchqa, "DATA_SHA256", hashlib.sha256(data).hexdigest())
    result = gg_eval(repo, "--agent", "claude")
    assert result.exit_code == 1
    assert "doesn't hold its 3 questions." in result.output
    assert clis.runs == []


def test_an_empty_answer_and_a_reply_that_cant_be_read_are_not_graded(repo, clis):
    clis.answer = lambda spec: "NULL" if "comes after C" in spec["prompt"] else rated({"A": True, "B": True})
    said = json.loads(gg_eval(repo, "--agent", "bot", "--json").stdout)
    assert said["scores"] == {"correct": 1, "incorrect": 0}
    assert sorted(said["errors"]) == ["The agent's answer was empty.", "The grader's reply had no verdict."]
    # Each in its own task too.
    shown = json.loads(CliRunner().invoke(app, ["show", said["log"], "--repo", str(repo), "--json"]).stdout)["tasks"]
    assert sorted(task["failure"]["reason"] for task in shown if task["outcome"] == "error") == sorted(said["errors"])
    assert all((task["error"] is None) is (task["outcome"] != "error") for task in shown)
    assert len({task["id"] for task in said["tasks"]}) == 3
    assert all(task["id"].startswith("deepsearchqa_") for task in said["tasks"])
    # Inspect's own totals say the same.
    results = read_eval_log(said["log"], header_only=True).results
    assert results is not None
    assert [(s.scored_samples, s.unscored_samples) for s in results.scores] == [(1, 2)] * len(results.scores)


def test_a_run_of_only_empty_answers_is_listed_and_shown(repo, clis):
    (repo / "bot.py").write_text("def answer(q):\n    return ' '\n")
    said = json.loads(gg_eval(repo, "--agent", "bot", "--json").stdout)
    assert said["graded"] == 0 and said["errors"] == ["The agent's answer was empty."] * 3
    # The grader has nothing to grade.
    assert clis.runs == []
    results = read_eval_log(said["log"], header_only=True).results
    assert results is not None and {s.unscored_samples for s in results.scores} == {3}
    # Read from its log, without the result that was kept beside it.
    for kept in (repo / ".gg-eval" / "results").iterdir():
        kept.unlink()
    [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
    assert listed["errors"] == said["errors"]
    shown = CliRunner().invoke(app, ["show", said["log"], "--repo", str(repo)])
    assert shown.exit_code == 0 and shown.output.count("The agent's answer was empty.") == 3


@pytest.mark.parametrize("value", [{"fully_correct": None}, {"fully_correct": True}, {"fully_correct": 2}, {}, 1, "C"])
def test_a_score_that_is_neither_right_nor_wrong_is_not_graded(repo, clis, value):
    clis.answer = lambda spec: rated({"x": True})
    ran = json.loads(gg_eval(repo, "--agent", "claude", "--limit", "1", "--json").stdout)
    assert ran["scores"] == {"correct": 1, "incorrect": 0}
    log = read_eval_log(ran["log"])
    assert log.samples and log.samples[0].scores
    log.samples[0].scores["deepsearchqa_scorer"].value = value
    write_eval_log(log, ran["log"])
    [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
    assert listed["scores"] == {"correct": 0, "incorrect": 0}
    assert listed["errors"] == ["The grader's reply had no verdict."]
    assert CliRunner().invoke(app, ["show", ran["log"], "--repo", str(repo)]).exit_code == 0


@pytest.mark.parametrize("reply", ["9" * 5000, '{"a":' * 100_000], ids=["a long number", "deep nesting"])
def test_a_reply_python_cant_read_is_still_shown(repo, clis, reply):
    clis.answer = lambda spec: reply if grading(spec) else "Some answer"
    ran = json.loads(gg_eval(repo, "--agent", "claude", "--limit", "1", "--json").stdout)
    assert ran["errors"] == ["The grader's reply had no verdict."]
    shown = CliRunner().invoke(app, ["show", ran["log"], "--repo", str(repo)])
    assert f"  Grader: {reply[:1000]}" in shown.output


def test_a_task_shows_its_f1_and_the_graders_reply(repo, clis):
    reply = rated({"A": True, "B": False}, ["C"])
    clis.answer = lambda spec: reply if grading(spec) else "A and C"
    ran = json.loads(gg_eval(repo, "--agent", "claude", "--limit", "1", "--json").stdout)
    [task] = ran["tasks"]
    args = ["show", ran["log"], "--task", task["id"], "--repo", str(repo), "--json"]
    shown = CliRunner().invoke(app, args)
    assert shown.exit_code == 0, shown.output
    assert '\\"fully_correct\\": 0.0, \\"precision\\": 0.5, \\"recall\\": 0.5, \\"f1\\": 0.5' in shown.stdout
    assert json.dumps(reply)[1:-1] in shown.stdout


@pytest.mark.parametrize(
    ("rating", "correct", "f1"),
    [
        (Rating([True, True], []), 1, 1),
        (Rating([True, True], ["C", "D"]), 0, 2 / 3),
        (Rating([True, False, False], []), 0, 0.5),
        (Rating([False], ["C"]), 0, 0),
        # As the notebook has it: with nothing expected and nothing extra, nothing is wrong.
        (Rating([], []), 1, 0),
        (Rating([], ["C"]), 0, 0),
    ],
)
def test_an_answer_is_scored_as_the_notebook_does(rating, correct, f1):
    value = rating.as_value()
    assert value["fully_correct"] == correct and value["f1"] == pytest.approx(f1)


GOOD = {"Answer Correctness": {"Explanation": "Yes.", "Correctness Details": {"A": True}, "Excessive Answers": ["B"]}}


@pytest.mark.parametrize(
    "reply",
    [
        json.dumps(GOOD),
        f"\n```json\n{json.dumps(GOOD)}\n```\n",
        f"Here it is:\n```json\n{json.dumps(GOOD)}\n```\nDone.",
        f"```json\n{json.dumps(GOOD)}",
    ],
)
def test_a_reply_is_read_with_or_without_its_fence(reply):
    assert read_rating(reply) == Rating([True], ["B"])


def test_a_reply_that_lists_no_excessive_answers_has_none():
    assert read_rating('{"Answer Correctness": {"Explanation": "", "Correctness Details": {"A": false}}}') == Rating(
        [False], []
    )


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "NULL",
        "null",
        "{}",
        "[1]",
        "They match.",
        '{"Answer Correctness": null}',
        # The example in the prompt has a comma like this one, which isn't JSON.
        '{"Answer Correctness": {"Explanation": "Yes.", "Correctness Details": {"A": true,}}}',
        # A fence without its language isn't looked for.
        f"```\n{json.dumps(GOOD)}\n```",
        rated({"A": True}, explanation=None),
        rated({"A": "true"}),
        rated(["A"]),
        rated({"A": True}, None),
        rated({"A": True}, [1]),
    ],
)
def test_a_reply_the_notebook_cant_read_has_no_rating(reply):
    assert read_rating(reply) is None
