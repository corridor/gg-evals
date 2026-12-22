import json
import sys

import pandas
import pytest
from inspect_ai.dataset import MemoryDataset
from typer.testing import CliRunner

from gg_eval.cli import app
from gg_eval.deepsearchqa import Rating, rater_prompt, read_rating

# Made up for these tests. The dataset has answers that are the word None, too.
QUESTIONS = [
    ("Which two letters come before C?", "Science", "A, B", "Set Answer"),
    ("Which letter comes after C?", "Science", "D ", "Single Answer"),
    ("Which letters come after Z?", "Other", "None", "Set Answer"),
]


@pytest.fixture(autouse=True)
def downloads(monkeypatch, tmp_path):
    """Reads a small file, written the way the eval's own is, in the place of the download."""
    path = tmp_path / "made_up.csv"
    columns = ["problem", "problem_category", "answer", "answer_type"]
    pandas.DataFrame(QUESTIONS, columns=columns).to_csv(path, index=False)
    asked = []

    def hf_dataset(*, sample_fields, keep_default_na, **said):
        asked.append(said)
        # As the datasets package reads a CSV file.
        rows = pandas.read_csv(path, keep_default_na=keep_default_na).to_dict("records")
        return MemoryDataset([sample_fields(row) for row in rows])

    monkeypatch.setattr("inspect_evals.utils.huggingface.hf_dataset", hf_dataset)
    return asked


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


def test_only_a_complete_answer_with_nothing_extra_is_correct(repo, gg_login, downloads):
    replies = {
        "before C": rated({"A": True, "B": True}),
        "comes after C": rated({"D": True}, ["E"]),
        "after Z": rated({"None": False}),
    }
    gg_login.answer = lambda s: next(r for q, r in replies.items() if q in s["prompt"]) if grading(s) else "Some answer"
    result = gg_eval(repo, "--agent", "claude")
    assert result.exit_code == 0, result.output
    assert "1 of 3 correct, 2 wrong\n" in result.output
    assert "Graded by gg-login/claude-sonnet-5-5." in result.output
    assert "--grader google/gemini-3.8-flash\n" in result.output
    assert "meant for agents that can browse the web" in result.output
    assert "Tokens: agent 45, grader 45\n" in result.output
    [download] = downloads
    assert (download["path"], download["split"]) == ("google/deepsearchqa", "eval")
    assert len(download["revision"]) == 40


def test_the_agent_gets_the_question_alone_and_the_grader_the_published_prompt(repo, gg_login):
    gg_login.answer = lambda spec: rated({"x": True}) if grading(spec) else " An answer {with} braces\n"
    assert "3 of 3 correct, 0 wrong\n" in gg_eval(repo, "--agent", "claude").output
    assert {r["prompt"] for r in gg_login.runs if not grading(r)} == {question for question, *_ in QUESTIONS}
    assert {r["prompt"] for r in gg_login.runs if grading(r)} == {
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


def test_an_empty_answer_and_a_reply_that_cant_be_read_are_not_graded(repo, gg_login):
    gg_login.answer = lambda spec: "NULL" if "comes after C" in spec["prompt"] else rated({"A": True, "B": True})
    result = gg_eval(repo, "--agent", "bot", "--json")
    said = json.loads(result.stdout)
    assert said["scores"] == {"correct": 1, "incorrect": 0}
    [empty, no_verdict] = said["errors"]
    assert "The agent's answer was empty, which DeepSearchQA doesn't grade." in empty
    assert no_verdict == "The grader's reply had no verdict."
    assert len({task["id"] for task in said["tasks"]}) == 3
    assert all(task["id"].startswith("deepsearchqa_") for task in said["tasks"])


def test_a_task_shows_its_f1_and_the_graders_reply(repo, gg_login):
    reply = rated({"A": True, "B": False}, ["C"])
    gg_login.answer = lambda spec: reply if grading(spec) else "A and C"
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
