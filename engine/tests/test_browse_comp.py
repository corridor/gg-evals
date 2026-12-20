import base64
import csv
import importlib
import sys

import pytest
from inspect_evals.browse_comp.prompts import GRADER_TEMPLATE, QUERY_TEMPLATE
from inspect_evals.browse_comp.utils import derive_key
from typer.testing import CliRunner

from gg_eval.cli import app

# The package has a function of the same name, which hides the module from an ordinary import.
published = importlib.import_module("inspect_evals.browse_comp.browse_comp")

PASSWORD = "made up"
QUESTIONS = {f"What is {n} plus {n}?": str(n + n) for n in range(1, 4)}


def encrypted(text: str) -> str:
    data = text.encode()
    return base64.b64encode(bytes(a ^ b for a, b in zip(data, derive_key(PASSWORD, len(data)), strict=True))).decode()


# Made up for these tests, and written the way the eval's own file is, so that its own loader reads it.
@pytest.fixture(autouse=True)
def downloads(monkeypatch, tmp_path):
    path = tmp_path / "made_up.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        rows = csv.writer(f)
        rows.writerow(["problem", "answer", "canary"])
        rows.writerows([encrypted(question), encrypted(answer), PASSWORD] for question, answer in QUESTIONS.items())
    asked = []
    monkeypatch.setattr(published, "BROWSE_COMP_CACHE_PATH", path)
    monkeypatch.setattr(published, "download", lambda *args: asked.append(args))
    return asked


@pytest.fixture
def repo(tmp_path):
    bot = "def answer(q):\n    n = int(q.split()[2])\n    return f'Exact Answer: {n + n}\\nConfidence: 90%'\n"
    (tmp_path / "bot.py").write_text(bot)
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
  - {{name: claude, type: claude-code, model: claude-test}}
""")
    return tmp_path


def gg_eval(repo, *args):
    return CliRunner().invoke(app, ["run", "browse_comp", "--repo", str(repo), *args])


def verdict(correct: str) -> str:
    return f"extracted_final_answer: 4\n\nreasoning: Compared them.\n\ncorrect: {correct}\n\nconfidence: 90"


def test_python_agent_graded_through_gg_login(repo, gg_login, downloads):
    gg_login.answer = lambda spec: verdict("yes" if "What is 2" in spec["prompt"] else "no")
    result = gg_eval(repo, "--agent", "bot")
    assert result.exit_code == 0, result.output
    assert "1 of 3 correct, 2 wrong\n" in result.output
    assert "only a first look" in result.output
    assert "Graded by gg-login/claude-sonnet-5-5." in result.output
    assert "--grader openai/gpt-4.1-2025-04-14\n" in result.output
    assert "meant for agents that can browse the web" in result.output
    # 15 tokens a call, 3 calls, and the eval has 1,266 tasks.
    assert "Tokens: agent not reported, grader 45\n" in result.output
    assert "All 1,266 tasks would take about 18,990 tokens for grading." in result.output
    assert downloads == [
        (published.BROWSE_COMP_DATASET_URL, published.BROWSE_COMP_DATASET_SHA256, published.BROWSE_COMP_CACHE_PATH)
    ]


def test_the_prompts_are_the_evals_own(repo, gg_login):
    def grading(spec: dict) -> bool:
        return spec["model"] != "claude-test"

    gg_login.answer = lambda spec: verdict("yes") if grading(spec) else "Exact Answer: 7"
    result = gg_eval(repo, "--agent", "claude")
    assert "3 of 3 correct, 0 wrong\n" in result.output
    assert "Tokens: agent 45, grader 45\n" in result.output
    asked = {r["prompt"] for r in gg_login.runs if not grading(r)}
    graded = {r["prompt"] for r in gg_login.runs if grading(r)}
    assert asked == {QUERY_TEMPLATE.format(Question=question) for question in QUESTIONS}
    assert graded == {
        GRADER_TEMPLATE.format(question=question, response="Exact Answer: 7", correct_answer=answer)
        for question, answer in QUESTIONS.items()
    }


def test_a_reply_with_no_verdict_is_not_graded(repo, gg_login):
    gg_login.answer = lambda spec: "They match." if "What is 2" in spec["prompt"] else verdict("yes")
    result = gg_eval(repo, "--agent", "bot")
    assert result.exit_code == 1
    assert "2 of 2 correct, 0 wrong\n" in result.output
    assert "would take" not in result.output
    assert "1 tasks failed and were not graded. The first: The grader's reply had no verdict." in result.output


def test_progress_counts_a_reply_with_no_verdict_as_failed(repo, gg_login):
    import json

    gg_login.answer = lambda spec: "They match." if "What is 2" in spec["prompt"] else verdict("yes")
    *_, last, result = map(json.loads, gg_eval(repo, "--agent", "bot", "--json", "--progress").stdout.splitlines())
    assert last == {"event": "task", "done": 3, "tasks": 3, "correct": 2, "incorrect": 0, "errors": 1}
    assert result["scores"] == {"correct": 2, "incorrect": 0} and len(result["errors"]) == 1


def test_another_grader_needs_no_gg_login(repo, monkeypatch):
    monkeypatch.setenv("GG_LOGIN_PORT", "1")
    result = gg_eval(repo, "--agent", "bot", "--grader", "mockllm/model")
    assert "Graded by mockllm/model." in result.output
    # mockllm's reply is not a verdict.
    assert "0 of 0 correct, 0 wrong\n" in result.output
    assert "3 tasks failed and were not graded" in result.output
