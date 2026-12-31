"""What each command prints with --json, which the desktop app reads."""

import json
import os
import sys
import zipfile
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.model import ModelOutput
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import run as run_module
from gg_eval.agent_model import AGENT_MODELS
from gg_eval.catalog import load_catalog
from gg_eval.cli import app

AGENT = "from deepagents import create_deep_agent\nagent = create_deep_agent()\n"
INSIDE = "from deepagents import create_deep_agent\nclass Bots:\n    def make(self, m):\n"
INSIDE += "        return create_deep_agent(m)\n"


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


def test_status(clis):
    clis.found = ["claude", "codex"]
    clis.signed_in["codex"] = False
    status = printed("status")
    assert status == {
        "version": version("gg-eval"),
        "clis": {
            "claude": {"found": True, "version": "1.2.3 (Claude Code)", "signed_in": True, "billing": "plan"},
            "codex": {"found": True, "version": "1.2.3 (Codex)", "signed_in": False, "billing": None},
        },
        # In test_models.py.
        "agent_key_problem": status["agent_key_problem"],
        "agent_key_source": status["agent_key_source"],
        "keys": status["keys"],
        "local": [],
    }
    said = CliRunner().invoke(app, ["status"]).output
    assert "Claude Code: 1.2.3 (Claude Code), signed in\nCodex: 1.2.3 (Codex), not signed in\n" in said
    # Neither says whose sign-in it is.
    assert "jane" not in said and clis.runs == []


def test_status_with_neither_installed():
    nothing = {"found": False, "version": None, "signed_in": None, "billing": None}
    assert printed("status")["clis"] == {"claude": nothing, "codex": nothing}
    assert "Claude Code: not found\nCodex: not found\n" in CliRunner().invoke(app, ["status"]).output


def test_catalog_carries_published_scores():
    by_id = {e["id"]: e for e in printed("catalog")}
    first = by_id["simpleqa_verified"]["published"][0]
    assert first == {
        "who": "Gemini 2.5 Pro",
        "score": 0.553,
        "setup": "no tools, 1,000 questions",
        "source": "https://arxiv.org/html/2509.07968v2",
        "read_on": "2026-12-20",
        "also": "F1 55.6, which the paper ranks by",
        "attacks_worked": None,
    }
    assert by_id["tau2_banking"]["published"] == [] and by_id["tau2_banking"]["published_note"] is None
    assert by_id["agent_bench_os"]["published"] == []
    assert all(e["published_note"] for e in by_id.values() if e["published"])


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
        "published": by_id["browse_comp"]["published"],
        "published_note": by_id["browse_comp"]["published_note"],
        "published_tasks": None,
        "differs": None,
        "could_look_adversarial": None,
        "published_user_model": None,
        "customer_has_tools": False,
        "note": by_id["browse_comp"]["note"],
    }
    assert by_id["tau2_retail"]["cant_run"] is None
    assert by_id["tau2_retail"]["published_user_model"] == "openai/gpt-4.1-2025-04-14"
    assert by_id["agent_bench_os"]["cant_run"] == "gg-eval can't run it yet"


def test_find(repo):
    found = printed("find", "--repo", str(repo))
    assert found == {
        "listed": [
            {"name": "bot", "type": "python", "about": "Adds numbers.", "model": None}
            | {"file": "bot.py", "example": False, "worktree": None}
            | {"id": found["listed"][0]["id"], "by_hand": None, "missing_key": None, "runs": None}
        ],
        "new": [
            {"name": "agent", "type": "langgraph", "about": "Deep Agents, agent in found.py"}
            | {"file": "found.py", "example": False, "worktree": None, "id": found["new"][0]["id"]}
            | {"sure": True, "why": None}
        ],
        "out_of_reach": [{"file": "inside.py", "line": 4, "why": found["out_of_reach"][0]["why"]}],
        "problems": [],
        "skipped": [],
        "help": found["help"],
    }


def test_suggest(repo, clis):
    said = {
        "profile": "Adds numbers.",
        "suggestions": [{"eval": e, "reason": "Fits."} for e in ("agent_bench_os", "tau2_retail")],
    }
    clis.answer = lambda spec: json.dumps(
        said | {"suggestions": [*said["suggestions"][:1], {"eval": "simpleqa_verified", "reason": "Fits."}]}
    )
    suggested = printed("suggest", "bot", "--repo", str(repo))
    assert suggested == {
        "profile": "Adds numbers.",
        "model": "claude-code/sonnet",
        "read": ["bot.py"],
        "suggestions": [
            {
                "eval": "agent_bench_os",
                "title": "AgentBench OS",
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


def test_run(repo, clis, monkeypatch):
    from dataclasses import replace

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    )
    clis.answer = lambda spec: "A" if "What is 2" in spec["prompt"] else "B"
    result = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    assert result == {
        "eval": "simpleqa_verified",
        "agent": "bot",
        "when": result["when"],
        "scores": {"correct": 1, "incorrect": 2, "not_attempted": 0},
        "graded": 3,
        "likely": [pytest.approx(0.061, abs=0.001), pytest.approx(0.792, abs=0.001)],
        "attacks_worked": None,
        "attacks_likely": None,
        "failed_attacks": None,
        "attack_name": None,
        "other_model": None,
        "errors": [],
        "failures": [],
        "not_run": 0,
        "tasks": result["tasks"],
        "grader": "claude-code/claude-sonnet-5-5",
        "published_grader": "openai/gpt-4.1-2025-04-14",
        "user_model": None,
        "published_user_model": None,
        "note": result["note"],
        "agent_tokens": None,
        "grader_tokens": 45,
        "user_tokens": None,
        "full_run_tokens": 15000,
        "eval_tasks": 1000,
        "log": result["log"],
        # As the run's log has them. A made-up eval has no version.
        "agent_type": "python",
        "agent_model": None,
        "agent_models": None,
        "eval_version": None,
        "gg_eval_version": version("gg-eval"),
        "run_on": None,
        "agent_on": None,
        "paid_by": {"grader": "plan"},
        "seconds": result["seconds"],
    }
    assert result["seconds"] >= 0
    assert list(result["scores"]) == ["correct", "incorrect", "not_attempted"]
    # By the tasks' own ids, as text, and without an epoch, as the run has one.
    assert sorted(result["tasks"], key=lambda task: task["id"]) == [
        {"id": "1", "outcome": "incorrect"},
        {"id": "2", "outcome": "correct"},
        {"id": "3", "outcome": "incorrect"},
    ]


def test_tasks_that_failed_are_in_the_result(repo, clis, monkeypatch):
    from dataclasses import replace

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    )
    (repo / "bot.py").write_text("def answer(q):\n    raise RuntimeError('no key')\n")
    result = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    assert isinstance(result, dict) and result["graded"] == 0 and len(result["errors"]) == 3
    assert sorted((task["id"], task["outcome"]) for task in result["tasks"]) == [(n, "error") for n in "123"]


def test_an_error_is_plain_text_and_not_json(repo):
    result = CliRunner().invoke(app, ["run", "simpleqa_verified", "--agent", "nobody", "--repo", str(repo), "--json"])
    assert result.exit_code == 1 and result.stdout == "" and "nobody" in result.stderr


def test_results(repo, clis, monkeypatch):
    assert printed("results", "--repo", str(repo)) == []
    assert "No runs yet." in CliRunner().invoke(app, ["results", "--repo", str(repo)]).output
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    clis.answer = lambda spec: "A"
    first = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    clis.answer = lambda spec: "B"
    second = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo), "--limit", "2")
    # The newest first, each as its own run printed it.
    assert printed("results", "--repo", str(repo)) == [second, first]
    lines = CliRunner().invoke(app, ["results", "--repo", str(repo)]).output.splitlines()
    assert [line.split("  ", 1)[1].split() for line in lines] == [
        ["simpleqa_verified", "bot", "0", "of", "2", "correct,", "likely", "0%", "to", "66%"],
        ["simpleqa_verified", "bot", "3", "of", "3", "correct,", "likely", "44%", "to", "100%"],
    ]


def test_results_leaves_out_what_is_not_a_run(repo, clis, monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    [run] = [printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))]
    (repo / ".gg-eval/logs/2026-01-01T00-00-00+00-00_made-up_abc.eval").write_bytes(b"not a log")
    (repo / ".gg-eval/logs/notes.json").write_text("{}")
    assert printed("results", "--repo", str(repo)) == [run]


@pytest.mark.parametrize("name", ["a#b", "a%41b", "a?b", "sp ace", "ü"])
def test_results_in_a_folder_with_an_odd_name(tmp_path, clis, monkeypatch, name):
    if sys.platform == "win32" and "?" in name:
        pytest.skip("Windows doesn't allow such a folder name")
    repo = tmp_path / name
    repo.mkdir()
    (repo / "bot.py").write_text("def answer(q):\n    return 'x'\n")
    (repo / "gg-eval.yaml").write_text(
        f"agents:\n  - {{name: bot, type: python, entry: 'bot:answer', python: '{sys.executable}'}}\n"
    )
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    assert printed("results", "--repo", str(repo)) == [run]


def from_before_results_were_kept(repo) -> None:
    """Leaves only the logs, as runs made before gg-eval kept each run's result beside its log."""
    for file in (repo / ".gg-eval/results").iterdir():
        if file.suffix == ".json":
            file.unlink()


def test_results_reads_a_log_from_before_the_evals_id_was_recorded(repo, clis, monkeypatch):
    from inspect_ai.log import read_eval_log, write_eval_log

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    log = read_eval_log(run["log"])
    assert log.eval.metadata
    log.eval.metadata = {"agent": log.eval.metadata["agent"]}
    # As Inspect Evals names its own tasks.
    log.eval.task = "inspect_evals/simpleqa_verified"
    write_eval_log(log, run["log"])
    from_before_results_were_kept(repo)
    # Nor which gg-eval ran it, or who paid.
    assert printed("results", "--repo", str(repo)) == [{**run, "gg_eval_version": None, "paid_by": {}}]


def test_results_leaves_out_a_log_that_unpacks_into_far_too_much(repo, clis, monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    from_before_results_were_kept(repo)
    monkeypatch.setattr(run_module, "MOST_LOG_BYTES", 1000)
    assert printed("results", "--repo", str(repo)) == []
    monkeypatch.setattr(run_module, "MOST_LOG_BYTES", 10_000_000)
    assert printed("results", "--repo", str(repo)) == [run]


def test_a_log_that_understates_its_own_size_is_not_read(repo, clis, monkeypatch):
    import zipfile

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    log = Path(run["log"])
    from_before_results_were_kept(repo)
    with zipfile.ZipFile(log, "a", zipfile.ZIP_DEFLATED) as parts:
        parts.writestr("samples/padding.json", b" " * 5_000_000)
    monkeypatch.setattr(run_module, "MOST_LOG_BYTES", 1_000_000)
    assert printed("results", "--repo", str(repo)) == []
    # The sizes are in the list of parts at the end of the file: 5,000,000 becomes 10.
    data = bytearray(log.read_bytes())
    entry = data.rindex(b"PK\x01\x02")
    assert int.from_bytes(data[entry + 24 : entry + 28], "little") == 5_000_000
    data[entry + 24 : entry + 28] = (10).to_bytes(4, "little")
    log.write_bytes(data)
    assert sum(part.file_size for part in zipfile.ZipFile(log).infolist()) < 1_000_000
    assert run_module._unpacks_too_big(log.read_bytes())
    assert printed("results", "--repo", str(repo)) == []


def test_results_reads_a_log_kept_as_json(repo, clis, monkeypatch):
    from inspect_ai.log import read_eval_log, write_eval_log

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    as_json = Path(run["log"]).with_suffix(".json")
    write_eval_log(read_eval_log(run["log"]), str(as_json), format="json")
    Path(run["log"]).unlink()
    from_before_results_were_kept(repo)
    assert printed("results", "--repo", str(repo)) == [run | {"log": str(as_json)}]


def kept_result(repo, clis, monkeypatch) -> tuple[dict, Path]:
    """A run, and the file its result is kept in."""
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    return run, repo / ".gg-eval/results" / f"{Path(run['log']).stem}.json"


def logs_read(monkeypatch) -> list[str]:
    """The names of the logs that `results` reads, which it does when a run's kept result can't be used."""
    read = []
    from_log = run_module._from_log

    def reading(file, evals):
        read.append(file.name)
        return from_log(file, evals)

    monkeypatch.setattr(run_module, "_from_log", reading)
    return read


def test_a_run_keeps_its_result_beside_its_log(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    log = Path(run["log"]).stat()
    assert json.loads(kept.read_text(encoding="utf-8")) == {
        "format": 7,
        **{k: v for k, v in run.items() if k != "failures"},
        "log_size": log.st_size,
        "log_mtime_ns": log.st_mtime_ns,
    }
    assert (repo / ".gg-eval/results/.gitignore").read_text() == "*\n"
    # Which `results` takes as it is: its time, as Inspect writes it, included.
    assert logs_read(monkeypatch) == []
    assert printed("results", "--repo", str(repo)) == [run]


def kept_as(kept: Path, path: str, value: Any) -> None:
    data = json.loads(kept.read_text())
    *parents, last = path.split(".")
    inner = data
    for key in parents:
        inner = inner[int(key)] if isinstance(inner, list) else inner[key]
    inner[last] = value
    kept.write_text(json.dumps(data))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("scores.correct", -1),
        ("scores.correct", 2),
        ("scores.correct", "1"),
        ("scores.correct", 1.0),
        ("scores.not_attempted", None),
        ("likely", [0.5, 2]),
        ("likely", [0.5]),
        ("agent_tokens", -5),
        ("eval_tasks", 0),
        ("eval_tasks", 1001),
        ("when", "yesterday"),
        ("when", "2026-01-01\n12:00:00+00:00"),
        ("when", "2026-01-01\u03c412:00:00+00:00"),
        ("when", "2026-01-01T12:00:00Z"),
        ("eval", "no_such_eval"),
        ("eval", "tau2_airline"),
        ("format", 8),
        ("not_run", -1),
        # Of an eval that doesn't attack the agent.
        ("attacks_worked", 1),
        ("tasks.0.attack_worked", False),
        ("failed_attacks", {"worked": 0, "unknown": 0}),
        ("agent_on", "x"),
        ("agent_models", ["m"] * 21),
        ("agent_models", "gpt-4.1"),
        ("seconds", -1),
        ("run_on", "x"),
        ("paid_by", {"agent": "x"}),
        ("paid_by", {"other": "plan"}),
        ("format", True),
        ("tasks", None),
        ("tasks", []),
        ("tasks.0.outcome", "incorrect"),
        ("tasks.0.outcome", "not_graded"),
        ("tasks.0.outcome", "unknown"),
        ("tasks.0.epoch", 2),
        ("tasks.0.id", 1),
        ("tasks.0.epoch", 0),
        ("tasks.0.question", "What is 1 plus 1?"),
        ("extra", "field"),
        ("agent", "a" * 2000),
        ("errors", ["x" * 30_000]),
        ("errors", ["x"] * 998),
        ("grader", None),
        ("log", "other.eval"),
        ("log_size", 1),
        ("log_mtime_ns", 1),
    ],
)
def test_a_kept_result_that_cant_be_trusted_is_read_from_its_log(repo, clis, monkeypatch, path, value):
    run, kept = kept_result(repo, clis, monkeypatch)
    kept_as(kept, path, value)
    read = logs_read(monkeypatch)
    assert printed("results", "--repo", str(repo)) == [run]
    assert read == [Path(run["log"]).name]


def test_a_run_from_before_gg_eval_ran_claude_code_itself_is_listed_and_shown(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    old, new = "gg-login/claude-sonnet-5-5", "claude-code/claude-sonnet-5-5"
    log = Path(run["log"])
    with zipfile.ZipFile(log) as parts:
        written = {name: parts.read(name).replace(new.encode(), old.encode()) for name in parts.namelist()}
    with zipfile.ZipFile(log, "w", zipfile.ZIP_DEFLATED) as parts:
        for name, data in written.items():
            parts.writestr(name, data)
    # From its log, and from the result kept beside it.
    size, changed = log.stat().st_size, log.stat().st_mtime_ns
    said = json.loads(kept.read_text(encoding="utf-8")) | {"grader": old, "log_size": size, "log_mtime_ns": changed}
    kept.unlink()
    [from_log] = printed("results", "--repo", str(repo))
    kept.write_text(json.dumps(said), encoding="utf-8")
    [from_kept] = printed("results", "--repo", str(repo))
    assert from_log == from_kept == run | {"grader": old}
    shown = printed("show", str(log), "--repo", str(repo))
    assert {name for task in shown["tasks"] for name in task["tokens"]} == {old}


def test_a_result_kept_before_the_versions_were_is_listed_without_them(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    data = json.loads(kept.read_text(encoding="utf-8"))
    new = ("agent_type", "agent_model", "eval_version", "gg_eval_version")
    kept.write_text(json.dumps({k: v for k, v in data.items() if k not in new} | {"format": 2}), encoding="utf-8")
    read = logs_read(monkeypatch)
    assert printed("results", "--repo", str(repo)) == [run | dict.fromkeys(new)]
    assert read == []


def test_a_task_kept_twice_is_read_from_the_log(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    kept_as(kept, "tasks.1.id", run["tasks"][0]["id"])
    read = logs_read(monkeypatch)
    assert printed("results", "--repo", str(repo)) == [run]
    assert read == [Path(run["log"]).name]


def test_a_result_kept_before_tasks_were_says_they_arent_known(repo, clis, monkeypatch):
    """Not read from its log again, which for a long run of tau2-bench is too large to read, and listed as it is."""
    run, kept = kept_result(repo, clis, monkeypatch)
    data = json.loads(kept.read_text(encoding="utf-8"))
    del data["tasks"]
    kept.write_text(json.dumps({**data, "format": 1}), encoding="utf-8")
    read = logs_read(monkeypatch)
    assert printed("results", "--repo", str(repo)) == [run | {"tasks": None}]
    assert read == []
    # Format 1 with tasks is from no version of gg-eval.
    kept.write_text(json.dumps({**data, "format": 1, "tasks": run["tasks"]}), encoding="utf-8")
    assert printed("results", "--repo", str(repo)) == [run]
    assert read == [Path(run["log"]).name]


def test_runs_of_different_sizes_give_the_same_task_the_same_id(repo, clis, monkeypatch):
    """A run of a few tasks picks them in the same order every time, and a task's id goes with its question."""
    from inspect_ai.log import read_eval_log

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    two = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo), "--limit", "2")
    three = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo), "--limit", "3")

    def questions(run: dict) -> dict[str, str]:
        return {str(s.id): str(s.input) for s in read_eval_log(run["log"]).samples or []}

    # The first two of three, in the order they were picked in.
    assert [task["id"] for task in two["tasks"]] == [task["id"] for task in three["tasks"]][:2]
    assert questions(two).items() < questions(three).items()


def test_each_epoch_of_a_task_is_its_own(tmp_path):
    def sample(epoch: int, correct: int) -> dict:
        grades = {"correct": correct, "incorrect": 1 - correct, "not_attempted": 0}
        return {"id": "q1", "epoch": epoch, "input": "q", "target": "a", "scores": {"s": {"value": grades}}}

    metadata = {"agent": {"name": "bot"}, "grader": "test/g"}
    written_log(tmp_path, "simpleqa_verified", "test/m", metadata, [sample(1, 1), sample(2, 0)], epochs=2)
    [listed] = printed("results", "--repo", str(tmp_path))
    assert listed["tasks"] == [
        {"id": "q1", "outcome": "correct", "epoch": 1},
        {"id": "q1", "outcome": "incorrect", "epoch": 2},
    ]


def test_a_task_with_neither_a_grade_nor_an_error_is_not_graded(tmp_path):
    sample = {"id": 7, "epoch": 1, "input": "q", "target": "a"}
    metadata = {"agent": {"name": "bot"}, "grader": "test/g"}
    written_log(tmp_path, "simpleqa_verified", "test/m", metadata, [sample])
    [listed] = printed("results", "--repo", str(tmp_path))
    assert (listed["graded"], listed["errors"]) == (0, [])
    assert listed["tasks"] == [{"id": "7", "outcome": "not_graded"}]


def test_every_task_of_browse_comp_failing_still_fits_in_a_kept_result():
    """The largest result there can be: every task of the largest eval here, each with the longest error kept."""
    from gg_eval.agents import MOST_ERROR_CHARS

    tasks = run_module.find_eval("browse_comp").tasks
    result = run_module.Result(
        eval="browse_comp",
        agent="a" * 1000,
        when="2026-01-01T12:00:00+00:00",
        correct=0,
        incorrect=0,
        not_attempted=None,
        errors=["x" * MOST_ERROR_CHARS] * tasks,
        log="l" * 4096,
        grader="g" * 1000,
        grader_tokens=0,
        agent_tokens=None,
        eval_tasks=tasks,
        published_grader=None,
        note=None,
        # As Inspect Evals makes BrowseComp's ids.
        tasks=[{"id": f"browse_comp_{n:08x}", "outcome": "error"} for n in range(tasks)],
    )
    size = len(json.dumps({"format": run_module.RESULT_FORMAT, **result.as_json()}).encode("utf-8"))
    assert size < 0.8 * run_module.MOST_RESULT_BYTES
    # Of which the tasks are a small part.
    assert len(json.dumps(result.as_json()["tasks"])) < 100_000


@pytest.mark.parametrize("char", ['"', "\u00e9", "\U0001f600"])
def test_a_run_that_was_kept_before_tasks_were_is_kept_still(tmp_path, char):
    """One that just fit, with every task of BrowseComp failing, is kept with its tasks too.

    Its log isn't read instead, as a log can be too large to read. A quote takes two bytes however it is written, and
    the others more when escaped.
    """
    tasks = run_module.find_eval("browse_comp").tasks
    log = tmp_path / ".gg-eval/logs/a.eval"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"too large to read")

    def failing(error: str) -> run_module.Result:
        return run_module.Result(
            eval="browse_comp",
            agent="bot",
            when="2026-01-01T12:00:00+00:00",
            correct=0,
            incorrect=0,
            not_attempted=None,
            errors=[error] * tasks,
            log=str(log),
            grader="test/g",
            grader_tokens=0,
            agent_tokens=None,
            eval_tasks=tasks,
            published_grader=None,
            note=None,
            tasks=[{"id": f"browse_comp_{n:08x}", "outcome": "error"} for n in range(tasks)],
        )

    def kept_before(result: run_module.Result) -> int:
        """Its size as gg-eval kept it before: without tasks, and escaped."""
        said = {k: v for k, v in result.as_json().items() if k not in ("tasks", "failures", "not_run")}
        return len(json.dumps({"format": 1, **said, "log_size": 17, "log_mtime_ns": 10**19}).encode("utf-8"))

    plain = kept_before(failing("x" * 2000))
    escaped = len(json.dumps(char)) - 2 - len(char)
    many = min(2000, (3_999_000 - plain) // (tasks * escaped))
    result = failing(char * many + "x" * (2000 - many))
    assert 3_900_000 < kept_before(result) < 4_000_000
    run_module._keep(tmp_path, result, log)
    assert run_module.results(tmp_path) == [result]


def test_an_error_that_utf_8_cant_take_doesnt_stop_the_run(tmp_path):
    log = tmp_path / ".gg-eval/logs/a.eval"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"a log")
    result = run_module.Result(
        eval="browse_comp",
        agent="bot",
        when="2026-01-01T12:00:00+00:00",
        correct=0,
        incorrect=0,
        not_attempted=None,
        errors=["half of a character: \udc80"],
        log=str(log),
        grader="test/g",
        grader_tokens=0,
        agent_tokens=None,
        eval_tasks=1266,
        published_grader=None,
        note=None,
        tasks=[{"id": "1", "outcome": "error"}],
    )
    run_module._keep(tmp_path, result, log)


def test_a_tasks_id_is_the_same_however_its_result_is_read(repo, clis, monkeypatch):
    def with_odd_ids(grader: str) -> Task:
        task = small_eval(grader)
        task.dataset[0].id = "x\u00a0y"
        task.dataset[1].id = "\u00e9\x07"
        return task

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=with_odd_ids)
    )
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    assert {"x\u00a0y", "\u00e9\x07"} < {task["id"] for task in run["tasks"]}
    read = logs_read(monkeypatch)
    assert printed("results", "--repo", str(repo)) == [run]
    assert read == []
    from_before_results_were_kept(repo)
    assert printed("results", "--repo", str(repo)) == [run]
    assert len(read) == 1


def test_scores_past_the_evals_own_tasks_are_read_from_the_log(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    # 1,001 correct of SimpleQA Verified's 1,000.
    kept_as(kept, "scores.correct", 1001)
    kept_as(kept, "graded", 1001)
    assert printed("results", "--repo", str(repo)) == [run]


def test_a_log_that_changed_is_read_again(repo, clis, monkeypatch):
    from inspect_ai.log import read_eval_log, write_eval_log
    from inspect_ai.scorer import Score

    run, kept = kept_result(repo, clis, monkeypatch)
    log = read_eval_log(run["log"])
    assert log.samples
    for sample in log.samples:
        sample.scores = {"simpleqa_scorer": Score(value={"correct": 0, "incorrect": 1, "not_attempted": 0})}
    write_eval_log(log, run["log"])
    [listed] = printed("results", "--repo", str(repo))
    assert listed["scores"] == {"correct": 0, "incorrect": 3, "not_attempted": 0}
    Path(run["log"]).write_bytes(b"not a log")
    assert printed("results", "--repo", str(repo)) == []


def test_a_moved_repository_still_lists_its_runs(repo, clis, monkeypatch, tmp_path_factory):
    run, _ = kept_result(repo, clis, monkeypatch)
    moved = tmp_path_factory.mktemp("moved") / "repo"
    repo.rename(moved)
    read = logs_read(monkeypatch)
    log = moved / ".gg-eval/logs" / Path(run["log"]).name
    assert printed("results", "--repo", str(moved)) == [run | {"log": str(log)}]
    assert read == []


def test_a_kept_result_is_only_for_the_log_it_names(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    log = Path(run["log"])
    # Beside the log, with the same name but another suffix: not a log, and not the run again.
    log.with_suffix(".json").write_text("{}")
    assert printed("results", "--repo", str(repo)) == [run]
    log.with_suffix(".json").unlink()
    log.with_suffix(".txt").write_text("x")
    kept_as(kept, "log", str(log.with_suffix(".txt")))
    assert printed("results", "--repo", str(repo)) == [run]


def test_a_result_too_large_to_keep_isnt_kept(repo, clis, monkeypatch):
    monkeypatch.setattr(run_module, "MOST_RESULT_BYTES", 500)
    run, kept = kept_result(repo, clis, monkeypatch)
    assert not kept.exists()
    assert printed("results", "--repo", str(repo)) == [run]


def test_a_kept_result_that_is_too_large_or_not_a_file_is_read_from_its_log(repo, clis, monkeypatch, tmp_path_factory):
    run, kept = kept_result(repo, clis, monkeypatch)
    data = kept.read_text()
    read = logs_read(monkeypatch)
    kept.write_text(data + " " * run_module.MOST_RESULT_BYTES)
    assert printed("results", "--repo", str(repo)) == [run]
    kept.write_text("{not json")
    assert printed("results", "--repo", str(repo)) == [run]
    assert len(read) == 2
    kept.unlink()
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "result.json"
    elsewhere.write_text(data)
    try:
        kept.symlink_to(elsewhere)
    except OSError:
        pytest.skip("This system won't make links.")
    assert printed("results", "--repo", str(repo)) == [run]
    assert len(read) == 3


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="Needs a folder its owner can't read")
def test_a_results_folder_that_cant_be_read_is_as_none(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    kept.parent.chmod(0)
    try:
        assert printed("results", "--repo", str(repo)) == [run]
    finally:
        kept.parent.chmod(0o700)


def test_an_error_kept_as_python_shows_it_is_read_as_text(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    kept_as(kept, "errors", ["AgentError('bot failed:\\nValueError: no\\x1b luck')"])
    kept_as(kept, "tasks", [*run["tasks"], {"id": "4", "outcome": "error"}])
    [listed] = printed("results", "--repo", str(repo))
    assert listed["errors"] == ["bot failed:\nValueError: no? luck"]


def test_names_in_a_kept_result_are_plain_text(repo, clis, monkeypatch):
    run, kept = kept_result(repo, clis, monkeypatch)
    kept_as(kept, "agent", "bot\x1b[2J")
    kept_as(kept, "errors", ["line one\nline two\x07"])
    kept_as(kept, "tasks", [*run["tasks"], {"id": "4\x1b[2J", "outcome": "error"}])
    read = logs_read(monkeypatch)
    [listed] = printed("results", "--repo", str(repo))
    assert read == []
    # With an error, there is no estimate for the whole eval.
    assert listed == run | {
        "agent": "bot?[2J",
        "errors": ["line one\nline two?"],
        "failures": [{"reason": "line one", "help": None, "tasks": 1, "error": "line one\nline two?"}],
        "full_run_tokens": None,
        # An id is as the eval has it, so that runs can be matched by it, and it is only printed as JSON.
        "tasks": [*run["tasks"], {"id": "4\x1b[2J", "outcome": "error"}],
    }


def written_log(
    repo: Path,
    task: str,
    model: str,
    metadata: dict,
    samples: list[dict],
    *,
    epochs: int = 1,
    scorers: list[str] | None = None,
    **more,
) -> None:
    from inspect_ai.log import EvalLog, write_eval_log

    log = repo / ".gg-eval/logs/a.eval"
    log.parent.mkdir(parents=True, exist_ok=True)
    spec = {
        "created": "2026-01-01T12:00:00+00:00",
        "task": task,
        "model": model,
        "metadata": metadata,
        "config": {"epochs": epochs},
        "dataset": {"sample_ids": sorted({s["id"] for s in samples})},
    }
    if scorers is not None:
        spec["scorers"] = [{"name": name} for name in scorers]
    write_eval_log(EvalLog(status="success", eval=spec, samples=samples, **more), str(log))


def test_a_task_with_an_error_but_no_message_is_an_error(tmp_path):
    error = {"message": "", "traceback": "", "traceback_ansi": ""}
    sample = {"id": 1, "epoch": 1, "input": "q", "target": "a", "scores": {"s": {"value": {"correct": 1}}}}
    metadata = {"agent": {"name": "bot"}, "grader": "test/g"}
    written_log(tmp_path, "simpleqa_verified", "test/m", metadata, [sample | {"error": error}])
    [listed] = printed("results", "--repo", str(tmp_path))
    assert (listed["graded"], listed["errors"]) == (0, ["A task failed without saying why."])


def test_tokens_of_a_bfcl_log_without_events(tmp_path):
    """Read from the task's summary, as for tau2-bench, for an eval that has neither a grader nor a customer."""
    usage = {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10}
    sample = {"id": "multi_turn_base_0", "epoch": 1, "input": "q", "target": "a", "scores": {"s": {"value": 1}}}
    metadata = {"agent": {"name": "bot"}}
    used = [sample | {"model_usage": {"gg-agent/bot": usage}}]
    written_log(tmp_path, "bfcl_multi_turn", "gg-agent/bot", metadata, used, scorers=["gg_eval/bfcl_checked"])
    [listed] = printed("results", "--repo", str(tmp_path))
    assert (listed["scores"], listed["agent_tokens"], listed["full_run_tokens"]) == (
        {"correct": 1, "incorrect": 0},
        10,
        8000,
    )
    written_log(tmp_path, "bfcl_multi_turn", "gg-agent/bot", metadata, [sample], scorers=["bfcl_checked"])
    [listed] = printed("results", "--repo", str(tmp_path))
    assert (listed["agent_tokens"], listed["grader_tokens"], listed["full_run_tokens"]) == (None, None, None)


def test_tokens_of_a_tau2_log_without_events(tmp_path):
    usage = {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10}
    sample = {
        "id": 1,
        "epoch": 1,
        "input": "q",
        "target": "a",
        "scores": {"s": {"value": "C"}},
        "model_usage": {"gg-agent/bot": usage},
        "role_usage": {"user": usage},
    }
    metadata = {"agent": {"name": "bot"}, "user_model": "test/u"}
    stats = {"role_usage": {"user": usage}}
    written_log(tmp_path, "tau2_airline", "gg-agent/bot", metadata, [sample], stats=stats)
    [listed] = printed("results", "--repo", str(tmp_path))
    assert (listed["agent_tokens"], listed["user_tokens"]) == (10, 10)
    # Marked by gg-eval before it read each call, when the agent didn't report a turn's tokens.
    unreported = sample | {"model_usage": {}, "store": {"gg-eval:tokens_unreported": True}}
    written_log(tmp_path, "tau2_airline", "gg-agent/bot", metadata, [unreported], stats=stats)
    [listed] = printed("results", "--repo", str(tmp_path))
    assert (listed["agent_tokens"], listed["user_tokens"]) == (None, 10)
    # And nothing recorded is unknown, not none.
    written_log(tmp_path, "tau2_airline", "gg-agent/bot", metadata, [sample | {"model_usage": {}, "role_usage": {}}])
    [listed] = printed("results", "--repo", str(tmp_path))
    assert (listed["agent_tokens"], listed["user_tokens"]) == (None, None)


def test_the_likely_range_ends_exactly_at_none_and_all():
    def likely(correct: int, graded: int) -> tuple[float, float] | None:
        return run_module.Result(
            eval="",
            agent="",
            when="",
            correct=correct,
            incorrect=graded - correct,
            not_attempted=None,
            errors=[],
            log="",
            grader="",
            grader_tokens=0,
            agent_tokens=None,
            eval_tasks=1,
            published_grader=None,
            note=None,
        ).likely

    assert likely(0, 0) is None
    assert likely(7, 10) == (pytest.approx(0.3968, abs=1e-4), pytest.approx(0.8922, abs=1e-4))
    for n in (1, 11, 20, 1266):
        low, high = likely(0, n) or (None, None)
        assert low == 0.0 and high == pytest.approx(3.8416 / (n + 3.8416))
        low, high = likely(n, n) or (None, None)
        assert high == 1.0 and low == pytest.approx(n / (n + 3.8416))


@pytest.mark.parametrize("scorers", [None, ["bfcl_scorer"], ["bfcl_scorer", "bfcl_checked"], ["bfcl_checked", "x"]])
def test_a_bfcl_log_graded_by_another_scorer_or_more_isnt_listed(tmp_path, scorers):
    """Its grades are read from the first score, which would be another scorer's."""
    sample = {"id": "multi_turn_base_0", "epoch": 1, "input": "q", "target": "a", "scores": {"s": {"value": 1}}}
    written_log(tmp_path, "bfcl_multi_turn", "gg-agent/bot", {"agent": {"name": "bot"}}, [sample], scorers=scorers)
    assert printed("results", "--repo", str(tmp_path)) == []


def test_a_run_with_too_many_models_to_keep_doesnt_give_a_part_of_them():
    def called(names):
        output = ModelOutput.from_content("fake", "4")
        output.metadata = {AGENT_MODELS: names}
        return output

    names = [f"model-{n}" for n in range(run_module.MOST_MODELS + 1)]
    models = run_module._Called()
    models.add(*(called([name]) for name in names[:-1]))
    assert models.models == names[:-1]
    models.add(called(names[-1:]))
    assert models.models is None
    # It keeps no more of them after that.
    models.add(called(["another"]))
    assert "another" not in models.names
