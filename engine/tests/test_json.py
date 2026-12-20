"""What each command prints with --json, which the desktop app reads."""

import json
import sys
from dataclasses import replace
from pathlib import Path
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
        "published_user_model": None,
        "note": by_id["browse_comp"]["note"],
    }
    assert by_id["tau2_retail"]["cant_run"] is None
    assert by_id["tau2_retail"]["published_user_model"] == "openai/gpt-4.1-2025-04-14"
    assert by_id["bfcl"]["cant_run"] == "gg-eval can't run it yet"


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
        "suggestions": [{"eval": e, "reason": "Fits."} for e in ("bfcl", "tau2_retail")],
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
            {"eval": "bfcl", "title": "BFCL", "reason": "Fits.", "cant_run": "gg-eval can't run it yet"},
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
        "when": result["when"],
        "scores": {"correct": 1, "incorrect": 2, "not_attempted": 0},
        "graded": 3,
        "likely": [pytest.approx(0.061, abs=0.001), pytest.approx(0.792, abs=0.001)],
        "errors": [],
        "grader": "gg-login/claude-sonnet-5-5",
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


def test_results(repo, gg_login, monkeypatch):
    assert printed("results", "--repo", str(repo)) == []
    assert "No runs yet." in CliRunner().invoke(app, ["results", "--repo", str(repo)]).output
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    gg_login.answer = lambda spec: "A"
    first = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    gg_login.answer = lambda spec: "B"
    second = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo), "--limit", "2")
    # The newest first, each as its own run printed it.
    assert printed("results", "--repo", str(repo)) == [second, first]
    lines = CliRunner().invoke(app, ["results", "--repo", str(repo)]).output.splitlines()
    assert [line.split("  ", 1)[1].split() for line in lines] == [
        ["simpleqa_verified", "bot", "0", "of", "2", "correct,", "likely", "0%", "to", "66%"],
        ["simpleqa_verified", "bot", "3", "of", "3", "correct,", "likely", "44%", "to", "100%"],
    ]


def test_results_leaves_out_what_is_not_a_run(repo, gg_login, monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    [run] = [printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))]
    (repo / ".gg-eval/logs/2026-01-01T00-00-00+00-00_made-up_abc.eval").write_bytes(b"not a log")
    (repo / ".gg-eval/logs/notes.json").write_text("{}")
    assert printed("results", "--repo", str(repo)) == [run]


@pytest.mark.parametrize("name", ["a#b", "a%41b", "a?b", "sp ace", "ü"])
def test_results_in_a_folder_with_an_odd_name(tmp_path, gg_login, monkeypatch, name):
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


def test_results_reads_a_log_from_before_the_evals_id_was_recorded(repo, gg_login, monkeypatch):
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
    assert printed("results", "--repo", str(repo)) == [run]


def test_results_leaves_out_a_log_that_unpacks_into_far_too_much(repo, gg_login, monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    from_before_results_were_kept(repo)
    monkeypatch.setattr(run_module, "MOST_LOG_BYTES", 1000)
    assert printed("results", "--repo", str(repo)) == []
    monkeypatch.setattr(run_module, "MOST_LOG_BYTES", 10_000_000)
    assert printed("results", "--repo", str(repo)) == [run]


def test_a_log_that_understates_its_own_size_is_not_read(repo, gg_login, monkeypatch):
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


def test_results_reads_a_log_kept_as_json(repo, gg_login, monkeypatch):
    from inspect_ai.log import read_eval_log, write_eval_log

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    as_json = Path(run["log"]).with_suffix(".json")
    write_eval_log(read_eval_log(run["log"]), str(as_json), format="json")
    Path(run["log"]).unlink()
    from_before_results_were_kept(repo)
    assert printed("results", "--repo", str(repo)) == [run | {"log": str(as_json)}]


def kept_result(repo, gg_login, monkeypatch) -> tuple[dict, Path]:
    """A run, and the file its result is kept in."""
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    run = printed("run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo))
    return run, repo / ".gg-eval/results" / f"{Path(run['log']).stem}.json"


def test_a_run_keeps_its_result_beside_its_log(repo, gg_login, monkeypatch):
    run, kept = kept_result(repo, gg_login, monkeypatch)
    assert json.loads(kept.read_text()) == {"format": 1, **run}
    assert (repo / ".gg-eval/results/.gitignore").read_text() == "*\n"

    def unread(file):
        raise AssertionError("The log was read.")

    monkeypatch.setattr(run_module, "_read", unread)
    assert printed("results", "--repo", str(repo)) == [run]


def changed(data: dict, path: str, value: Any) -> dict:
    *parents, last = path.split(".")
    inner = data
    for key in parents:
        inner = inner[key]
    inner[last] = value
    return data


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
        ("when", "yesterday"),
        ("eval", "no_such_eval"),
        ("eval", "tau2_airline"),
        ("format", 2),
        ("extra", "field"),
        ("agent", "a" * 2000),
        ("errors", ["x" * 30_000]),
        ("log", "relative.eval"),
    ],
)
def test_results_leaves_out_a_kept_result_it_cant_trust(repo, gg_login, monkeypatch, path, value):
    run, kept = kept_result(repo, gg_login, monkeypatch)
    kept.write_text(json.dumps(changed(json.loads(kept.read_text()), path, value)))
    assert printed("results", "--repo", str(repo)) == []


def test_a_kept_result_must_be_for_a_log_in_this_repositorys_logs(repo, gg_login, monkeypatch, tmp_path_factory):
    run, kept = kept_result(repo, gg_login, monkeypatch)
    elsewhere = tmp_path_factory.mktemp("elsewhere") / Path(run["log"]).name
    elsewhere.write_bytes(Path(run["log"]).read_bytes())
    kept.write_text(json.dumps({"format": 1, **run, "log": str(elsewhere)}))
    assert printed("results", "--repo", str(repo)) == []
    # Or another run's log.
    kept.write_text(json.dumps({"format": 1, **run, "log": str(repo / ".gg-eval/logs/other.eval")}))
    assert printed("results", "--repo", str(repo)) == []


def test_a_kept_result_that_is_too_large_or_not_a_file_is_left_out(repo, gg_login, monkeypatch, tmp_path_factory):
    run, kept = kept_result(repo, gg_login, monkeypatch)
    data = kept.read_text()
    kept.write_text(data + " " * run_module.MOST_RESULT_BYTES)
    assert printed("results", "--repo", str(repo)) == []
    kept.write_text("{not json")
    assert printed("results", "--repo", str(repo)) == []
    kept.unlink()
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "result.json"
    elsewhere.write_text(data)
    try:
        kept.symlink_to(elsewhere)
    except OSError:
        pytest.skip("This system won't make links.")
    assert printed("results", "--repo", str(repo)) == []


def test_names_in_a_kept_result_are_plain_text(repo, gg_login, monkeypatch):
    run, kept = kept_result(repo, gg_login, monkeypatch)
    said = {"format": 1, **run, "agent": "bot\x1b[2J", "errors": ["line one\nline two\x07"]}
    kept.write_text(json.dumps(said))
    [listed] = printed("results", "--repo", str(repo))
    # With an error, there is no estimate for the whole eval.
    assert listed == run | {"agent": "bot?[2J", "errors": ["line one\nline two?"], "full_run_tokens": None}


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
