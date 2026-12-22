"""Terminal-Bench 4.1's CPU-only set through Harbor, with a made-up Harbor, Docker and tasks. It starts no container."""

import _thread
import contextlib
import dataclasses
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gg_eval import claude_codex, containers
from gg_eval.agents import claude_config_files
from gg_eval.catalog import load_catalog
from gg_eval.cli import app
from gg_eval.run import SAMPLE_SEED, Result
from gg_eval.run import run as run_eval
from gg_eval.suggest import cant_run

TESTS = Path(__file__).parent
EVAL = "terminal_bench_4_1_cpu"
KEY = "sk-ant-made-up-key-0123456789"
TASKS = 63


def trial(reward: float | None, kind: str | None = None, message: str = "", tokens=(1200, 1000, 300)) -> dict:
    """A finished trial of the next task that gg-eval asked for."""
    return {"reward": reward, "type": kind, "message": message, "tokens": tokens and list(tokens)}


def write_task(tasks: Path, name: str) -> None:
    """A made-up task, laid out as Harbor's Hub gives one."""
    (tasks / name / "environment").mkdir(parents=True, exist_ok=True)
    (tasks / name / "environment" / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (tasks / name / "instruction.md").write_text(f"Do {name}.", encoding="utf-8")
    (tasks / name / "task.toml").write_text(f'[task]\nname = "terminal-bench/{name}"\n', encoding="utf-8")


def needs(n: int, **asks: int) -> containers.Needs:
    usual = {"cpus": 2, "memory_mb": 2048, "storage_mb": 10240, "download_mb": 500}
    return containers.Needs(f"task-{n:02d}", **{**usual, **asks})


@pytest.fixture
def order() -> list[str]:
    """The made-up tasks in the order that a run takes them, which isn't that of their names."""
    return [f"task-{(n * 5 + 7) % TASKS:02d}" for n in range(TASKS)]


@pytest.fixture
def dataset(tmp_path_factory, monkeypatch, order):
    """A folder of made-up tasks for the made-up Harbor to download: the eval's, and three that aren't in it."""
    tasks = tmp_path_factory.mktemp("terminal-bench") / "tasks"
    for name in [*order, "gpu-1", "gpu-2", "gpu-3"]:
        write_task(tasks, name)
    made_up = dataclasses.replace(
        containers.EVALS[EVAL],
        tasks=tuple(needs(int(name[-2:])) for name in order),
        tasks_digest=containers.tasks_digest(tasks, order),
    )
    monkeypatch.setitem(containers.EVALS, EVAL, made_up)
    return tasks


def ask_for(monkeypatch, place: int, **asks: int) -> str:
    """Has the task at a place in the order ask for more, and returns its name."""
    made_up = containers.EVALS[EVAL]
    tasks = list(made_up.tasks)
    tasks[place] = dataclasses.replace(tasks[place], **asks)
    monkeypatch.setitem(containers.EVALS, EVAL, dataclasses.replace(made_up, tasks=tuple(tasks)))
    return tasks[place].id


class Machine:
    """The made-up Docker and Harbor, and what they were asked to do."""

    def __init__(self, folder: Path, dataset: Path) -> None:
        self.folder = folder
        self.docker: dict = {"record": str(folder / "docker.log")}
        self.harbor: dict = {"record": str(folder / "harbor.json"), "trials": [], "dataset": str(dataset)}

    def write(self) -> None:
        (self.folder / "docker.json").write_text(json.dumps(self.docker), encoding="utf-8")
        (self.folder / "harbor.json.plan").write_text(json.dumps(self.harbor), encoding="utf-8")

    @property
    def harbor_was_given(self) -> dict:
        return json.loads(Path(self.harbor["record"]).read_text(encoding="utf-8"))

    @property
    def docker_was_asked(self) -> list[list[str]]:
        log = Path(self.docker["record"])
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


@pytest.fixture
def machine(tmp_path_factory, monkeypatch, dataset):
    folder = tmp_path_factory.mktemp("machine")
    made_up = Machine(folder, dataset)
    made_up.write()
    monkeypatch.setenv("GG_TEST_DOCKER", str(folder / "docker.json"))
    monkeypatch.setenv("GG_TEST_HARBOR", str(folder / "harbor.json.plan"))
    monkeypatch.setattr(containers, "DOCKER", [sys.executable, str(TESTS / "fake_docker.py")])
    monkeypatch.setattr(containers, "UV", [sys.executable, str(TESTS / "fake_uv.py")])
    # So that the made-up ones find their plans.
    monkeypatch.setattr(containers, "PASSED", containers.PASSED | {"GG_TEST_DOCKER", "GG_TEST_HARBOR"})
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    return made_up


@pytest.fixture
def repo(tmp_path):
    files = {
        "CLAUDE.md": "Be brief.",
        ".claude/rules/tests.md": "Run the tests.",
        ".claude/settings.json": '{"hooks": {}}',
        "gg-eval.yaml": f"""
agents:
  - {{name: claude, type: claude-code, model: claude-sonnet-5-5}}
  - {{name: browsing, type: claude-code, model: claude-sonnet-5-6, web: true}}
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
  - {{name: graph, type: langgraph, graph: "graph.py:graph"}}
""",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def gg_eval(machine: Machine, repo: Path, *args: str):
    """A run on the user's API key, which the eval never runs without."""
    return without_a_choice(machine, repo, "--run-on", "api-key", *args)


def without_a_choice(machine: Machine, repo: Path, *args: str):
    machine.write()
    return CliRunner().invoke(app, ["run", EVAL, "--repo", str(repo), *args])


def run_json(machine: Machine, repo: Path, *args: str) -> dict:
    result = gg_eval(machine, repo, "--json", *args)
    assert result.exit_code == 0, result.output
    assert result.stdout.count("\n") == 1
    return json.loads(result.stdout)


# What a run asks Harbor for


def test_the_command_and_environment_given_to_harbor(machine, repo, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "a-subscription-token")
    monkeypatch.setenv("PYTHONPATH", "/somewhere/else")
    machine.harbor["trials"] = [trial(1.0)]
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "3")
    assert result.exit_code == 1, result.output
    given = machine.harbor_was_given
    args = given["args"]
    assert args[:9] == [
        "tool",
        "run",
        "--isolated",
        "--no-config",
        "--exclude-newer",
        "2026-11-03T22:57:28Z",
        "--from",
        "harbor==0.23.1.dev202609170426",
        "python",
    ]
    # A copy, with what it imports, alone in its folder.
    assert given["beside_launcher"] == ["harbor_agent.py", "hide_key.py", "stop_on_stdin.py"]
    assert given["launcher"] == containers.LAUNCHER.read_text(encoding="utf-8")
    assert Path(args[9]).name == "harbor_agent.py" and not Path(args[9]).exists()
    run = args[10:]

    def value(flag: str) -> str:
        return run[run.index(flag) + 1]

    assert run[0] == "run"
    assert value("--agent") == "harbor_agent:ClaudeCodeWithRepoFiles"
    assert value("--model") == "anthropic/claude-sonnet-5-5"
    assert (value("--n-attempts"), value("--max-retries"), value("--n-concurrent")) == ("1", "0", "4")
    assert value("--env") == "docker" and "--delete" in run
    kwargs = [run[i + 1] for i, arg in enumerate(run) if arg == "--agent-kwarg"]
    assert kwargs == ['config={"disableAllHooks": true}', "disallowed_tools=WebSearch,WebFetch"]
    assert Path(value("--path")).name == "terminal-bench" and Path(value("--path"), "task-00", "task.toml").is_file()
    picked = [run[i + 1] for i, arg in enumerate(run) if arg == "--include-task-name"]
    assert len(picked) == 3 and all(name.startswith("task-") for name in picked)
    job = Path(value("--jobs-dir")) / value("--job-name")
    assert job.parent == repo / ".gg-eval" / "harbor" and Path(given["cwd"]) == job
    # Questions are never answered for Harbor, so that it can't be told to use the user's host variables.
    assert "--yes" not in run and "-y" not in run
    # The key is passed in the environment alone.
    assert given["env"]["ANTHROPIC_API_KEY"] == KEY
    assert not any(KEY in arg for arg in args)
    assert given["env"]["HARBOR_TELEMETRY"] == "off" and given["env"]["PYTHONUTF8"] == "1"
    # Nor from a .env above where uv keeps Harbor, which could put Claude Code on a subscription.
    assert given["env"]["PYTHON_DOTENV_DISABLED"] == "1"
    # The images are made for nothing else, whatever this computer is.
    assert given["env"]["DOCKER_DEFAULT_PLATFORM"] == "linux/amd64"
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in given["names"] and "PYTHONPATH" not in given["names"]
    # The repository's instructions, laid out as Claude Code's config folder is, and not its settings.
    assert given["staged"] == {"CLAUDE.md": "Be brief.", "rules/tests.md": "Run the tests."}
    assert not Path(given["env"]["GG_EVAL_CLAUDE_FILES"]).exists()
    assert not any(
        KEY in path.read_text(encoding="utf-8", errors="replace") for path in job.rglob("*") if path.is_file()
    )


def test_harbor_and_docker_get_only_what_they_need_of_the_environment(machine, repo, monkeypatch):
    others = {
        "AWS_SECRET_ACCESS_KEY": "made-up-aws",
        "OPENAI_API_KEY": "made-up-openai",
        "GITHUB_TOKEN": "made-up-github",
        "CLAUDE_CODE_OAUTH_TOKEN": "made-up-subscription",
        "ANTHROPIC_AUTH_TOKEN": "made-up-token",
        "ANTHROPIC_CUSTOM_HEADERS": "authorization: made-up",
        "CLAUDE_CODE_EFFORT_LEVEL": "max",
        "PYTHONPATH": "/somewhere/else",
    }
    for name, value in others.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    harbor = machine.harbor_was_given["names"]
    docker = json.loads(Path(machine.docker["record"] + ".names").read_text(encoding="utf-8"))
    for names in (harbor, docker):
        assert not set(others) & set(names)
        assert {"PATH", "HTTPS_PROXY"} <= set(names)
    assert {"ANTHROPIC_API_KEY", "HARBOR_TELEMETRY", "GG_EVAL_CLAUDE_FILES"} <= set(harbor)
    assert "ANTHROPIC_API_KEY" not in docker


def test_an_agent_with_web_access_keeps_it(machine, repo):
    gg_eval(machine, repo, "--agent", "browsing", "--limit", "1")
    run = machine.harbor_was_given["args"]
    assert not any("disallowed_tools" in arg for arg in run) and 'config={"disableAllHooks": true}' in run
    assert run[run.index("--model") + 1] == "anthropic/claude-sonnet-5-6"


def test_with_no_claude_files_none_are_uploaded(machine, repo):
    (repo / "CLAUDE.md").unlink()
    shutil.rmtree(repo / ".claude")
    gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert machine.harbor_was_given["env"]["GG_EVAL_CLAUDE_FILES"] is None


def test_limit_picks_the_same_tasks_every_time(machine, repo):
    picked = []
    for _ in range(2):
        gg_eval(machine, repo, "--agent", "claude", "--limit", "5")
        run = machine.harbor_was_given["args"]
        picked.append([run[i + 1] for i, arg in enumerate(run) if arg == "--include-task-name"])
    assert picked[0] == picked[1] and len(set(picked[0])) == 5
    assert picked[0] != [f"task-{n:02d}" for n in range(5)]


def test_full_runs_every_task(machine, repo):
    result = gg_eval(machine, repo, "--agent", "claude", "--full")
    assert "63 of 63 tasks" in result.output
    run = machine.harbor_was_given["args"]
    picked = [run[i + 1] for i, arg in enumerate(run) if arg == "--include-task-name"]
    assert sorted(picked) == [f"task-{n:02d}" for n in range(TASKS)]


def test_says_what_it_will_do_before_it_starts(machine, repo):
    machine.docker["platform"] = "linux/arm64"
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "2").output
    before = output.split("Harbor is running.")[0]
    assert "Terminal-Bench 4.1 CPU-only: 2 of 63 tasks, on claude (claude-sonnet-5-5)." in before
    assert "Up to about 1.0 GB of images to download the first time.\nA task can take up to 8 hours." in before
    where = "On Apple silicon" if sys.platform == "darwin" else "On this computer"
    assert f"{where} the tasks' images are emulated, so they run slower. The images are made for linux/amd64" in before
    assert "billed to your ANTHROPIC_API_KEY" in before
    assert "Use a separate, low-limit API key: the agent and others on this computer can read it." in before
    assert "where the agent's commands can read it, and does so on Docker's command line" in before
    assert "GB free" not in before


def test_fewer_tasks_run_at_once_when_docker_has_less_memory(machine, repo):
    machine.docker["memory"] = 5 * 2**30
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "3").output
    run = machine.harbor_was_given["args"]
    assert run[run.index("--n-concurrent") + 1] == "2"
    assert (
        "2 tasks run at once, not 4, since Docker has 5 GB of memory and the tasks ask for up to 2 GB each." in output
    )


def test_how_many_tasks_fit_in_dockers_memory():
    assert containers.at_once_in([2048] * 10, 16 * 2**30) == 4
    assert containers.at_once_in([8192, 8192, 2048, 2048], 16 * 2**30) == 2
    assert containers.at_once_in([8192, 2048, 2048, 2048], 16 * 2**30) == 4
    # One at a time at least, even when one task asks for more than there is.
    assert containers.at_once_in([8192], 4 * 2**30) == 1
    assert containers.at_once_in([2048] * 10, None) == 4


def test_says_when_the_disk_may_be_too_small(machine, repo, monkeypatch):
    monkeypatch.setattr(containers.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(100, 95, 5_000_000_000))
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "2").output
    assert "This disk has 5 GB free, and the tasks running at once ask for 20 GB." in output


# Reading Harbor's results


def test_trials_map_to_grades_and_errors(machine, repo):
    machine.harbor["trials"] = [
        trial(1.0),
        trial(1.0),
        trial(0.0),
        # Graded as published: the tests ran on what the agent left when its time ran out.
        trial(0.0, "AgentTimeoutError", "Agent timed out after 900.0 seconds"),
        trial(None, "AgentAuthenticationError", "Command failed (exit 1): claude ...\nstdout: Not logged in"),
        trial(0.0, "ApiUsageLimitError", "Command failed (exit 1)\nYour credit balance is too low"),
        trial(None, "RuntimeError", f"Docker compose command failed for environment main. {KEY}"),
    ]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "8")
    assert result["scores"] == {"correct": 2, "incorrect": 2}
    assert result["graded"] == 4
    assert [error.split(": ", 1)[1] for error in result["errors"]] == [
        "AgentAuthenticationError: Claude Code couldn't sign in with the API key.",
        "ApiUsageLimitError: The API key's usage limit or credit ran out.",
        "RuntimeError: Docker compose command failed for environment main. [ANTHROPIC_API_KEY]",
        # The eighth task.
        "Harbor has no result for it.",
    ]
    assert all(error.startswith("task-") for error in result["errors"])
    assert result["grader"] is None and result["grader_tokens"] is None and result["user_model"] is None
    # Input already counts the cached tokens, as Harbor reports them.
    assert result["agent_tokens"] == 7 * 1500
    assert result["full_run_tokens"] is None
    assert result["eval_tasks"] == TASKS
    assert result["note"].startswith("One attempt at each task")
    assert "This run's Docker engine was linux/amd64." in result["note"] and "Claude Code 2.1.140." in result["note"]
    assert Path(result["log"]).parent == repo / ".gg-eval" / "harbor"


@pytest.mark.parametrize(
    ("kind", "outcome"),
    [
        # By the agent's own doing, which is graded as published.
        ("AgentTimeoutError", "incorrect"),
        ("NonZeroAgentExitCodeError", "incorrect"),
        ("AgentSafetyRefusalError", "incorrect"),
        # Harbor runs the tests after these too, on what an agent that didn't get its try left.
        ("ApiOverloadedError", "error"),
        ("AgentAuthenticationError", "error"),
        ("NetworkConnectionError", "error"),
        ("VerifierTimeoutError", "error"),
        ("SomethingNewError", "error"),
    ],
)
def test_which_failures_are_graded(machine, repo, kind, outcome):
    machine.harbor["trials"] = [trial(0.0, kind, "It ended.")]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    assert [task["outcome"] for task in result["tasks"]] == [outcome]


def test_a_result_says_what_other_runs_results_do(machine, repo, order):
    machine.harbor["trials"] = [trial(1.0), trial(0.0), trial(None, "RuntimeError", "No."), trial(0.5)]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "5")
    # In the order they were picked in. Any reward counts as solved, as on the leaderboard.
    assert result["tasks"] == [
        {"id": order[0], "outcome": "correct"},
        {"id": order[1], "outcome": "incorrect"},
        {"id": order[2], "outcome": "error"},
        {"id": order[3], "outcome": "correct"},
        {"id": order[4], "outcome": "error"},
    ]
    assert result["graded"] == 3 and len(result["errors"]) == 2 and result["likely"]
    assert (result["agent_type"], result["agent_model"]) == ("claude-code", "claude-sonnet-5-5")
    assert result["eval_version"] == "4.1.0" and result["gg_eval_version"] == version("gg-eval")
    # The same shape as a kept result has, which is what the desktop app reads.
    assert set(result) == set(Result.__dataclass_fields__) - {"correct", "incorrect", "not_attempted"} | {
        "scores",
        "graded",
        "likely",
        "full_run_tokens",
    }


def test_progress_is_told_as_each_task_ends(machine, repo):
    machine.harbor |= {"trials": [trial(1.0), trial(0.0), trial(None, "RuntimeError", "No.")], "task_ms": 1300}
    said = gg_eval(machine, repo, "--agent", "claude", "--limit", "3", "--json", "--progress")
    assert said.exit_code == 0, said.output
    start, *tasks, result = [json.loads(line) for line in said.stdout.splitlines()]
    assert start == {"event": "start", "eval": EVAL, "agent": "claude", "tasks": 3}
    assert [task["done"] for task in tasks] == [1, 2, 3]
    assert tasks[-1] == {"event": "task", "done": 3, "tasks": 3, "correct": 1, "incorrect": 1, "errors": 1}
    # As they end, which the desktop app shows, and not all of them in the end.
    assert tasks[0]["correct"] + tasks[0]["incorrect"] + tasks[0]["errors"] == 1
    assert result["event"] == "result" and result["graded"] == 2


def test_a_run_goes_on_when_nobody_reads_its_progress(machine, repo):
    def gone(event: dict) -> None:
        raise BrokenPipeError

    machine.harbor["trials"] = [trial(1.0)]
    machine.write()
    result = run_eval(EVAL, "claude", repo=repo, grader=None, limit=1, run_on="api-key", progress=gone)
    assert result.correct == 1


# Showing a run


def _line(**said) -> str:
    return json.dumps(said) + "\n"


STREAM = (
    _line(type="system", subtype="init", cwd="/app")
    + "Not JSON, as a warning would be.\n"
    + _line(
        type="assistant",
        message={
            "content": [
                {"type": "text", "text": "I'll look."},
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": f"ls /app/src; echo {KEY}"}},
            ]
        },
    )
    + _line(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "main.py"}]})
    + _line(type="result", result="Done, in /app/src.", total_cost_usd=0.01, usage={"input_tokens": 3})
)


def show(repo: Path, *args: str) -> dict:
    result = CliRunner().invoke(app, ["show", "--repo", str(repo), "--json", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_show_has_what_the_agent_did_and_what_the_tests_said(machine, repo, order):
    files = {"agent/claude-code.txt": STREAM, "verifier/test-stdout.txt": "x" * 30_000 + "\n1 failed"}
    machine.harbor["trials"] = [
        trial(0.0, "AgentTimeoutError", "Agent execution timed out after 900 seconds") | {"files": files},
        trial(None, "ApiOverloadedError"),
    ]
    log = run_json(machine, repo, "--agent", "claude", "--limit", "3")["log"]
    run = show(repo, log)
    assert (run["log"], run["eval"], run["agent"]) == (log, EVAL, "claude")
    first, second, third = run["tasks"]
    assert (first["id"], first["epoch"], first["outcome"], first["left_out"]) == (order[0], 1, "incorrect", False)
    assert first["input"] == {"text": f"Do {order[0]}.", "cut": False}
    assert first["answer"] == {"text": "Done, in ./src.", "cut": False} and first["target"] is None
    assert first["steps_recorded"] and not first["steps_cut"] and not first["steps_not_kept"]
    called, answered = first["steps"]
    assert called["text"]["text"] == "I'll look." and called["tool_calls"][0]["name"] == "Bash"
    assert "[ANTHROPIC_API_KEY]" in called["tool_calls"][0]["arguments"]["text"] and KEY not in json.dumps(run)
    assert (answered["tool"], answered["text"]["text"]) == ("Bash", "main.py")
    # The end of what the tests printed, where they say what failed.
    said = first["score"]["explanation"]
    assert said["cut"] and said["text"].endswith("1 failed") and len(said["text"]) == 20_000
    assert first["score"]["value"]["text"] == "0.0"
    assert first["error"]["text"] == "AgentTimeoutError: Agent execution timed out after 900 seconds"
    assert first["tokens"] == {"claude-sonnet-5-5": 1500}
    assert second["outcome"] == "error" and second["error"]["text"].startswith("ApiOverloadedError")
    assert second["score"] is None and second["steps"] == [] and second["answer"] is None
    assert third["outcome"] == "error" and third["error"]["text"] == "Harbor has no result for it."

    assert show(repo, Path(log).name, "--task", order[0], "--epoch", "1")["tasks"] == [first]
    printed = CliRunner().invoke(app, ["show", "--repo", str(repo), log]).output
    assert f"Task {order[0]}: incorrect" in printed and "Calls Bash" in printed
    for wrong in (["--task", "no-such-task"], ["--task", order[0], "--epoch", "2"]):
        refused = CliRunner().invoke(app, ["show", "--repo", str(repo), log, *wrong])
        assert refused.exit_code == 1 and "The run has no task" in refused.output


def test_show_without_the_downloaded_tasks_leaves_out_the_question(machine, repo):
    machine.harbor["trials"] = [trial(1.0)]
    log = run_json(machine, repo, "--agent", "claude", "--limit", "1")["log"]
    shutil.rmtree(containers.store.cache_folder("datasets"))
    [task] = show(repo, log)["tasks"]
    assert task["input"] is None and task["outcome"] == "correct" and not task["steps_recorded"]


def test_show_reads_only_finished_runs_in_the_repository(machine, repo, tmp_path_factory):
    machine.harbor["trials"] = [trial(1.0)]
    job = Path(run_json(machine, repo, "--agent", "claude", "--limit", "1")["log"])
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "job"
    shutil.copytree(job, elsewhere)
    unfinished = job.with_name("unfinished")
    shutil.copytree(job, unfinished)
    (unfinished / "result.json").write_text("{}", encoding="utf-8")
    wrong = [str(elsewhere), str(job.parent), str(job / ".." / job.name), str(unfinished), "no-such-run"]
    if sys.platform != "win32":
        (job.parent / "link").symlink_to(elsewhere, target_is_directory=True)
        wrong.append(str(job.parent / "link"))
    for log in wrong:
        result = CliRunner().invoke(app, ["show", "--repo", str(repo), "--json", log])
        assert result.exit_code == 1 and result.stdout == "", log


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_show_follows_no_link_that_a_task_made(machine, repo, tmp_path):
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "claude-code.txt").write_text(STREAM, encoding="utf-8")
    (secret / "test-stdout.txt").write_text("private", encoding="utf-8")
    machine.harbor["trials"] = [trial(1.0)]
    log = run_json(machine, repo, "--agent", "claude", "--limit", "1")["log"]
    [folder] = [path for path in Path(log).iterdir() if path.is_dir()]
    (folder / "agent").symlink_to(secret, target_is_directory=True)
    (folder / "verifier").mkdir()
    (folder / "verifier" / "test-stdout.txt").symlink_to(secret / "test-stdout.txt")
    [task] = show(repo, log)["tasks"]
    assert task["steps"] == [] and task["score"]["explanation"] is None


def test_printed_for_a_person(machine, repo):
    machine.harbor["trials"] = [trial(1.0 if n % 2 else 0.0) for n in range(4)]
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "4")
    assert result.exit_code == 0, result.output
    assert "2 of 4 correct, 2 wrong\n" in result.output
    assert "Checked by the eval itself." in result.output
    assert "Tokens: agent 6,000\n" in result.output
    assert "All 63 tasks would take about 94,500 tokens." in result.output
    assert "grader" not in result.output.lower()


def test_no_tokens_when_none_were_reported(machine, repo):
    machine.harbor["trials"] = [trial(1.0, tokens=None)]
    assert run_json(machine, repo, "--agent", "claude", "--limit", "1")["agent_tokens"] is None


def test_tokens_are_unknown_when_any_trials_are_and_errors_say_no_more_than_they_should(machine, repo, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-made-up-openai-key")
    machine.harbor["trials"] = [
        trial(1.0),
        trial(0.0, tokens=None),
        trial(None, "RuntimeError", ""),
        trial(None, "RuntimeError", "pip from https://someone:hunter22@pypi.example failed with sk-made-up-openai-key"),
    ]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "4")
    assert result["agent_tokens"] is None
    assert result["errors"][0].endswith("RuntimeError: A task failed without saying why.")
    assert "hunter22" not in result["errors"][1] and "sk-made-up-openai-key" not in result["errors"][1]
    assert "[OPENAI_API_KEY]" in result["errors"][1]


def test_a_job_folder_is_read_as_someone_elses_writing(machine, repo):
    machine.harbor["trials"] = [trial(1.0)]
    job = Path(run_json(machine, repo, "--agent", "claude", "--limit", "1")["log"])
    about = json.loads((job / "gg-eval.json").read_text(encoding="utf-8"))

    def listed(**changed) -> list:
        (job / "gg-eval.json").write_text(json.dumps(about | changed), encoding="utf-8")
        return json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)

    [shown] = listed(agent="cl\x1b[2Jaude\nx")
    assert shown["agent"] == "cl [2Jaude x"
    assert listed(tasks=[1]) == [] and listed(tasks=["task-01"] * 2) == [] and listed(agent=None) == []


def test_run_and_results_agree(machine, repo):
    assert CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout.strip() == "[]"
    machine.harbor["trials"] = [trial(1.0), trial(0.0)]
    first = run_json(machine, repo, "--agent", "claude", "--limit", "2")
    machine.harbor["trials"] = [trial(0.0)]
    second = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    listed = CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"])
    assert json.loads(listed.stdout) == [second, first]
    lines = CliRunner().invoke(app, ["results", "--repo", str(repo)]).output.splitlines()
    assert [line.split("  ", 1)[1].split()[:6] for line in lines] == [
        ["terminal_bench_4_1_cpu", "claude", "0", "of", "1", "correct,"],
        ["terminal_bench_4_1_cpu", "claude", "1", "of", "2", "correct,"],
    ]


def test_results_leaves_out_what_is_not_a_finished_run(machine, repo, monkeypatch):
    machine.harbor["trials"] = [trial(1.0)]
    run = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    job = Path(run["log"])
    harbor = job.parent
    (harbor / "notes.txt").write_text("junk", encoding="utf-8")
    (harbor / "no-gg-eval-json").mkdir()
    (harbor / "no-gg-eval-json" / "result.json").write_text("{}", encoding="utf-8")
    unfinished = harbor / "unfinished"
    shutil.copytree(job, unfinished)
    (unfinished / "result.json").write_text(
        '{"started_at": "2026-12-20T09:30:00", "finished_at": null}', encoding="utf-8"
    )
    bad = harbor / "bad-json"
    shutil.copytree(job, bad)
    (bad / "gg-eval.json").write_text("{not json", encoding="utf-8")
    other = harbor / "other-eval"
    shutil.copytree(job, other)
    (other / "gg-eval.json").write_text(json.dumps({"eval": "bfcl", "agent": "claude", "tasks": []}), encoding="utf-8")
    assert json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout) == [run]


def test_a_trial_result_that_cannot_be_read_is_an_error(machine, repo, monkeypatch):
    machine.harbor["trials"] = [trial(1.0), trial(1.0)]
    run = run_json(machine, repo, "--agent", "claude", "--limit", "2")
    [first, second] = sorted(p for p in Path(run["log"]).iterdir() if p.is_dir())
    (first / "result.json").write_text("{cut short", encoding="utf-8")
    (second / "result.json").write_text(json.dumps({"padding": "x" * 2000}), encoding="utf-8")
    monkeypatch.setattr(containers, "MOST_RESULT_BYTES", 1000)
    [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
    assert listed["scores"] == {"correct": 0, "incorrect": 0}
    assert [error.split(":")[1] for error in listed["errors"][:2]] == [" Harbor's result.json can't be read."] * 2


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_results_reads_nothing_through_a_link(machine, repo, tmp_path_factory):
    machine.harbor["trials"] = [trial(1.0)]
    run = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    job = Path(run["log"])
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    shutil.copytree(job, elsewhere / "job")
    (job.parent / "linked-job").symlink_to(elsewhere / "job", target_is_directory=True)
    [trial_folder] = [p for p in job.iterdir() if p.is_dir()]
    (trial_folder / "result.json").unlink()
    (trial_folder / "result.json").symlink_to(elsewhere / "job" / trial_folder.name / "result.json")
    [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
    assert listed["log"] == str(job) and listed["graded"] == 0
    assert listed["errors"][0].endswith("Harbor's result.json can't be read.")


# Before anything starts


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"DOCKER": ["gg-eval-no-such-docker"]}, "No `docker` command found."),
        ({"stopped": True}, "Docker isn't running, or gg-eval can't reach it"),
        ({"no_compose": True}, "Harbor needs Docker Compose"),
        ({"UV": ["gg-eval-no-such-uv"]}, "No `uv` command found."),
    ],
)
def test_what_is_missing_is_said_before_anything_starts(machine, repo, monkeypatch, change, said):
    for name, value in change.items():
        if name.isupper():
            monkeypatch.setattr(containers, name, value)
        else:
            machine.docker[name] = value
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert "Terminal-Bench 4.1 CPU-only can't run yet:" in result.output and said in result.output
    assert not Path(machine.harbor["record"]).exists()
    assert not list(containers.store.cache_folder("datasets").glob("*"))
    if "docker" in said:
        assert "Colima" in result.output and "Podman" in result.output


def test_all_that_is_missing_is_said_at_once(machine, repo, monkeypatch):
    monkeypatch.setattr(containers, "UV", ["gg-eval-no-such-uv"])
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "1").output
    assert "No `uv` command found." in output and "ANTHROPIC_API_KEY" in output


# What it runs on: never a subscription


def test_nothing_starts_until_the_user_chose_what_it_runs_on(machine, repo):
    [e] = [e for e in load_catalog() if e.id == EVAL]
    assert e.could_look_adversarial
    result = without_a_choice(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1
    assert "never runs it on a Claude or ChatGPT subscription. " + e.could_look_adversarial in result.output
    assert "--run-on api-key" in result.output
    assert machine.docker_was_asked == [] and not Path(machine.harbor["record"]).exists()


@pytest.mark.parametrize(
    ("choice", "said"),
    [
        (["--run-on", "local"], "claude is a Claude Code agent, which can't use a model on this computer."),
        (["--run-on", "api-key", "--agent-on", "sign-in"], "on Claude Code's own sign-in, which can be a Claude"),
    ],
)
def test_it_runs_on_nothing_but_an_api_key(machine, repo, choice, said):
    result = without_a_choice(machine, repo, "--agent", "claude", "--limit", "1", *choice)
    assert result.exit_code == 1 and said in result.output
    assert machine.docker_was_asked == [] and not Path(machine.harbor["record"]).exists()


def test_an_eval_without_the_mark_has_no_sign_in_in_a_container_either(machine, repo, monkeypatch):
    unmarked = [e.model_copy(update={"could_look_adversarial": None}) for e in load_catalog()]
    monkeypatch.setattr("gg_eval.run.load_catalog", lambda: unmarked)
    result = without_a_choice(machine, repo, "--agent", "claude", "--limit", "1", "--agent-on", "sign-in")
    assert result.exit_code == 1 and "where Claude Code has no sign-in. Use --agent-on api-key." in result.output
    assert not Path(machine.harbor["record"]).exists()
    machine.harbor["trials"] = [trial(1.0)]
    result = without_a_choice(machine, repo, "--agent", "claude", "--limit", "1", "--json")
    assert json.loads(result.stdout)["paid_by"] == {"agent": "api_key"}


@pytest.mark.parametrize(
    ("environment", "said"),
    [
        ({"ANTHROPIC_API_KEY": ""}, "ANTHROPIC_API_KEY isn't set."),
        ({"ANTHROPIC_API_KEY": "", "CLAUDE_CODE_OAUTH_TOKEN": "made-up"}, "ANTHROPIC_API_KEY isn't set."),
        ({"ANTHROPIC_API_KEY": "sk-ant-oat01-made-up"}, "holds a sign-in to a Claude plan, not an API key."),
        ({"ANTHROPIC_BASE_URL": "http://127.0.0.1:3456"}, "ANTHROPIC_BASE_URL is set to another address"),
    ],
)
def test_a_key_that_is_not_one_for_anthropics_api_is_refused_as_everywhere(
    machine, repo, monkeypatch, environment, said
):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    shared = claude_codex.agent_key_problem()
    assert shared and said in shared
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and f"- {shared}" in result.output
    assert not Path(machine.harbor["record"]).exists()
    assert check(machine, repo)["key_problem"] == shared


def test_a_key_left_in_the_dotenv_for_its_address_is_said_to_be(machine, repo, monkeypatch, tmp_path_factory):
    here = tmp_path_factory.mktemp("here")
    (here / ".env").write_text(
        f"ANTHROPIC_API_KEY={KEY}\nANTHROPIC_BASE_URL=https://gateway.example.com\n", encoding="utf-8"
    )
    monkeypatch.chdir(here)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr("gg_eval.dotenv_keys.left_out", {})
    why = "ANTHROPIC_API_KEY isn't set. The .env has ANTHROPIC_API_KEY next to ANTHROPIC_BASE_URL."
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and why in result.output and KEY not in result.output
    checked = check(machine, repo)
    assert why in checked["key_problem"]
    assert not Path(machine.harbor["record"]).exists()


def test_a_model_of_another_providers_never_gets_the_key(machine, repo):
    agents = repo / "gg-eval.yaml"
    text = agents.read_text(encoding="utf-8")
    agents.write_text(text.replace("claude-sonnet-5-5", "openrouter/some-model"), encoding="utf-8")
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "isn't the name of a model that gg-eval can give to Claude Code" in result.output
    assert not Path(machine.harbor["record"]).exists()


def test_the_result_says_what_it_ran_on_and_who_paid(machine, repo):
    machine.harbor["trials"] = [trial(1.0)]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    assert (result["run_on"], result["agent_on"], result["paid_by"]) == ("api-key", "api-key", {"agent": "api_key"})
    about = Path(result["log"], "gg-eval.json")
    # From someone else's folder, only what it can be.
    said = json.loads(about.read_text(encoding="utf-8"))
    about.write_text(json.dumps(said | {"run_on": "a plan", "paid_by": {"agent": "me"}}), encoding="utf-8")
    [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
    assert listed["run_on"] is None and listed["paid_by"] == {} and listed["agent_on"] == "api-key"


def test_only_api_keys_come_from_a_dotenv_file(machine, repo, monkeypatch, tmp_path_factory):
    here = tmp_path_factory.mktemp("here")
    monkeypatch.chdir(here)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    for name in ("DOCKER_HOST", "HTTPS_PROXY"):
        monkeypatch.delenv(name, raising=False)
    lines = [f"ANTHROPIC_API_KEY={KEY}", "DOCKER_HOST=tcp://elsewhere.example", "HTTPS_PROXY=http://elsewhere.example"]
    (here / ".env").write_text("\n".join([*lines, "CLAUDE_FORCE_OAUTH=1"]), encoding="utf-8")
    gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    given = machine.harbor_was_given
    assert given["env"]["ANTHROPIC_API_KEY"] == KEY
    assert not {"DOCKER_HOST", "HTTPS_PROXY", "CLAUDE_FORCE_OAUTH"} & set(given["names"])


@pytest.mark.parametrize("agent", ["bot", "graph"])
def test_only_claude_code_agents_can_run_it(machine, repo, agent):
    # Without having them look at the agent's code first.
    result = without_a_choice(machine, repo, "--agent", agent, "--limit", "1")
    assert result.exit_code == 1
    assert "Only Claude Code agents can run container evals so far" in result.output
    assert machine.docker_was_asked == [] and not Path(machine.harbor["record"]).exists()


def test_the_catalog_says_what_to_know_before_a_run():
    listed = json.loads(CliRunner().invoke(app, ["catalog", "--json"]).stdout)
    said = {e["id"]: e["before_run"] for e in listed}
    about = said.pop(EVAL)
    assert "a separate, low-limit API key" in about["what"] and "the agent" in about["what"]
    assert "container" in about["why"] and "command line" in about["why"]
    assert set(said.values()) == {None}


def test_suggest_says_which_agents_can_run_it(repo):
    from gg_eval.agents import load_agent

    [e] = [e for e in load_catalog() if e.id == EVAL]
    assert cant_run(e) is None
    assert cant_run(e, load_agent(repo, "claude")) is None
    assert cant_run(e, load_agent(repo, "bot")) == (
        "Only Claude Code agents can run container evals so far, and bot is a python agent"
    )


@pytest.mark.parametrize(("option", "said"), [("--grader", "without a grader"), ("--user-model", "no customer")])
def test_options_for_other_evals_are_refused(machine, repo, option, said):
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1", option, "openai/gpt-4.1")
    assert result.exit_code == 1 and said in result.output
    assert machine.docker_was_asked == []


# Starting and stopping Harbor


def test_harbor_that_fails_to_start(machine, repo):
    machine.harbor["exit"] = 2
    machine.harbor["finish"] = False
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "Harbor stopped with exit code 2." in result.output
    assert "job.log" in result.output


def test_tasks_that_cannot_be_downloaded(machine, repo):
    machine.harbor["download_exit"] = 1
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "Harbor couldn't download Terminal-Bench 4.1 CPU-only." in result.output
    assert not list(containers.store.cache_folder("datasets").glob("*"))
    assert not Path(machine.harbor["record"]).exists()


def test_harbor_that_finishes_without_a_result(machine, repo):
    machine.harbor["finish"] = False
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "Harbor finished without the job's result" in result.output


def _when_started(repo: Path, then) -> threading.Thread:
    def wait() -> None:
        for _ in range(600):
            if list((repo / ".gg-eval" / "harbor").glob("*/started")):
                return then()
            time.sleep(0.05)

    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    return thread


def test_ctrl_c_asks_harbor_to_stop_once(machine, repo):
    machine.harbor |= {"wait": True, "running": ["task-01"]}
    _when_started(repo, _thread.interrupt_main)
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "Stopped before the end." in result.output
    assert "removing their containers" in result.output
    assert Path(machine.harbor["record"] + ".stopped").read_text() == "stop\n"
    # Harbor removed its containers itself.
    assert not any(asked[1:2] == ["rm"] for asked in machine.docker_was_asked)
    assert CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout.strip() == "[]"


@pytest.mark.skipif(sys.platform == "win32", reason="the desktop app stops the engine another way on Windows")
def test_sigterm_asks_harbor_to_stop(machine, repo):
    machine.harbor |= {"wait": True}
    main = threading.main_thread().ident or 0
    before = signal.getsignal(signal.SIGTERM)
    _when_started(repo, lambda: signal.pthread_kill(main, signal.SIGTERM))
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "Stopped before the end." in result.output
    assert Path(machine.harbor["record"] + ".stopped").read_text() == "stop\n"
    assert signal.getsignal(signal.SIGTERM) == before


def test_harbor_that_will_not_stop_is_stopped_and_its_containers_removed(machine, repo, monkeypatch):
    monkeypatch.setattr(containers, "STOP_WAIT_S", 1)
    machine.harbor |= {"wait": True, "ignore_stop": True, "running": ["task-01", "Task.02"]}
    machine.docker["projects"] = {
        "container": [["task-01__run0000__env", "c1"], ["task-02__run0001__env", "c2"], ["someone-else", "c3"]],
        "network": [["task-01__run0000__env", "n1"]],
        "volume": [["someone-else", "v1"]],
    }
    _when_started(repo, _thread.interrupt_main)
    started = time.monotonic()
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert time.monotonic() - started < 60
    assert result.exit_code == 1 and "Stopped before the end." in result.output
    removed = [asked for asked in machine.docker_was_asked if asked[1:2] == ["rm"]]
    assert removed == [["container", "rm", "--force", "c1", "c2"], ["network", "rm", "--force", "n1"]]


def test_compose_project_names_are_made_as_harbor_makes_them():
    assert containers._project("Fix.Git__AbC__env") == "fix-git__abc__env"
    assert containers._project("_odd__x") == "0_odd__x"


# Commands found where they should be


def _program(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / (f"{name}.EXE" if sys.platform == "win32" else name)
    program.write_text("", encoding="utf-8")
    program.chmod(0o755)
    return program


def test_commands_are_found_as_the_users_own_claude_code_is(tmp_path, monkeypatch):
    """By the same rules: nothing of the repository's, of one around it or of a Node.js project's."""
    around = tmp_path / "around"
    repo = around / "inner"
    installed = _program(tmp_path / "installed" / "bin", "gg-tool")
    (around / ".git").mkdir(parents=True)
    theirs = [repo / "bin", around / "bin", tmp_path / "other" / "node_modules" / ".bin"]
    for folder in theirs:
        _program(folder, "gg-tool")
    if sys.platform != "win32":
        # A folder and a program that are links into the repository.
        (tmp_path / "linked").symlink_to(repo / "bin", target_is_directory=True)
        (tmp_path / "links").mkdir()
        (tmp_path / "links" / "gg-tool").symlink_to(repo / "bin" / "gg-tool")
        theirs += [tmp_path / "linked", tmp_path / "links"]
    capitals = Path(str(tmp_path), "AROUND", "INNER", "BIN")
    if capitals.exists():
        theirs.append(capitals)
    claude_codex.for_agents_of(repo)
    monkeypatch.chdir(tmp_path)
    path = ["", "installed/bin", *map(str, theirs)]
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    assert containers.find(["gg-tool"]) is None
    kept = containers.safe_path([]).split(os.pathsep)
    # A link to a program is only told from the program.
    assert set(kept) <= {str(tmp_path / "links"), ""}
    monkeypatch.setenv("PATH", os.pathsep.join([*path, str(installed.parent)]))
    [found, flag] = containers.find(["gg-tool", "--flag"]) or ["", ""]
    assert (Path(found).samefile(installed), flag) == (True, "--flag")
    # Its folder comes first, for what finds it by name.
    assert containers.safe_path([found]).split(os.pathsep)[0] == str(installed.parent)
    # A command given in full is kept.
    assert containers.find([sys.executable, "x.py"]) == [sys.executable, "x.py"]


@pytest.mark.skipif(sys.platform == "win32", reason="the made-up docker is a shell script")
def test_what_gg_eval_runs_looks_for_commands_where_find_does(machine, repo, tmp_path_factory, monkeypatch):
    elsewhere = tmp_path_factory.mktemp("installed") / "bin"
    here = tmp_path_factory.mktemp("here")
    monkeypatch.chdir(here)
    docker = _program(elsewhere, "docker")
    docker.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{TESTS / "fake_docker.py"}" "$@"\n', encoding="utf-8")
    _program(repo / "bin", "docker")
    monkeypatch.setenv("PATH", os.pathsep.join(["bin", str(repo / "bin"), "", str(elsewhere), "/usr/bin:/bin"]))
    monkeypatch.setattr(containers, "DOCKER", ["docker"])
    gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    # Harbor runs `docker` by name, from the PATH it is given.
    path = machine.harbor_was_given["env"]["PATH"].split(os.pathsep)
    assert path[0] == str(elsewhere)
    assert "bin" not in path and "" not in path and str(repo / "bin") not in path and "/usr/bin" in path


def test_commands_are_run_by_their_full_paths(machine, repo, monkeypatch):
    calls = []
    real_run = subprocess.run

    def run(command, *args, **kwargs):
        calls.append(command)
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(containers.subprocess, "run", run)
    gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert calls and all(Path(command[0]).is_absolute() for command in calls)
    assert any("download" in command for command in calls) and any("info" in command for command in calls)


# The API key in Harbor's files


def test_the_key_is_taken_out_of_harbors_files_after_it_is_stopped(machine, repo, monkeypatch, tmp_path_factory):
    monkeypatch.setattr(containers, "STOP_WAIT_S", 1)
    outside = tmp_path_factory.mktemp("outside") / "kept.txt"
    outside.write_text(f"not gg-eval's to change: {KEY}", encoding="utf-8")
    machine.harbor |= {
        "wait": True,
        "ignore_stop": True,
        "running": ["task-01"],
        "files": {
            "job.log": f"Command failed: claude ... ANTHROPIC_API_KEY={KEY}\n",
            "task-01__run0000/exception.txt": f"stdout: {KEY}",
            "task-01__run0000/agent/sessions/projects/app/1.jsonl": f'{{"env": "{KEY}"}}',
            "task-01__run0000/agent/image.bin": f"\0\1{KEY}",
        },
        # Links need extra rights on Windows.
        "links": {} if sys.platform == "win32" else {"task-01__run0000/agent/link.txt": str(outside)},
    }
    _when_started(repo, _thread.interrupt_main)
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert "Stopped before the end." in result.output
    [job] = [found.parent for found in (repo / ".gg-eval" / "harbor").glob("*/gg-eval.json")]
    for name in ("job.log", "task-01__run0000/exception.txt", "task-01__run0000/agent/sessions/projects/app/1.jsonl"):
        text = (job / name).read_text(encoding="utf-8")
        assert KEY not in text and "[ANTHROPIC_API_KEY]" in text
    assert outside.read_text(encoding="utf-8").endswith(KEY)
    assert KEY.encode() in (job / "task-01__run0000/agent/image.bin").read_bytes()
    assert "Your API key may be in these files" in result.output and "image.bin" in result.output
    assert KEY not in result.output


def test_a_path_is_shown_whole_with_nothing_a_terminal_acts_on():
    folder = "a" * 400
    # An escape sequence, a new line, text that runs backwards, and a byte that isn't UTF-8, as Python reads one.
    name = "\x1b[2J\x1b]0;title\x07\r\n\u202egnp\udc80 é.bin"
    shown = containers._visible(Path(folder, name))
    assert shown == str(Path(folder, "NAME")).replace("NAME", r"\x1b[2J\x1b]0;title\x07\r\n\u202egnp\udc80 é.bin")
    assert shown.isprintable()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such names")
def test_a_file_that_a_container_named_cannot_change_the_terminal(machine, repo, monkeypatch):
    monkeypatch.setattr(containers, "STOP_WAIT_S", 1)
    folder = "task-01__run0000/agent"
    names = [f"{folder}/\x1b[2J\x1b[1;31mgone\n.bin", f"{folder}/{KEY}.bin"]
    files = {name: f"\0{KEY}" for name in names}
    machine.harbor |= {"wait": True, "ignore_stop": True, "running": ["task-01"], "files": files}
    machine.docker["projects"] = {"container": [["task-01__run0000__env", "c1"], ["task-01__x", "\x1b[2J --all"]]}
    _when_started(repo, _thread.interrupt_main)
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "1").output
    assert r"/agent/\x1b[2J\x1b[1;31mgone\n.bin" in output and "/agent/[ANTHROPIC_API_KEY].bin" in output
    assert "\x1b" not in output and KEY not in output
    # Nor is anything but an id given to Docker.
    assert ["container", "rm", "--force", "c1"] in machine.docker_was_asked


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="folders and files that can't be read or written"
)
def test_a_file_that_cannot_be_changed_is_named_and_does_not_stop_the_rest(tmp_path):
    from gg_eval import hide_key

    for folder in ("locked", "unreadable", "open"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "job.log").write_text(KEY, encoding="utf-8")
    (tmp_path / "open" / "secret.txt").write_text(KEY, encoding="utf-8")
    (tmp_path / "open" / "secret.txt").chmod(0)
    (tmp_path / "locked").chmod(0o555)
    (tmp_path / "unreadable").chmod(0)
    try:
        left = hide_key.hide_key(tmp_path, KEY)
    finally:
        for folder in ("locked", "unreadable"):
            (tmp_path / folder).chmod(0o755)
        (tmp_path / "open" / "secret.txt").chmod(0o644)
    assert sorted(left) == [tmp_path / "locked" / "job.log", tmp_path / "open" / "secret.txt", tmp_path / "unreadable"]
    assert (tmp_path / "open" / "job.log").read_text(encoding="utf-8") == "[ANTHROPIC_API_KEY]"


def test_hiding_the_key_leaves_alone_what_it_cannot_read_whole(tmp_path, monkeypatch):
    from gg_eval import hide_key

    (tmp_path / "small.txt").write_text(f"a {KEY} b {KEY}", encoding="utf-8")
    (tmp_path / "large.txt").write_text(f"{KEY} " * 10, encoding="utf-8")
    (tmp_path / "clean.txt").write_text("nothing here", encoding="utf-8")
    (tmp_path / "small.txt").chmod(0o640)
    monkeypatch.setattr(hide_key, "MOST_BYTES", 200)
    assert hide_key.hide_key(tmp_path, KEY) == [tmp_path / "large.txt"]
    assert (tmp_path / "small.txt").read_text(encoding="utf-8") == "a [ANTHROPIC_API_KEY] b [ANTHROPIC_API_KEY]"
    if sys.platform != "win32":
        assert (tmp_path / "small.txt").stat().st_mode & 0o777 == 0o640
    assert sorted(path.name for path in tmp_path.iterdir()) == ["clean.txt", "large.txt", "small.txt"]
    # Too short to be a key, and would be found everywhere.
    assert hide_key.hide_key(tmp_path, "a") == []
    assert (tmp_path / "clean.txt").read_text(encoding="utf-8") == "nothing here"


# When gg-eval itself is stopped, as the desktop app does

RUN_WITH_FAKES = """
import json, sys
from gg_eval import containers
from gg_eval.cli import app

given = json.loads(sys.argv[1])
containers.UV, containers.DOCKER = given["uv"], given["docker"]
containers.PASSED = containers.PASSED | {"GG_TEST_DOCKER", "GG_TEST_HARBOR"}
tasks = tuple(containers.Needs(**task) for task in given["dataset"].pop("tasks"))
containers.EVALS[given["eval"]] = containers.Dataset(**given["dataset"], tasks=tasks)
app(args=given["args"], prog_name="gg-eval")
"""


def _start(machine: Machine, repo: Path, output, *args: str, **options) -> subprocess.Popen:
    """gg-eval in a process of its own, once its Harbor has started."""
    machine.write()
    given = {
        "uv": containers.UV,
        "docker": containers.DOCKER,
        "eval": EVAL,
        "dataset": dataclasses.asdict(containers.EVALS[EVAL]),
        "args": ["run", EVAL, "--repo", str(repo), "--agent", "claude", "--run-on", "api-key", "--limit", "1", *args],
    }
    process = subprocess.Popen(
        [sys.executable, "-c", RUN_WITH_FAKES, json.dumps(given)], stdout=output, stderr=output, **options
    )
    for _ in range(600):
        if list((repo / ".gg-eval" / "harbor").glob("*/started")):
            return process
        if process.poll() is not None:
            break
        time.sleep(0.05)
    process.kill()
    pytest.fail("Harbor didn't start: " + Path(output.name).read_text())


@pytest.mark.parametrize("how", ["asked", "gone"])
def test_a_run_stops_when_its_standard_input_says_so(machine, repo, how, tmp_path):
    """As the desktop app stops it, on Windows too."""
    machine.harbor |= {"wait": True, "teardown_s": 2}
    with open(tmp_path / "gg-eval.txt", "wb") as output:
        process = _start(machine, repo, output, "--stop-on-stdin", stdin=subprocess.PIPE)
        assert process.stdin
        time.sleep(1.2)
        assert process.poll() is None
        if how == "asked":
            process.stdin.write(b"stop\n")
            process.stdin.flush()
        else:
            process.stdin.close()
        # It waits for Harbor to have removed its containers.
        assert process.wait(timeout=30) == 1
    record = machine.harbor["record"]
    assert Path(f"{record}.stopped").read_text() == "stop\n" and Path(f"{record}.torn-down").exists()
    if how == "asked":
        said = (tmp_path / "gg-eval.txt").read_text(encoding="utf-8")
        assert "Stopping. Harbor is ending its tasks" in said and "Stopped before the end." in said


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signals to send")
@pytest.mark.parametrize("how", ["killed", "asked, then killed"])
def test_harbor_removes_its_containers_when_gg_eval_is_killed(machine, repo, how, tmp_path):
    machine.harbor |= {"wait": True, "teardown_s": 2}
    with open(tmp_path / "gg-eval.txt", "wb") as output:
        # In a session of its own, as the desktop app starts it, so that stopping its group stops nothing else here.
        process = _start(machine, repo, output, start_new_session=True)
        try:
            if how == "killed":
                os.kill(process.pid, signal.SIGKILL)
            else:
                os.killpg(process.pid, signal.SIGTERM)
                time.sleep(0.5)
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=20)
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
    record = Path(machine.harbor["record"])
    for _ in range(200):
        if Path(f"{record}.torn-down").exists():
            break
        time.sleep(0.05)
    # Harbor was asked to stop once, by gg-eval or by gg-eval going away, and finished removing its containers.
    assert Path(f"{record}.stopped").read_text() == ("gone\n" if how == "killed" else "stop\n")
    assert Path(f"{record}.torn-down").exists()


# The repository's files, and the agent that uploads them


def test_claude_config_files_are_the_instructions_placed_as_user_memory(tmp_path):
    files = {
        "CLAUDE.md": "a",
        ".claude/CLAUDE.md": "b",
        ".claude/rules/r.md": "c",
        ".claude/agents/x.md": "d",
        ".claude/skills/s/SKILL.md": "e",
        ".claude/settings.json": "{}",
        ".claude/settings.local.json": "{}",
        ".mcp.json": "{}",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert claude_config_files(tmp_path) == {
        "CLAUDE.md": b"a\n\nb",
        "rules/r.md": b"c",
        "agents/x.md": b"d",
        "skills/s/SKILL.md": b"e",
    }


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_claude_config_files_leave_out_links_out_of_the_repository(tmp_path):
    (tmp_path / "secret").write_text("key", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / ".claude" / "rules").mkdir(parents=True)
    (repo / ".claude" / "rules" / "ok.md").write_text("ok", encoding="utf-8")
    (repo / ".claude" / "rules" / "link.md").symlink_to(tmp_path / "secret")
    (repo / "CLAUDE.md").symlink_to(tmp_path / "secret")
    assert claude_config_files(repo) == {"rules/ok.md": b"ok"}


# A stand-in for the parts of Harbor that harbor_agent.py uses, to run it without Harbor.
STUB_CLAUDE_CODE = """
from pathlib import PurePosixPath

class ClaudeCode:
    calls = []

    @property
    def remote_session_logs_dir(self):
        return PurePosixPath("/logs/agent/sessions")

    async def exec_as_root(self, environment, command, env=None, cwd=None, timeout_sec=None):
        self.calls.append(("exec_as_root", command))

    async def run(self, instruction, environment, context):
        self.calls.append(("run", instruction))
"""

STUB_APP = """
import asyncio, os, sys
from pathlib import Path

def app(args, prog_name):
    print("args", args, flush=True)
    if args == ["ask"]:
        try:
            input("Go on? ")
        except EOFError:
            print("no answer", flush=True)
            sys.exit(1)
    job = Path(args[args.index("--jobs-dir") + 1], args[args.index("--job-name") + 1])
    job.mkdir(parents=True)
    (job / "job.log").write_text("Command failed: " + os.environ["ANTHROPIC_API_KEY"], encoding="utf-8")

    async def run():
        print("started", flush=True)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            print("cancelled", flush=True)
            # Removing the containers, and saying so, as Harbor does.
            for _ in range(10):
                print("Stopping containers...", file=sys.stderr, flush=True)
                await asyncio.sleep(0.1)
            (job / "torn-down").write_text("", encoding="utf-8")
            raise

    asyncio.run(run())
"""


@pytest.fixture
def stub_harbor(tmp_path):
    root = tmp_path / "stub"
    for package in ("harbor", "harbor/agents", "harbor/agents/installed", "harbor/cli"):
        (root / package).mkdir(parents=True)
        (root / package / "__init__.py").write_text("", encoding="utf-8")
    (root / "harbor/agents/installed/claude_code.py").write_text(STUB_CLAUDE_CODE, encoding="utf-8")
    (root / "harbor/cli/main.py").write_text(STUB_APP, encoding="utf-8")
    return root


def test_the_agent_uploads_the_files_before_claude_code_starts(stub_harbor, monkeypatch, tmp_path):
    import asyncio

    monkeypatch.syspath_prepend(str(stub_harbor))
    before = set(sys.modules)
    try:
        spec = importlib.util.spec_from_file_location("harbor_agent_under_test", containers.LAUNCHER)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        class Environment:
            default_user = "agent"
            uploads: list = []

            async def upload_dir(self, source, target):
                self.uploads.append((source, target))

        agent = module.ClaudeCodeWithRepoFiles()
        monkeypatch.setenv("GG_EVAL_CLAUDE_FILES", str(tmp_path))
        asyncio.run(agent.run("Fix it.", Environment(), None))
        assert Environment.uploads == [(str(tmp_path), "/logs/agent/sessions")]
        assert agent.calls == [
            ("exec_as_root", "mkdir -p /logs/agent/sessions"),
            ("exec_as_root", "chown -R agent /logs/agent/sessions"),
            ("run", "Fix it."),
        ]
        agent.calls.clear()
        monkeypatch.delenv("GG_EVAL_CLAUDE_FILES")
        asyncio.run(agent.run("Fix it.", Environment(), None))
        assert agent.calls == [("run", "Fix it.")]
    finally:
        for name in set(sys.modules) - before:
            del sys.modules[name]


def _launch(stub_harbor: Path, *args: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(containers.LAUNCHER), *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": str(stub_harbor), "ANTHROPIC_API_KEY": KEY},
    )


@pytest.mark.parametrize("how", ["stop", "stop and then gone", "gone"])
def test_the_launcher_stops_harbor_as_ctrl_c_does(stub_harbor, tmp_path, how):
    job = tmp_path / "jobs" / "a-job"
    args = ["run", "--jobs-dir", str(job.parent), "--job-name", job.name]
    process = _launch(stub_harbor, *args)
    assert process.stdout and process.stdin and process.stderr
    assert process.stdout.readline() == f"args {args}\n"
    assert process.stdout.readline() == "started\n"
    started = time.monotonic()
    if how.startswith("stop"):
        process.stdin.write("stop\n")
        process.stdin.flush()
        assert process.stdout.readline() == "cancelled\n"
    if how.endswith("gone"):
        # As when the desktop app kills gg-eval: nothing reads what Harbor says any longer.
        process.stdout.close()
        process.stderr.close()
    process.stdin.close()
    assert process.wait(timeout=20) != 0
    assert time.monotonic() - started < 10
    # Interrupted once, which a second interrupt or a write that failed would have cut short.
    assert (job / "torn-down").exists()
    assert (job / "job.log").read_text(encoding="utf-8") == "Command failed: [ANTHROPIC_API_KEY]"


def test_a_question_from_harbor_gets_no_answer(stub_harbor):
    process = _launch(stub_harbor, "ask")
    assert process.stdout and process.stderr
    process.stderr.close()
    assert process.stdout.read().endswith("no answer\n")
    assert process.wait(timeout=20) == 1


# The tasks


def _downloaded(machine: Machine) -> tuple:
    machine.write()
    [e] = [e for e in load_catalog() if e.id == EVAL]
    here = containers.Machine("linux/amd64", 10**12, None, None, containers.UV, containers.DOCKER, os.environ["PATH"])
    return e, here


def test_the_tasks_are_downloaded_once_by_harbor_at_their_digest(machine, monkeypatch):
    e, here = _downloaded(machine)
    tasks = containers.dataset(e, here)
    assert tasks.name == "terminal-bench" and len(list(tasks.iterdir())) == TASKS + 3
    given = json.loads(Path(machine.harbor["record"] + ".download").read_text(encoding="utf-8"))
    at = given["args"].index("harbor")
    assert given["args"][at - 1] == "harbor==0.23.1.dev202609170426"
    digest = "sha256:5881c1b1c74a96f07baef00a7c869e09802704bc0dc912c870e7acccc11440da"
    assert given["args"][at : at + 3] == ["harbor", "download", f"terminal-bench/terminal-bench@{digest}"]
    # Nothing that only a run needs.
    assert "ANTHROPIC_API_KEY" not in given["names"] and "HARBOR_TELEMETRY" in given["names"]
    monkeypatch.setattr(containers, "_download", lambda *args: pytest.fail("downloaded again"))
    assert containers.dataset(e, here) == tasks


@pytest.mark.parametrize("change", ["a file's text", "a file more", "a task less"])
def test_tasks_that_are_not_as_published_are_refused(machine, change):
    e, here = _downloaded(machine)
    tasks = containers.dataset(e, here)
    # What a system or an editor leaves behind is no change.
    (tasks / "task-03" / "environment" / ".DS_Store").write_text("x", encoding="utf-8")
    (tasks / "task-03" / "environment" / "__pycache__").mkdir()
    (tasks / "task-03" / "environment" / "__pycache__" / "x.cpython-312.pyc").write_text("x", encoding="utf-8")
    # Nor is a task that isn't one of the eval's, which is never run.
    shutil.rmtree(tasks / "gpu-1")
    write_task(tasks, "task-99")
    assert containers.dataset(e, here) == tasks
    if change == "a file's text":
        (tasks / "task-03" / "task.toml").write_text("[agent]\ntimeout_sec = 99999.0\n", encoding="utf-8")
    elif change == "a file more":
        (tasks / "task-03" / "environment" / "hint.txt").write_text("The answer is 4.", encoding="utf-8")
    else:
        shutil.rmtree(tasks / "task-03")
    with pytest.raises(containers.RunError, match="doesn't have Terminal-Bench 4.1 CPU-only as it was published"):
        containers.dataset(e, here)


def test_a_digest_is_made_as_harbor_makes_it(tmp_path):
    files = {
        "task.toml": b"a",
        "instruction.md": b"b",
        "tests/z.sh": b"c",
        "tests/.hidden": b"d",
        "environment/f": b"e",
    }
    for name, data in files.items():
        (tmp_path / "one" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "one" / name).write_bytes(data)
    # Not part of a task.
    (tmp_path / "one" / "notes.txt").write_bytes(b"x")
    write_task(tmp_path, "another")
    listed = "".join(f"{name}\0{hashlib.sha256(files[name]).hexdigest()}\n" for name in sorted(files))
    task = hashlib.sha256(listed.encode()).hexdigest()
    assert containers.tasks_digest(tmp_path, ["one"]) == hashlib.sha256(task.encode()).hexdigest()


# What this computer can't run


def test_a_task_that_asks_for_too_much_is_said_before_anything_is_downloaded(machine, repo, monkeypatch):
    # Docker turns down a container that is allowed more CPUs than it has.
    first, second = ask_for(monkeypatch, 7, cpus=16), ask_for(monkeypatch, 9, cpus=9, memory_mb=32768)
    machine.docker |= {"cpus": 8, "memory": 16 * 2**30}
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "20")
    assert result.exit_code == 1
    assert result.output.splitlines() == [
        "Terminal-Bench 4.1 CPU-only can't run 20 tasks on this computer.",
        "These can't run here:",
        f"- {first} needs 16 CPUs, and Docker has 8.",
        f"- {second} needs 9 CPUs, and Docker has 8, and 32 GB of memory, and Docker has 16 GB.",
        "A run of 7 tasks or fewer has none of them (--limit 7).",
        "Your Docker engine's settings may let you give it more.",
    ]
    assert not Path(machine.harbor["record"]).exists() and not (repo / ".gg-eval" / "harbor").exists()
    assert not list(containers.store.cache_folder("datasets").glob("*"))
    # Which is so.
    assert "can't run" not in gg_eval(machine, repo, "--agent", "claude", "--limit", "7").output
    assert Path(machine.harbor["record"]).exists()


def test_the_whole_eval_never_runs_without_some_of_its_tasks(machine, repo, monkeypatch):
    first = ask_for(monkeypatch, 0, memory_mb=65536)
    result = gg_eval(machine, repo, "--agent", "claude", "--full")
    assert result.exit_code == 1
    assert "can't run in full on this computer, and gg-eval doesn't leave tasks out of an eval." in result.output
    assert f"- {first} needs 64 GB of memory, and Docker has 16 GB." in result.output
    assert "or fewer" not in result.output and not Path(machine.harbor["record"]).exists()


def test_docker_given_as_much_memory_as_a_task_asks_for_can_run_it(machine, repo, monkeypatch):
    ask_for(monkeypatch, 0, memory_mb=16384)
    # What Docker Desktop says when it is given 16 GB.
    machine.docker["memory"] = 16_764_100_608
    assert "can't run" not in gg_eval(machine, repo, "--agent", "claude", "--limit", "1").output
    machine.docker["memory"] = 12 * 2**30
    assert "needs 16 GB of memory" in gg_eval(machine, repo, "--agent", "claude", "--limit", "1").output


def check(machine: Machine, repo: Path) -> dict:
    machine.write()
    result = CliRunner().invoke(app, ["check", EVAL, "--repo", str(repo), "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_check_says_what_a_run_takes_without_downloading_anything(machine, repo, monkeypatch):
    big = ask_for(monkeypatch, 4, cpus=16, download_mb=2040)
    machine.docker |= {"cpus": 8, "platform": "linux/arm64"}
    found = check(machine, repo)
    assert found["problems"] == [] and (found["tasks"], found["fits"], found["hours"]) == (TASKS, 4, 8)
    assert found["cant_run"] == [{"task": big, "place": 5, "why": "needs 16 CPUs, and Docker has 8"}]
    assert len(found["download_gb"]) == TASKS and found["download_gb"][:5] == [0.5, 1.0, 1.5, 2.0, 4.0]
    assert "emulated" in found["emulated"]["what"] and "linux/amd64" in found["emulated"]["why"]
    assert not list(containers.store.cache_folder("datasets").glob("*")) and not Path(machine.harbor["record"]).exists()
    printed = CliRunner().invoke(app, ["check", EVAL, "--repo", str(repo)]).output
    assert "This computer can run up to 4 of its 63 tasks (--limit)." in printed and f"  {big} needs 16 CPUs" in printed
    assert "The first 4 have up to about 2.0 GB of images to download." in printed

    machine.docker = {"record": machine.docker["record"]}
    found = check(machine, repo)
    assert (found["fits"], found["cant_run"], found["emulated"]) == (TASKS, [], None)


def test_check_says_what_is_missing(machine, repo, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    machine.docker["stopped"] = True
    found = check(machine, repo)
    assert len(found["problems"]) == 1 and "Docker isn't running" in found["problems"][0]
    assert found["key_problem"] == "The agent can't run on your API key: ANTHROPIC_API_KEY isn't set."
    # Not known without Docker.
    assert found["fits"] is None and found["cant_run"] == [] and found["emulated"] is None and found["download_gb"]
    other = CliRunner().invoke(app, ["check", "browse_comp", "--repo", str(repo)])
    assert other.exit_code == 1 and "doesn't run in containers" in other.output


# The eval as it is published


def test_the_evals_tasks_are_the_projects_own_cpu_only_list():
    [e] = [e for e in load_catalog() if e.id == EVAL]
    tasks = containers.EVALS[EVAL].tasks
    names = [task.id for task in tasks]
    assert len(names) == len(set(names)) == e.tasks == TASKS
    # The three of 4.1's 66 that need a GPU.
    assert not {"fp8-rmsnorm-gemm", "jax-speedrun-gpu", "math-eval-grader"} & set(names)
    assert all(task.cpus and task.memory_mb and task.storage_mb and task.download_mb for task in tasks)
    # So that a container's names, results and `show` take them.
    assert all(containers._is_name(name) for name in names)


@pytest.mark.skipif("GG_EVAL_TASKS" not in os.environ, reason="GG_EVAL_TASKS names a folder of the downloaded tasks.")
def test_the_list_of_tasks_is_as_the_downloaded_tasks_have_it():
    folder = Path(os.environ["GG_EVAL_TASKS"])
    source = containers.EVALS[EVAL]
    said = {path.parent.name: tomllib.loads(path.read_text(encoding="utf-8")) for path in folder.glob("*/task.toml")}
    asked = {
        name: [task["environment"], task["verifier"].get("environment") or task["environment"]]
        for name, task in said.items()
    }
    # The project's own rule for its CPU-only set, in the order that every eval's tasks are shuffled in.
    names = sorted(said)
    random.Random(SAMPLE_SEED).shuffle(names)
    assert [task.id for task in source.tasks] == [n for n in names if not any(a.get("gpus") for a in asked[n])]
    assert len(said) - len(source.tasks) == 3
    assert containers.tasks_digest(folder, [task.id for task in source.tasks]) == source.tasks_digest
    for task in source.tasks:
        for what in ("cpus", "memory_mb", "storage_mb"):
            assert getattr(task, what) == max(environment.get(what) or 0 for environment in asked[task.id])
        assert said[task.id]["agent"]["timeout_sec"] == source.hours * 3600


# Harbor itself, where it can be imported


def _harbor_python() -> str | None:
    if importlib.util.find_spec("harbor"):
        return sys.executable
    return os.environ.get("GG_EVAL_HARBOR_PYTHON")


CHECK_HARBOR = """
import asyncio, inspect, io, json, os, sys
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
import dotenv
import harbor_agent
from harbor.agents.installed.claude_code import ClaudeCode
from harbor.cli.main import app
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.agents.installed import base
from harbor.publisher.packager import Packager
from harbor.trial.errors import AgentTimeoutError

import harbor.cli.jobs
from harbor.agents.factory import AgentFactory

# gg-eval's own arguments, as Harbor's command line reads them, with the job itself left out.
configs = []
harbor.cli.jobs._execute_job = lambda config, **options: configs.append(config)
try:
    app(args=json.loads(sys.argv[4]), prog_name="harbor")
except SystemExit as stopped:
    assert not stopped.code, stopped.code
[config] = configs
[agent_config] = config.agents
built = AgentFactory.create_agent_from_config(agent_config, logs_dir=Path(sys.argv[2]))

agent = ClaudeCode(logs_dir=Path(sys.argv[2]), model_name="anthropic/claude-sonnet-5-5")


class Container:
    # Takes what Harbor's agent would run and copy into a task's container, and does nothing.
    default_user = None
    ran, copied = [], {}

    async def exec(self, command, env=None, **options):
        self.ran.append({"command": command, "env": sorted(env or {})})
        return SimpleNamespace(return_code=0, stdout="", stderr="")

    async def upload_file(self, source_path, target_path):
        self.copied[str(target_path)] = Path(source_path).read_text(encoding="utf-8")


asyncio.run(built.run("Do it.", Container(), AgentContext()))
[started] = [said for said in Container.ran if "claude --verbose" in said["command"]]
print(json.dumps({
    "config": {
        "n_attempts": config.n_attempts,
        "max_retries": config.retry.max_retries,
        "n_concurrent": config.n_concurrent_trials,
        "environment": config.environment.type.value,
        "delete": config.environment.delete,
        "tasks": config.datasets[0].task_names,
        "jobs_dir": str(config.jobs_dir),
        "job_name": config.job_name,
        "model": agent_config.model_name,
        "agent": type(built).__name__,
        "agent_flags": built.build_cli_flags(),
    },
    "version": version("harbor"),
    "subclass": issubclass(harbor_agent.ClaudeCodeWithRepoFiles, ClaudeCode),
    "sessions": str(agent.remote_session_logs_dir),
    "sessions_is_posix": isinstance(agent.remote_session_logs_dir, PurePosixPath),
    "run": list(inspect.signature(ClaudeCode.run).parameters),
    "exec_as_root": list(inspect.signature(ClaudeCode.exec_as_root).parameters)[:3],
    "upload_dir": list(inspect.signature(BaseEnvironment.upload_dir).parameters),
    "default_user": "default_user" in inspect.getsource(BaseEnvironment.__init__),
    "no_such_errors": [name for name in json.loads(sys.argv[3]) if not hasattr(base, name)],
    "timed_out": AgentTimeoutError.__name__,
    "digest": Packager.compute_content_hash(Path(sys.argv[5]))[0],
    "app": callable(app),
    "started": started,
    "copied": {name: json.loads(text) for name, text in Container.copied.items()},
    "reads_dotenv": dotenv.load_dotenv(stream=io.StringIO("GG_FROM_DOTENV=1")) or "GG_FROM_DOTENV" in os.environ,
}))
"""


@pytest.mark.skipif(_harbor_python() is None, reason="Harbor isn't installed here. GG_EVAL_HARBOR_PYTHON names one.")
def test_what_gg_eval_needs_from_harbor(tmp_path):
    python = _harbor_python()
    assert python
    tasks = tmp_path / "tasks"
    write_task(tasks, "task-00")
    (tasks / "task-00" / "tests").mkdir()
    (tasks / "task-00" / "tests" / "test.sh").write_text("true\n", encoding="utf-8")
    (tasks / "task-00" / "tests" / ".DS_Store").write_text("x", encoding="utf-8")
    job = tmp_path / "jobs" / "a-job"
    args = containers.harbor_args(tasks, ["task-00"], "anthropic/claude-sonnet-5-5", False, job)
    launcher = [str(containers.LAUNCHER.parent), str(tmp_path), json.dumps(containers.GRADED), json.dumps(args)]
    done = subprocess.run(
        [python, "-c", CHECK_HARBOR, *launcher, str(tasks / "task-00")],
        capture_output=True,
        text=True,
        env=containers.harbor_environment(containers.EVALS[EVAL], None, os.environ["PATH"])
        | {"ANTHROPIC_API_KEY": KEY},
    )
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout.splitlines()[-1])
    assert found["version"] == containers.EVALS[EVAL].harbor
    assert found["reads_dotenv"] is False
    # What Claude Code is started with in a container: no hooks, and no sign-in but the API key.
    settings = "/tmp/claude-code-settings/settings.json"
    assert found["copied"] == {settings: {"disableAllHooks": True}}
    assert f"--settings {settings} " in found["started"]["command"]
    given = [name for name in found["started"]["env"] if re.search("KEY|TOKEN|OAUTH|BASE_URL", name)]
    assert given == ["ANTHROPIC_API_KEY"]
    assert found["subclass"] and found["app"] and found["default_user"]
    assert found["sessions"] == "/logs/agent/sessions" and found["sessions_is_posix"]
    assert found["run"] == ["self", "instruction", "environment", "context"]
    assert found["exec_as_root"] == ["self", "environment", "command"]
    assert found["upload_dir"] == ["self", "source_dir", "target_dir"]
    assert found["no_such_errors"] == [found["timed_out"]] == ["AgentTimeoutError"]
    assert containers.tasks_digest(tasks, ["task-00"]) == hashlib.sha256(found["digest"].encode()).hexdigest()
    assert found["config"] == {
        "n_attempts": 1,
        "max_retries": 0,
        "n_concurrent": containers.CONCURRENT,
        "environment": "docker",
        "delete": True,
        "tasks": ["task-00"],
        "jobs_dir": str(job.parent),
        "job_name": "a-job",
        "model": "anthropic/claude-sonnet-5-5",
        "agent": "ClaudeCodeWithRepoFiles",
        "agent_flags": "--disallowedTools WebSearch,WebFetch --permission-mode=bypassPermissions",
    }
