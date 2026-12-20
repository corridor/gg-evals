"""What each command prints with --json, which the desktop app reads."""

import json
import sys
from typing import Any

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import run as run_module
from gg_eval.catalog import load_catalog
from gg_eval.cli import app

AGENT = "from deepagents import create_deep_agent\nagent = create_deep_agent()\n"
INSIDE = (
    "from deepagents import create_deep_agent\nclass Bots:\n    def make(self):\n        return create_deep_agent()\n"
)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    n = int(q.split()[2])\n    return str(n + n)\n")
    (tmp_path / "found.py").write_text(AGENT)
    (tmp_path / "inside.py").write_text(INSIDE)
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}', about: Adds numbers.}}
""")
    return tmp_path


def printed(*args) -> Any:
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    # One line on standard output, and nothing else there.
    assert result.stdout.count("\n") == 1
    return json.loads(result.stdout)


def test_status(gg_login):
    status = printed("status")
    assert isinstance(status, dict) and set(status) == {"version", "gg_login"}
    assert status["gg_login"] == {"running": True, "clis": ["claude"], "start": status["gg_login"]["start"]}
    assert "gg-login" in status["gg_login"]["start"]


def test_status_without_gg_login(monkeypatch):
    monkeypatch.setenv("GG_LOGIN_PORT", "1")
    status = printed("status")
    assert isinstance(status, dict) and status["gg_login"]["running"] is False and status["gg_login"]["clis"] == []
    assert "gg-login isn't running" in CliRunner().invoke(app, ["status"]).output


def test_catalog():
    evals = printed("catalog")
    assert isinstance(evals, list) and [e["id"] for e in evals] == [e.id for e in load_catalog()]
    by_id = {e["id"]: e for e in evals}
    assert by_id["browse_comp"] == {
        "id": "browse_comp",
        "title": "BrowseComp",
        "description": by_id["browse_comp"]["description"],
        "source": "https://github.com/openai/simple-evals",
        "tasks": 1266,
        "kind": "question",
        "needs": ["web"],
        "tags": ["research"],
        "licenses": ["MIT"],
        "cant_run": None,
        "published_grader": "openai/gpt-4.1-2025-04-14",
        "note": by_id["browse_comp"]["note"],
    }
    assert by_id["tau2_retail"]["cant_run"] == "gg-eval can't run it yet"


def test_find(repo):
    found = printed("find", "--repo", str(repo))
    assert found == {
        "listed": [{"name": "bot", "type": "python", "about": "Adds numbers."}],
        "new": [{"name": "agent", "type": "langgraph", "about": "Deep Agents, agent in found.py"}],
        "out_of_reach": [{"file": "inside.py", "line": 4, "why": found["out_of_reach"][0]["why"]}],
        "problems": [],
    }


def test_suggest(repo, gg_login):
    said = {
        "profile": "Adds numbers.",
        "suggestions": [{"eval": e, "reason": "Fits."} for e in ("tau2_retail", "bfcl")],
    }
    gg_login.answer = lambda spec: json.dumps(
        said | {"suggestions": [*said["suggestions"][:1], {"eval": "simpleqa_verified", "reason": "Fits."}]}
    )
    suggested = printed("suggest", "bot", "--repo", str(repo))
    assert suggested == {
        "profile": "Adds numbers.",
        "model": "gg-login/claude-sonnet-5-5",
        "read": ["bot.py"],
        "suggestions": [
            {
                "eval": "tau2_retail",
                "title": "τ²-bench retail",
                "reason": "Fits.",
                "cant_run": "gg-eval can't run it yet",
            },
            {"eval": "simpleqa_verified", "title": "SimpleQA Verified", "reason": "Fits.", "cant_run": None},
        ],
    }


# Made up for these tests: the eval's own questions must not be in this repository.
def small_eval(_grader: str) -> Task:
    print("Loading a dataset...")
    samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 4)]
    return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())


def test_run(repo, gg_login, monkeypatch):
    from dataclasses import replace

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    )
    gg_login.answer = lambda spec: "A" if "What is 2" in spec["prompt"] else "B"
    result = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    assert result == {
        "eval": "simpleqa_verified",
        "agent": "bot",
        "scores": {"correct": 1, "incorrect": 2, "not_attempted": 0},
        "graded": 3,
        "errors": [],
        "grader": "gg-login/claude-sonnet-5-5",
        "published_grader": "openai/gpt-4.1-2025-04-14",
        "note": result["note"],
        "agent_tokens": None,
        "grader_tokens": 45,
        "full_run_tokens": 15000,
        "eval_tasks": 1000,
        "log": result["log"],
    }
    assert list(result["scores"]) == ["correct", "incorrect", "not_attempted"]


def test_tasks_that_failed_are_in_the_result(repo, gg_login, monkeypatch):
    from dataclasses import replace

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    )
    (repo / "bot.py").write_text("def answer(q):\n    raise RuntimeError('no key')\n")
    result = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    assert isinstance(result, dict) and result["graded"] == 0 and len(result["errors"]) == 3


def test_an_error_is_plain_text_and_not_json(repo):
    result = CliRunner().invoke(app, ["run", "simpleqa_verified", "--agent", "nobody", "--repo", str(repo), "--json"])
    assert result.exit_code == 1 and result.stdout == "" and "nobody" in result.stderr
