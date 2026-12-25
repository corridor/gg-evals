"""Terminal-Bench 4.1's CPU-only set through Harbor, with a made-up Harbor, Docker and tasks. It starts no container."""

import _thread
import asyncio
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
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
from typer.testing import CliRunner

from gg_eval import claude_codex, containers, no_links, own_keys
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


def _line(**said) -> str:
    return json.dumps(said) + "\n"


def printed(*, answered: bool = True, tool: str = "", error: str | None = None, text: str = "", **result) -> str:
    """What Claude Code prints on a task, as it does with --output-format=stream-json: that it starts, an answer of the
    model's with a command it ran, then the error that ended it, if there was one, and the result."""
    lines = [_line(type="system", subtype="init", cwd="/app", model="claude-sonnet-5-5", apiKeySource="x")]
    if answered:
        used = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "./run"}}
        says = {"model": "claude-sonnet-5-5", "content": [used]}
        lines.append(_line(type="assistant", message=says, parent_tool_use_id=None))
        back = {"type": "tool_result", "tool_use_id": "t1", "content": tool}
        lines.append(_line(type="user", message={"content": [back]}, parent_tool_use_id=None))
    if error:
        says = {"model": "<synthetic>", "content": [{"type": "text", "text": text}]}
        lines.append(_line(type="assistant", message=says, parent_tool_use_id=None, error=error))
    ended = {"subtype": "success", "is_error": error is not None, "result": text or "Done."}
    return "".join([*lines, _line(type="result", **{**ended, **result})])


def trial(reward: float | None, kind: str | None = None, message: str = "", tokens=(1200, 1000, 300), **more) -> dict:
    """A finished trial of the next task that gg-eval asked for. `said` is what Claude Code printed."""
    said = more.get("said", printed())
    files = {} if said is None else {"claude-code.txt": said}
    return {"reward": reward, "type": kind, "message": message, "tokens": tokens and list(tokens), "files": files}


def write_task(tasks: Path, name: str, images: tuple[str, ...] = ()) -> None:
    """A made-up task, laid out as Harbor's Hub gives one. `images` are its own, its tests' and those of the services
    beside it."""
    (tasks / name / "environment").mkdir(parents=True, exist_ok=True)
    (tasks / name / "environment" / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (tasks / name / "instruction.md").write_text(f"Do {name}.", encoding="utf-8")
    asked = f'[task]\nname = "terminal-bench/{name}"\n[verifier]\nenvironment_mode = "separate"\n'
    if images:
        own, tests, *services = images
        asked += f'[environment]\ndocker_image = "{own}"\n[verifier.environment]\ndocker_image = "{tests}"\n'
        beside = "".join(f"  service-{n}:\n    image: {image}\n" for n, image in enumerate(services))
        compose = f"services:\n  main:\n    environment:\n    - A=b\n{beside}"
        (tasks / name / "environment" / "docker-compose.yaml").write_text(compose, encoding="utf-8")
    (tasks / name / "task.toml").write_text(asked, encoding="utf-8")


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


def give_images(monkeypatch, dataset: Path, order: list[str], images: dict[int, tuple[str, ...]]) -> None:
    """Has the tasks at these places in the order name images."""
    for place, named in images.items():
        write_task(dataset, order[place], named)
    made_up = dataclasses.replace(containers.EVALS[EVAL], tasks_digest=containers.tasks_digest(dataset, order))
    monkeypatch.setitem(containers.EVALS, EVAL, made_up)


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
    # Without what a command before this in the same process was given.
    own_keys.take()
    folder = tmp_path_factory.mktemp("machine")
    made_up = Machine(folder, dataset)
    made_up.write()
    monkeypatch.setenv("GG_TEST_DOCKER", str(folder / "docker.json"))
    monkeypatch.setenv("GG_TEST_HARBOR", str(folder / "harbor.json.plan"))
    monkeypatch.setattr(containers, "DOCKER", [sys.executable, str(TESTS / "fake_docker.py")])
    monkeypatch.setattr(containers, "UV", [sys.executable, str(TESTS / "fake_uv.py")])
    # So that the made-up ones find their plans.
    monkeypatch.setattr(containers, "PASSED", containers.PASSED | {"GG_TEST_DOCKER", "GG_TEST_HARBOR"})
    monkeypatch.setattr(containers, "SECOND_LOOK_S", 0.1)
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
    assert given["beside_launcher"] == ["harbor_agent.py", "hide_key.py", "no_links.py", "stop_on_stdin.py"]
    assert given["launcher"] == containers.LAUNCHER.read_text(encoding="utf-8")
    assert Path(args[9]).name == "harbor_agent.py" and not Path(args[9]).exists()
    run = args[10:]

    def value(flag: str) -> str:
        return run[run.index(flag) + 1]

    assert run[0] == "run"
    assert value("--agent") == "harbor_agent:ClaudeCodeWithRepoFiles"
    assert value("--model") == "anthropic/claude-sonnet-5-5"
    assert (value("--n-attempts"), value("--max-retries"), value("--n-concurrent")) == ("1", "0", "4")
    assert value("--env") == "harbor_agent:DockerWithPrivateGrading" and "--delete" in run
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
    assert "billed to your Anthropic API key" in before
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


def test_fewer_tasks_run_at_once_when_docker_has_fewer_cpus(machine, repo, monkeypatch):
    ask_for(monkeypatch, 2, cpus=4)
    machine.docker["cpus"] = 8
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "5").output
    run = machine.harbor_was_given["args"]
    assert run[run.index("--n-concurrent") + 1] == "3"
    assert "3 tasks run at once, not 4, since Docker has 8 CPUs and the tasks ask for up to 4 each." in output
    # Tasks that the run doesn't have don't count.
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "2").output
    assert "Up to 4 tasks run at once." in output
    machine.docker["memory"] = 7 * 2**30
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "5").output
    both = (
        "Docker has 7 GB of memory and the tasks ask for up to 2 GB each, and 8 CPUs and the tasks ask for up to 4 each"
    )
    assert both in output


def test_memory_that_docker_keeps_back_counts_the_same_for_tasks_together(machine, repo, monkeypatch):
    for place in (0, 1):
        ask_for(monkeypatch, place, memory_mb=8192)
    # What Docker Desktop says when it is given 16 GB.
    machine.docker["memory"] = 16_764_100_608
    gg_eval(machine, repo, "--agent", "claude", "--limit", "2")
    run = machine.harbor_was_given["args"]
    assert run[run.index("--n-concurrent") + 1] == "4"
    machine.docker["memory"] = int(14.6 * 2**30)
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "2").output
    assert "1 task runs at once, not 4, since Docker has 15 GB of memory" in output


def test_says_when_tasks_run_one_at_a_time(machine, repo, monkeypatch):
    ask_for(monkeypatch, 2, cpus=16)
    said = "One at a time, 3 tasks can take very long: up to 24 hours."
    assert said in gg_eval(machine, repo, "--agent", "claude", "--limit", "3").output
    assert "One at a time" not in gg_eval(machine, repo, "--agent", "claude", "--limit", "2").output
    assert check(machine, repo)["at_once"] == [4, 4, *[1] * (TASKS - 2)]
    printed_ = CliRunner().invoke(app, ["check", EVAL, "--repo", str(repo)]).output
    assert "One at a time, 63 tasks can take very long: up to 504 hours." in printed_
    ask_for(monkeypatch, 0, cpus=16)
    assert "One at a time" not in gg_eval(machine, repo, "--agent", "claude", "--limit", "1").output


def test_how_many_tasks_fit_together():
    assert containers.at_once_in([2] * 10, 16) == 4
    assert containers.at_once_in([2, 8, 2, 8], 16) == 2
    assert containers.at_once_in([2, 2, 8, 2], 16) == 4
    # One at a time at least, even when one task asks for more than there is.
    assert containers.at_once_in([8], 4) == 1
    assert containers.at_once_in([2] * 10, None) == 4


def test_says_when_the_disk_may_be_too_small(machine, repo, monkeypatch):
    # 1 GB of images as they are downloaded, 2.5 GB unpacked, and two tasks at once that can write 10 GB each.
    warning = (
        "The unpacked images and the running tasks can take an estimated 23 GB, and the disk that this repository is on"
        " has 22 GB free. Docker may keep them on another disk."
    )

    def free(size: int) -> None:
        monkeypatch.setattr(containers.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(100, 95, size))

    free(22_000_000_000)
    # A warning, and no more.
    assert warning in gg_eval(machine, repo, "--agent", "claude", "--limit", "2").output
    assert Path(machine.harbor["record"]).exists()
    found = check(machine, repo)
    assert found["free_gb"] == 22.0 and len(found["disk_gb"]) == TASKS
    # Four tasks at once at most, and the images of every task.
    assert [found["disk_gb"][n - 1] for n in (1, 2, 4, 5, TASKS)] == [11.5, 23.0, 46.0, 47.2, 119.7]
    printed_ = CliRunner().invoke(app, ["check", EVAL, "--repo", str(repo)]).output
    assert "an estimated 120 GB, and the disk that this repository is on has 22 GB free" in printed_
    free(24_000_000_000)
    assert "GB free" not in gg_eval(machine, repo, "--agent", "claude", "--limit", "2").output


# The tasks' images


IMAGES = {
    0: ("tb/one:env@sha256:1", "tb/one:tests@sha256:2", "tb/one:db@sha256:3"),
    1: ("tb/two:env@sha256:4", "redis:7"),
}
ALL_IMAGES = [image for named in IMAGES.values() for image in named]


def pulled(machine: Machine) -> list[list[str]]:
    return [asked for asked in machine.docker_was_asked if asked[0] == "pull"]


def test_images_are_downloaded_before_harbor_starts(machine, repo, monkeypatch, dataset, order):
    give_images(monkeypatch, dataset, order, IMAGES | {2: ("tb/three:env", "tb/three:tests")})
    # One that is here is left alone, unless it is for another kind of computer.
    machine.docker["images"] = {"tb/one:tests@sha256:2": "linux/amd64", "redis:7": "linux/arm64"}
    machine.harbor["trials"] = [trial(1.0), trial(1.0)]
    said = gg_eval(machine, repo, "--agent", "claude", "--limit", "2", "--json", "--progress")
    assert said.exit_code == 0, said.output
    # The desktop app, which has all this otherwise, takes what is there for the reason that a run failed.
    assert "Downloading" not in said.stderr and "tasks" not in said.stderr
    here = ["tb/one:env@sha256:1", "tb/one:db@sha256:3", "tb/two:env@sha256:4", "redis:7"]
    # Just as the tasks name them, and none of a task that isn't in the run.
    assert pulled(machine) == [["pull", "--quiet", "--platform", "linux/amd64", image] for image in here]
    assert machine.harbor_was_given["pulled"] == here
    events = [json.loads(line) for line in said.stdout.splitlines()]
    assert events[:6] == [{"event": "images", "done": n, "images": 5} for n in range(6)]
    assert events[6]["event"] == "start"


def test_a_failed_run_gives_the_app_the_reason_alone(machine, repo, monkeypatch, dataset, order):
    give_images(monkeypatch, dataset, order, IMAGES)
    machine.docker["no_image"] = "Error response from daemon: manifest unknown"
    for args, first in (["--progress"], "Docker couldn't"), ([], "Terminal-Bench"):
        said = gg_eval(machine, repo, "--agent", "claude", "--limit", "2", "--json", *args)
        assert said.exit_code == 1 and said.stderr.startswith(first)
    told = [f"Downloading image 1 of 4, for {order[0]}...", "2 of 63 tasks", "billed to your Anthropic API key, from"]
    assert all(line in said.stderr for line in told)


@pytest.mark.parametrize("why", ["manifest unknown", "toomanyrequests: You have reached your pull rate limit."])
def test_an_image_that_cannot_be_downloaded_stops_the_run_before_it_costs_anything(
    machine, repo, monkeypatch, dataset, order, why
):
    give_images(monkeypatch, dataset, order, IMAGES)
    machine.docker["no_image"] = f"Error response from daemon: {why}"
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "2")
    assert result.exit_code == 1
    first = f"Docker couldn't download an image that {order[0]} needs, so no task was started and nothing was billed."
    assert first in result.output and f"tb/one:env@sha256:1: Error response from daemon: {why}" in result.output
    assert ("docker login" in result.output) == why.startswith("toomany")
    assert len(pulled(machine)) == 1 and not Path(machine.harbor["record"]).exists()
    assert not (repo / ".gg-eval" / "harbor").exists()


def test_a_download_of_images_can_be_stopped(machine, repo, monkeypatch, dataset, order):
    give_images(monkeypatch, dataset, order, IMAGES)
    machine.docker["pull_wait"] = True
    pulling = Path(machine.docker["record"] + ".pulling")

    def stop() -> None:
        while not (pulling.exists() and pulling.read_text(encoding="utf-8")):
            time.sleep(0.05)
        _thread.interrupt_main()

    threading.Thread(target=stop, daemon=True).start()
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "2")
    assert result.exit_code == 1 and "Stopped before any task started." in result.output
    # On Windows it is started by a Python that is the one ended, and ends with it a moment later.
    for _ in range(100):
        if not psutil.pid_exists(int(pulling.read_text(encoding="utf-8"))):
            break
        time.sleep(0.05)
    assert not psutil.pid_exists(int(pulling.read_text(encoding="utf-8")))
    assert len(pulled(machine)) == 1 and not Path(machine.harbor["record"]).exists()


def keep_off_the_internet(monkeypatch, dataset: Path, order: list[str], place: int, section: str, says: str) -> None:
    asked = f'[task]\nname = "terminal-bench/{order[place]}"\n[{section}]\n{says}\n'
    if not section.startswith("verifier"):
        asked += "[verifier]\n"
    if not section.startswith("verifier."):
        asked += 'environment_mode = "separate"\n'
    (dataset / order[place] / "task.toml").write_text(asked, encoding="utf-8")
    give_images(monkeypatch, dataset, order, {})


@pytest.mark.parametrize("says", ["", '[verifier]\nenvironment_mode = "shared"\n[verifier.environment]\ncpus = 1\n'])
def test_a_task_graded_where_its_agent_ran_is_refused(machine, repo, monkeypatch, dataset, order, says):
    asked = f'[task]\nname = "terminal-bench/{order[1]}"\n{says}'
    (dataset / order[1] / "task.toml").write_text(asked, encoding="utf-8")
    give_images(monkeypatch, dataset, order, {})
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "2")
    assert result.exit_code == 1 and f"{order[1]} is graded in the agent's own container" in result.output
    assert not Path(machine.harbor["record"]).exists()


@pytest.mark.skipif("GG_EVAL_TASKS" not in os.environ, reason="GG_EVAL_TASKS names a folder of the downloaded tasks.")
def test_none_of_the_downloaded_tasks_is_graded_where_its_agent_ran():
    names = [task.id for task in containers.EVALS[EVAL].tasks]
    containers._check_grading(Path(os.environ["GG_EVAL_TASKS"]), names)


@pytest.mark.parametrize(
    ("section", "says"),
    [
        ("verifier.environment", "allow_internet = false"),
        ("environment", "allow_internet = false"),
        ("verifier", 'network_mode = "no-network"'),
        ("agent", 'network_mode = "allowlist"'),
    ],
)
def test_harbor_prepares_to_keep_a_task_off_the_internet_before_it_starts(
    machine, repo, monkeypatch, dataset, order, section, says
):
    keep_off_the_internet(monkeypatch, dataset, order, 1, section, says)
    prepared = Path(machine.harbor["record"] + ".no-network")
    # Only for a run that has the task.
    gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert Path(machine.harbor["record"]).exists() and not prepared.exists()
    Path(machine.harbor["record"]).unlink()
    machine.harbor["no_network_exit"] = 1
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "2")
    assert result.exit_code == 1 and not Path(machine.harbor["record"]).exists()
    assert f"which {order[1]} needs, so no task was started and nothing was billed." in result.output
    given = json.loads(prepared.read_text(encoding="utf-8"))
    # Where Harbor itself runs, with none of gg-eval's own files to import, and as it asks Docker.
    assert given["args"][-4:] == [
        "harbor==0.23.1.dev202609170426",
        "python",
        "-P",
        str(containers.LAUNCHER.with_name("harbor_no_network.py")),
    ]
    assert given["platform"] == "linux/amd64" and "ANTHROPIC_API_KEY" not in given["names"]
    machine.harbor["no_network_exit"] = 0
    gg_eval(machine, repo, "--agent", "claude", "--limit", "2")
    assert Path(machine.harbor["record"]).exists()


def test_preparing_to_keep_a_task_off_the_internet_can_be_stopped(machine, repo, monkeypatch, dataset, order):
    keep_off_the_internet(monkeypatch, dataset, order, 0, "verifier.environment", "allow_internet = false")
    machine.harbor["no_network_wait"] = True
    ended = []
    real = containers._end_what_is_left
    monkeypatch.setattr(containers, "_end_what_is_left", lambda process: ended.append(process) or real(process))

    def stop() -> None:
        while not Path(machine.harbor["record"] + ".no-network").exists():
            time.sleep(0.05)
        _thread.interrupt_main()

    threading.Thread(target=stop, daemon=True).start()
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "Stopped before any task started." in result.output
    assert not psutil.pid_exists(ended[0].pid) and not Path(machine.harbor["record"]).exists()


STUB_DOCKER = """
import json, os, sys
from pathlib import Path

plan = json.loads(os.environ["STUB"])

def did(*what):
    with open(plan["record"], "a") as f:
        f.write(json.dumps(what) + "\\n")
"""

STUB_ENVIRONMENT = """
from harbor.environments.docker import did, plan, sys

class DockerEnvironment:
    _EGRESS_CONTROL_KERNEL_PROBE_IMAGE = "alpine:3@sha256:1"
    _EGRESS_CONTROL_SIDECAR_DOCKER_NAME = "sidecar"
    _EGRESS_CONTROL_SIDECAR_CONTEXT_PATH = "context"

    @classmethod
    def _engine_cmd(cls, *args):
        did("docker", *args)
        return [sys.executable, "-c", f"raise SystemExit({int(args[0] in plan['fails'])})"]

    @classmethod
    def _egress_control_kernel_support(cls):
        did("probe")
        return "probe" not in plan["fails"]

    @classmethod
    def _egress_control_sidecar_dockerfile_path(cls):
        return "context/Dockerfile"
"""

STUB_UTILS = """
from harbor.environments.docker import did, plan

async def default_docker_platform():
    return "linux/arm64"

async def ensure_docker_image_built(*, logger, **asked):
    did("build", asked)
    if "build" in plan["fails"]:
        raise RuntimeError("Failed to build Docker image")
"""


@pytest.mark.parametrize(
    ("fails", "steps", "said"),
    [
        ([], ["image", "probe", "build"], ""),
        (["image"], ["image", "pull", "probe", "build"], ""),
        (["image", "pull"], ["image", "pull"], "Docker couldn't download alpine:3@sha256:1."),
        (["probe"], ["image", "probe"], "Docker's kernel hasn't what Harbor needs"),
        (["build"], ["image", "probe", "build"], "Failed to build Docker image"),
    ],
)
def test_what_harbor_prepares(tmp_path, fails, steps, said):
    folder = tmp_path / "harbor" / "environments" / "docker"
    folder.mkdir(parents=True)
    for package in (folder.parent.parent, folder.parent):
        (package / "__init__.py").write_text("", encoding="utf-8")
    for name, code in {"__init__": STUB_DOCKER, "docker": STUB_ENVIRONMENT, "utils": STUB_UTILS}.items():
        (folder / f"{name}.py").write_text(code, encoding="utf-8")
    record = tmp_path / "record"
    stub = json.dumps({"record": str(record), "fails": fails})
    done = subprocess.run(
        [sys.executable, "-P", str(containers.NO_NETWORK)],
        env={**os.environ, "PYTHONPATH": str(tmp_path), "STUB": stub},
        capture_output=True,
        text=True,
    )
    did = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    assert [step[1] if step[0] == "docker" else step[0] for step in did] == steps
    assert (done.returncode != 0) == bool(said) and said in done.stderr
    if steps[-1] == "build":
        # The same as Harbor asks for later, so that it finds the image.
        assert did[-1][1] == {
            "docker_name": "sidecar",
            "docker_build_context": "context",
            "dockerfile_path": "context/Dockerfile",
            "build_args": {},
            "platform": "linux/arm64",
        }


@pytest.mark.skipif("GG_EVAL_TASKS" not in os.environ, reason="GG_EVAL_TASKS names a folder of the downloaded tasks.")
def test_the_downloaded_tasks_that_are_kept_off_the_internet():
    names = [task.id for task in containers.EVALS[EVAL].tasks]
    found = containers.without_network(Path(os.environ["GG_EVAL_TASKS"]), names)
    assert sorted(found) == ["batched-eval-parity", "lake-temp-glm"]


@pytest.mark.skipif("GG_EVAL_TASKS" not in os.environ, reason="GG_EVAL_TASKS names a folder of the downloaded tasks.")
def test_every_image_that_the_downloaded_tasks_name_is_found():
    folder = Path(os.environ["GG_EVAL_TASKS"])
    names = [task.id for task in containers.EVALS[EVAL].tasks]
    found = containers.images(folder, names)
    written = "".join(
        path.read_text(encoding="utf-8")
        for name in names
        for path in [folder / name / "task.toml", *(folder / name).rglob("docker-compose.y*ml")]
    )
    assert set(found) == set(re.findall(r"(?:docker_image = |image: )\"?([^\s\"]+)", written))
    assert all("@sha256:" in image for image in found)


# Reading Harbor's results


FAILED = "Command failed (exit 1): claude --verbose --output-format=stream-json ..."

# How Claude Code ends a try: what it prints, what Harbor names it, and how gg-eval counts it. The words are Claude
# Code's own.
ENDINGS: dict[str, tuple[dict, str, str]] = {
    "out of credit": (
        {"error": "billing_error", "text": "Credit balance is too low", "api_error_status": 400},
        "NonZeroAgentExitCodeError",
        "error",
    ),
    "organization disabled": (
        {"error": "invalid_request", "text": "This organization has been disabled.", "api_error_status": 400},
        "NonZeroAgentExitCodeError",
        "error",
    ),
    "spending limit": (
        {
            "error": "invalid_request",
            "text": "API Error: 400 You have reached your specified API usage limits.",
            "api_error_status": 400,
        },
        "ApiUsageLimitError",
        "error",
    ),
    "no such model": (
        {
            "answered": False,
            "error": "model_not_found",
            "text": "There's an issue with the selected model (claude-sonet-5-5). It may not exist or you may not have"
            " access to it. Run --model to pick a different model.",
            "api_error_status": 404,
        },
        "NonZeroAgentExitCodeError",
        "error",
    ),
    "wrong key": (
        {"answered": False, "error": "authentication_failed", "text": "Invalid API key · Fix external API key"},
        "AgentAuthenticationError",
        "error",
    ),
    "rate limit": (
        {"error": "rate_limit", "text": "API Error: Request rejected (429)", "api_error_status": 429},
        "UnknownApiError",
        "error",
    ),
    "overloaded": (
        {"error": "overloaded", "text": "API Error: 529 Overloaded", "api_error_status": 529},
        "UnknownApiError",
        "error",
    ),
    "no connection": (
        {"error": "unknown", "text": "API Error: Unable to connect to API (ConnectionRefused)"},
        "UnknownApiError",
        "error",
    ),
    "an error that Claude Code adds later": (
        {"error": "new_kind", "text": "No."},
        "NonZeroAgentExitCodeError",
        "error",
    ),
    "a status and no name": (
        {"is_error": True, "result": "Something failed", "api_error_status": 503},
        "NonZeroAgentExitCodeError",
        "error",
    ),
    # By the agent's own doing, which is graded as published.
    "conversation too long": (
        {"error": "invalid_request", "text": "Prompt is too long", "api_error_status": 400},
        "NonZeroAgentExitCodeError",
        "incorrect",
    ),
    "answer too long": (
        {
            "error": "max_output_tokens",
            "text": "API Error: Claude's response exceeded the 32000 output token maximum.",
        },
        "OutputTokenExceededError",
        "incorrect",
    ),
    "refused at once": (
        {
            "answered": False,
            "error": "unknown",
            "text": "API Error: Claude Code is unable to respond to this request, which appears to violate our Usage"
            " Policy (https://www.anthropic.com/legal/aup).",
        },
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused at once, with today's words, as invalid_request": (
        {
            "answered": False,
            "error": "invalid_request",
            "text": "API Error: Opus 5.5 can't help with this. Start a new session to continue.",
        },
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused later, with today's words, as invalid_request": (
        {
            "answered": True,
            "error": "invalid_request",
            "text": "API Error: Opus 5.5 can't help with this. Start a new session to continue.",
        },
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused at once, with today's words, as unknown": (
        {
            "answered": False,
            "error": "unknown",
            "text": "API Error: Opus 5.5 can't help with this. Start a new session to continue.",
        },
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused later, with today's words, as unknown": (
        {
            "answered": True,
            "error": "unknown",
            "text": "API Error: Opus 5.5 can't help with this. Start a new session to continue.",
        },
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused at once, with a security program, as invalid_request": (
        {"answered": False, "error": "invalid_request", "text": "This request needs the Cyber Verification Program."},
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused later, with a security program, as invalid_request": (
        {"answered": True, "error": "invalid_request", "text": "This request needs the Cyber Verification Program."},
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused at once, with a security program, as unknown": (
        {"answered": False, "error": "unknown", "text": "This request needs the Cyber Verification Program."},
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "refused later, with a security program, as unknown": (
        {"answered": True, "error": "unknown", "text": "This request needs the Cyber Verification Program."},
        "AgentSafetyRefusalError",
        "incorrect",
    ),
    "rapid_refill_breaker": (
        {"error": "unknown", "text": "It couldn't go on.", "terminal_reason": "rapid_refill_breaker"},
        "NonZeroAgentExitCodeError",
        "incorrect",
    ),
    "malformed_tool_use_exhausted": (
        {"error": "unknown", "text": "It couldn't go on.", "terminal_reason": "malformed_tool_use_exhausted"},
        "NonZeroAgentExitCodeError",
        "incorrect",
    ),
    "prompt_too_long": (
        {"error": "unknown", "text": "It couldn't go on.", "terminal_reason": "prompt_too_long"},
        "NonZeroAgentExitCodeError",
        "incorrect",
    ),
    "image_error": (
        {"error": "unknown", "text": "It couldn't go on.", "terminal_reason": "image_error"},
        "NonZeroAgentExitCodeError",
        "incorrect",
    ),
    "blocking_limit": (
        {"error": "unknown", "text": "It couldn't go on.", "terminal_reason": "blocking_limit"},
        "NonZeroAgentExitCodeError",
        "incorrect",
    ),
    "failed after a command that couldn't connect": (
        {
            "tool": "curl: (7) Failed to connect to localhost port 8080: Connection refused",
            "subtype": "error_during_execution",
            "is_error": True,
            "result": None,
        },
        "NetworkConnectionError",
        "incorrect",
    ),
    "failed after a command that said its key was wrong": (
        {"tool": "Invalid API key", "subtype": "error_max_turns", "is_error": True, "result": None},
        "AgentAuthenticationError",
        "incorrect",
    ),
}


def harbors_name(output: str) -> str:
    """What Harbor names an error by what Claude Code printed: the pattern that matches last, as _classify_exec_error in
    harbor/agents/installed/base.py finds it."""
    patterns = json.loads((TESTS / "fixtures" / "harbor" / "error-patterns.json").read_text(encoding="utf-8"))
    found = [(match.end(), name) for pattern, name in patterns for match in re.finditer(pattern, output, re.IGNORECASE)]
    last = max((end for end, _ in found), default=None)
    return next((name for end, name in found if end == last), "NonZeroAgentExitCodeError")


def tried(folder: Path, said: str | None, kind: str | None, reward: float = 0.0) -> containers.Trial:
    """A try as Harbor leaves it, read without a run of its own."""
    folder.mkdir()
    if said is not None:
        (folder / "claude-code.txt").write_text(said, encoding="utf-8")
    ended = {"exception_type": kind, "exception_message": FAILED} if kind else None
    return containers.Trial(
        folder, "a-task", {"exception_info": ended, "verifier_result": {"rewards": {"reward": reward}}}
    )


@pytest.mark.parametrize("how", ENDINGS)
def test_a_try_counts_by_how_claude_code_says_it_ended_and_not_by_harbors_name_for_it(tmp_path, how):
    said, name, outcome = ENDINGS[how]
    output = printed(**said)
    assert harbors_name(output) == name
    # With an exit code of 0 too, for which Harbor has no error.
    tries = [tried(tmp_path / "failed", output, name), tried(tmp_path / "ended", output, None)]
    if outcome == "error":
        # Nor does a try that was cut short count when the tests pass.
        tries.append(tried(tmp_path / "passed", output, name, reward=1.0))
    assert {one.outcome for one in tries} == {outcome}
    if outcome == "error" and "text" in said:
        assert all((one.error or "").endswith(f"It said: {said['text']}") for one in tries)


@pytest.mark.parametrize(
    ("said", "why"),
    [
        (None, "never got an answer from the model."),
        ("bash: claude: command not found\n", "It said: bash: claude: command not found"),
        (printed(answered=False, subtype="error_during_execution", is_error=True, result=None), "from the model."),
    ],
)
@pytest.mark.parametrize("kind", ["NonZeroAgentExitCodeError", "AgentTimeoutError", None])
def test_a_try_in_which_the_model_never_answered_is_an_error(tmp_path, said, why, kind):
    one = tried(tmp_path / "try", said, kind)
    assert one.outcome == "error" and one.error and one.error.endswith(why)
    assert one.error.startswith("Claude Code didn't start, or never got an answer from the model.")


def test_how_a_long_output_ended_is_read_from_its_end_and_its_start(machine, repo, monkeypatch):
    monkeypatch.setattr(containers, "MOST_END_BYTES", 1500)
    out_of_credit = printed(tool="x" * 5000, **ENDINGS["out of credit"][0])
    # Ended before it had a result, and the model's answers are only at the start.
    killed = "".join(printed(tool="x" * 5000).splitlines(keepends=True)[:-1])
    # The same, after a fault at the start that it got over, which isn't how it ended.
    says = {"model": "<synthetic>", "content": [{"type": "text", "text": "API Error: 529 Overloaded"}]}
    fault = _line(type="assistant", message=says, parent_tool_use_id=None, error="overloaded")
    lines = killed.splitlines(keepends=True)
    got_over = "".join([*lines[:2], fault, *lines[2:]])
    machine.harbor["trials"] = [
        trial(0.0, "NonZeroAgentExitCodeError", FAILED, tokens=None, said=said)
        for said in (out_of_credit, killed, got_over)
    ]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "3")
    assert [task["outcome"] for task in result["tasks"]] == ["error", "incorrect", "incorrect"]


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("error", ["invalid_request", "unknown"])
def test_a_refusal_that_claude_code_says_in_a_line_of_its_own_is_graded(machine, repo, error, before):
    line = _line(type="system", subtype="model_refusal_no_fallback", content="The model declined.")
    first, message, result = printed(answered=False, error=error, text="No.").splitlines(keepends=True)
    refused = [first, line, message, result] if before else [first, message, line, result]
    # One that the model answered after isn't how the try ended.
    lost = printed(**ENDINGS["no connection"][0]).splitlines(keepends=True)
    earlier = [lost[0], line, *lost[1:]]
    machine.harbor["trials"] = [
        trial(0.0, "AgentSafetyRefusalError", FAILED, tokens=None, said="".join(said)) for said in (refused, earlier)
    ]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "2")
    assert [task["outcome"] for task in result["tasks"]] == ["incorrect", "error"]


def test_how_a_try_ended_is_not_read_from_the_agents_own_folder(machine, repo):
    planted = {"agent/claude-code.txt": printed(**ENDINGS["out of credit"][0])}
    failed = trial(0.0)
    failed["files"] |= planted
    # Without gg-eval's own record, there is none.
    lost = trial(0.0, tokens=None, said=None)
    lost["files"] |= {"agent/claude-code.txt": printed()}
    machine.harbor["trials"] = [failed, lost]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "2")
    assert [task["outcome"] for task in result["tasks"]] == ["incorrect", "error"]


@pytest.mark.parametrize("kind", ["RewardFileNotFoundError", "RewardFileEmptyError"])
def test_a_grader_that_could_not_run_is_said_to_be_the_tasks_own(machine, repo, kind):
    ended = trial(None, kind, "No reward file found at /a/b/reward.txt or /a/b/reward.json")
    said = f"\n\x1b[1mWorker isolation failed\x1b[0m with {KEY}\nTraceback\n"
    ended["files"]["verifier/test-stdout.txt"] = said
    machine.harbor["trials"] = [ended, trial(None, kind, "No reward file found at /a/b/reward.txt")]
    first, second = run_json(machine, repo, "--agent", "claude", "--limit", "2")["errors"]
    why = "The task's own grader couldn't run, so there is no grade."
    assert f"{why} It said: " in first and "Worker isolation failed" in first
    assert KEY not in first and "\x1b" not in first and "Traceback" not in first
    assert second.endswith(why)


@pytest.mark.parametrize(
    ("kind", "message", "said"),
    [
        (
            "AgentTimeoutError",
            "Agent execution timed out after 900.0 seconds",
            "timed out after 900.0 seconds. The task's own",
        ),
        ("NonZeroAgentExitCodeError", "Command failed (exit 1): claude", "Claude Code stopped with exit code 1."),
        (None, "", ""),
    ],
)
def test_no_grade_is_said_to_be_the_graders_however_the_try_ended(machine, repo, kind, message, said):
    ended = trial(None, kind, message)
    ended["files"]["verifier/test-stdout.txt"] = f"FATAL: snapshot missing with {KEY}\nmore\n"
    machine.harbor["trials"] = [ended]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    [why] = result["errors"]
    assert result["tasks"][0]["outcome"] == "error" and said in why
    assert why.endswith(
        "The task's own grader gave no grade. It said: FATAL: snapshot missing with [ANTHROPIC_API_KEY]"
    )
    assert ": ." not in why and why.endswith(show(repo, result["log"])["tasks"][0]["error"]["text"])


def test_a_subagents_error_does_not_end_the_try(machine, repo):
    says = {"model": "<synthetic>", "content": [{"type": "text", "text": "API Error: 529 Overloaded"}]}
    of_a_subagent = _line(type="assistant", message=says, parent_tool_use_id="t1", error="overloaded")
    first, *rest = printed().splitlines(keepends=True)
    machine.harbor["trials"] = [trial(0.0, said="".join([first, *rest[:-1], of_a_subagent, rest[-1]]))]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    assert result["scores"] == {"correct": 0, "incorrect": 1}


def test_trials_map_to_grades_and_errors(machine, repo):
    machine.harbor["trials"] = [
        trial(1.0),
        trial(1.0),
        trial(0.0),
        # Graded as published: the tests ran on what the agent left when its time ran out.
        trial(0.0, "AgentTimeoutError", "Agent timed out after 900.0 seconds"),
        trial(None, "AgentAuthenticationError", FAILED, said="Not logged in · Please run /login\n", tokens=None),
        trial(0.0, "NonZeroAgentExitCodeError", FAILED, said=printed(**ENDINGS["out of credit"][0])),
        trial(None, "RuntimeError", f"Docker compose command failed for environment main. {KEY}"),
    ]
    result = run_json(machine, repo, "--agent", "claude", "--limit", "8")
    assert result["scores"] == {"correct": 2, "incorrect": 2}
    assert result["graded"] == 4
    assert [error.split(": ", 1)[1] for error in result["errors"]] == [
        "Claude Code didn't start, or never got an answer from the model. It said: Not logged in · Please run /login",
        "The API key's credit or usage limit ran out, or its organization is disabled. It said: Credit balance is too"
        " low",
        "RuntimeError: Docker compose command failed for environment main. [ANTHROPIC_API_KEY]",
        # The eighth task.
        "Harbor has no result for it.",
    ]
    assert all(error.startswith("task-") for error in result["errors"])
    assert result["grader"] is None and result["grader_tokens"] is None and result["user_model"] is None
    # Input already counts the cached tokens, as Harbor reports them.
    assert result["agent_tokens"] is None
    assert result["full_run_tokens"] is None
    assert result["eval_tasks"] == TASKS
    [e] = [e for e in load_catalog() if e.id == EVAL]
    assert e.differs and e.differs.startswith("One attempt at each task") and e.published_tasks and e.note is None
    assert "This run's Docker engine was linux/amd64." in result["note"] and "Claude Code 2.1.140." in result["note"]
    assert Path(result["log"]).parent == repo / ".gg-eval" / "harbor"


@pytest.mark.parametrize(
    ("kind", "outcome"),
    [
        # By the agent's own doing, which is graded as published.
        ("AgentTimeoutError", "incorrect"),
        ("NonZeroAgentExitCodeError", "incorrect"),
        # Of Harbor's own work.
        ("RepoFilesError", "error"),
        ("EnvironmentStartTimeoutError", "error"),
        ("VerifierTimeoutError", "error"),
        ("SomethingNewError", "error"),
    ],
)
def test_which_failures_of_a_try_that_claude_code_ended_well_are_graded(machine, repo, kind, outcome):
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
    assert set(result) == set(Result.__dataclass_fields__) - {"correct", "incorrect", "not_attempted", "warnings"} | {
        "scores",
        "graded",
        "likely",
        "attacks_likely",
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
    files = {"claude-code.txt": STREAM, "verifier/test-stdout.txt": "x" * 30_000 + "\n1 failed"}
    machine.harbor["trials"] = [
        trial(0.0, "AgentTimeoutError", "Agent execution timed out after 900 seconds") | {"files": files},
        trial(None, "EnvironmentStartTimeoutError", said=None),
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
    assert second["outcome"] == "error" and second["error"]["text"].startswith("EnvironmentStartTimeoutError")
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
    assert task["input"] is None and task["outcome"] == "correct"


def test_a_graded_try_says_how_claude_code_ended(machine, repo):
    killed = "Command failed (exit 137): claude ..."
    machine.harbor["trials"] = [
        trial(0.0, "NetworkConnectionError", killed, said=printed(tool="curl: (7) Connection refused")),
        trial(0.0, "NonZeroAgentExitCodeError", FAILED, said=printed(**ENDINGS["conversation too long"][0])),
    ]
    log = run_json(machine, repo, "--agent", "claude", "--limit", "2")["log"]
    assert [task["error"]["text"] for task in show(repo, log)["tasks"]] == [
        "Claude Code stopped with exit code 137.",
        "Claude Code stopped with exit code 1. It said: Prompt is too long",
    ]


def test_a_key_that_is_no_longer_the_users_is_not_shown_either(machine, repo, monkeypatch):
    # As if it had been written after the files were gone through.
    monkeypatch.setattr(containers, "hide_key", lambda *_: [])
    files = {
        "claude-code.txt": STREAM + _line(type="result", result=f"The key is {KEY}."),
        "verifier/test-stdout.txt": f"env: {KEY}",
    }
    machine.harbor["trials"] = [
        trial(0.0, "AgentTimeoutError", f"With {KEY}") | {"files": files},
        trial(None, "RuntimeError", f"With {KEY}"),
    ]
    log = run_json(machine, repo, "--agent", "claude", "--limit", "2")["log"]
    for now in ("sk-ant-another-made-up-key-9876543210", ""):
        monkeypatch.setenv("ANTHROPIC_API_KEY", now)
        shown = json.dumps(show(repo, log)) + CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).output
        assert KEY not in shown and shown.count("[ANTHROPIC_API_KEY]") >= 4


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
    (secret / "stream.txt").write_text(STREAM, encoding="utf-8")
    (secret / "test-stdout.txt").write_text("private", encoding="utf-8")
    machine.harbor["trials"] = [trial(1.0)]
    log = run_json(machine, repo, "--agent", "claude", "--limit", "1")["log"]
    [folder] = [path for path in Path(log).iterdir() if path.is_dir()]
    (folder / "claude-code.txt").unlink()
    (folder / "claude-code.txt").symlink_to(secret / "stream.txt")
    (folder / "verifier").symlink_to(secret, target_is_directory=True)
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
        ({"podman": "command"}, "`docker` here is Podman, on which Harbor waits forever"),
        ({"podman": "engine"}, "`docker` here is Podman, on which Harbor waits forever"),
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
        assert "Colima" in result.output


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


LEFT = {
    "container": [["task-01__run0000__env", "c1"], ["task-02__run0001__verifier__trial", "c2"], ["someone-else", "c3"]],
    "network": [["task-01__run0000__env", "n1"], ["task-01__other00__env", "n2"]],
    "volume": [["someone-else", "v1"], ["task-01__run0000__env", "v2"]],
}


def removed(machine: Machine) -> list[list[str]]:
    return [asked for asked in machine.docker_was_asked if asked[1:2] == ["rm"]]


@pytest.mark.parametrize("how", ["finished", "crashed", "stopped", "had to be ended"])
def test_what_harbor_leaves_is_removed_however_it_ends(machine, repo, monkeypatch, how):
    monkeypatch.setattr(containers, "STOP_WAIT_S", 1)
    machine.harbor |= {"running": ["task-01", "Task.02"]}
    if how == "finished":
        machine.harbor["trials"] = [trial(1.0)]
    elif how == "crashed":
        machine.harbor |= {"exit": 137, "finish": False}
    else:
        machine.harbor |= {"wait": True, "ignore_stop": how != "stopped"}
        _when_started(repo, _thread.interrupt_main)
    machine.docker["projects"] = LEFT
    started = time.monotonic()
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert time.monotonic() - started < 60
    ended = {"finished": "1 of 1 correct", "crashed": "Harbor stopped with exit code 137."}
    assert ended.get(how, "Stopped before the end.") in result.output
    # This run's alone, with the volumes that have no name.
    assert removed(machine) == [
        ["container", "rm", "--force", "--volumes", "c1", "c2"],
        ["network", "rm", "--force", "n1"],
        ["volume", "rm", "--force", "v2"],
    ]
    assert "docker container" not in result.output


@pytest.mark.skipif(sys.platform == "win32", reason="what a program left running can't be found on Windows")
def test_a_program_that_harbor_leaves_running_makes_no_container_later(machine, repo):
    machine.harbor |= {"trials": [trial(1.0)], "orphan": [2, "task-01__run0000__env", "c9"], "running": ["task-01"]}
    assert gg_eval(machine, repo, "--agent", "claude", "--limit", "1").exit_code == 0
    time.sleep(2.5)
    assert not Path(machine.docker["record"] + ".made").exists()
    assert not psutil.pid_exists(int(Path(machine.harbor["record"] + ".orphan").read_text(encoding="utf-8")))


def test_docker_is_asked_again_for_what_an_ended_program_had_asked_it_for(machine, repo, monkeypatch):
    monkeypatch.setattr(containers, "STOP_WAIT_S", 1)
    machine.harbor |= {"wait": True, "ignore_stop": True, "running": ["task-01"]}
    machine.docker["later"] = {"container": [["task-01__run0000__env", "c9"]]}
    _when_started(repo, _thread.interrupt_main)
    gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert removed(machine) == [["container", "rm", "--force", "--volumes", "c9"]]


@pytest.mark.parametrize("how", ["finished", "stopped"])
def test_says_what_docker_could_not_remove(machine, repo, how):
    machine.harbor |= {"trials": [trial(1.0)], "running": ["task-01", "task-02"]}
    if how == "stopped":
        machine.harbor["wait"] = True
        _when_started(repo, _thread.interrupt_main)
    machine.docker |= {"projects": LEFT, "stuck": ["c2", "n1", "v2"]}
    output = gg_eval(machine, repo, "--agent", "claude", "--limit", "1").output
    for command in (
        "docker container rm --force --volumes c2",
        "docker network rm --force n1",
        "docker volume rm --force v2",
    ):
        assert f"To remove what is left: {command}\n" in output


@pytest.mark.parametrize("how", ["finished", "crashed", "stopped"])
def test_docker_that_does_not_say_what_is_left_is_not_taken_for_nothing_left(machine, repo, how):
    machine.harbor |= {"trials": [trial(1.0)], "running": ["task-01"], "wait": how == "stopped"}
    if how == "crashed":
        machine.harbor |= {"exit": 1, "finish": False}
    if how == "stopped":
        _when_started(repo, _thread.interrupt_main)
    machine.docker |= {"projects": LEFT, "unanswered": True}
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert (
        "Docker didn't say whether anything of this run is left, so its containers may still be there." in result.output
    )
    assert "`docker container ls --all`" in result.output and "task-01__run0000__" in result.output


def test_a_finished_run_carries_its_warnings_for_the_app(machine, repo):
    machine.harbor |= {"trials": [trial(1.0)], "running": ["task-01"]}
    machine.harbor["files"] = {"task-01__run0000/agent/image.bin": f"\0{KEY}"}
    machine.docker |= {"projects": LEFT, "stuck": ["c1"]}
    result = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    left, key = result["warnings"]
    assert "docker container rm --force --volumes c1" in left
    assert key.startswith("Your API key may be in these files") and key.endswith("image.bin")
    assert json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout) == [result]
    # From someone else's folder, nothing that a terminal acts on.
    about = Path(result["log"], "gg-eval.json")
    said = json.loads(about.read_text(encoding="utf-8")) | {"warnings": ["\x1b[2Jgone", 5, KEY]}
    about.write_text(json.dumps(said), encoding="utf-8")
    [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
    assert listed["warnings"] == [r"\x1b[2Jgone", "[ANTHROPIC_API_KEY]"]
    machine.harbor["files"], machine.docker["stuck"] = {}, []
    assert "warnings" not in run_json(machine, repo, "--agent", "claude", "--limit", "1")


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


@pytest.mark.parametrize("app_has_one", [False, True])
def test_an_agent_gets_its_own_key_and_every_other_is_taken_out_too(machine, repo, monkeypatch, app_has_one):
    """One for gg-eval's own models isn't the agent's, and with one added in the app it is used for nothing at all."""
    for_gg_eval, openais, added = 'sk-"for\\gg-eval"-9876543210', "sk-of-openai-9876543210", "sk-added-9876543210"
    monkeypatch.setenv("GG_EVAL_ONLY_ANTHROPIC_API_KEY", for_gg_eval)
    monkeypatch.setenv("OPENAI_API_KEY", openais)
    sent = []
    if app_has_one:
        monkeypatch.setattr(own_keys, "sent_on_stdin", lambda *, status: {"ANTHROPIC": {own_keys.KEY: added}})
        sent = ["--keys-on-stdin"]
    texts = " ".join([KEY, added if app_has_one else "", openais, for_gg_eval, json.dumps(json.dumps(for_gg_eval))])
    ended = trial(None, "RuntimeError", f"{KEY} {for_gg_eval}")
    ended["files"] |= {"agent/said.txt": texts}
    machine.harbor |= {"trials": [ended], "files": {"job.log": texts}}
    machine.write()
    args = ["run", EVAL, "--repo", str(repo), "--run-on", "api-key", "--agent", "claude", "--limit", "1", "--json"]
    result = CliRunner().invoke(app, [*sent, *args])
    assert machine.harbor_was_given["env"]["ANTHROPIC_API_KEY"] == (added if app_has_one else KEY)
    assert for_gg_eval not in str(machine.harbor_was_given)
    assert os.environ["ANTHROPIC_API_KEY"] == (added if app_has_one else for_gg_eval)
    source = "the one added in the app" if app_has_one else "from your shell"
    assert f"billed to your Anthropic API key, {source}." in result.stderr
    job = Path(json.loads(result.stdout)["log"])
    kept = [path.read_text(encoding="utf-8") for path in job.rglob("*") if path.is_file()]
    # And in what is shown, when they are still in a file.
    for text in (result.output, *kept, containers._visible(texts)):
        assert "0123456789" not in text and "9876543210" not in text
    for text in ((job / "job.log").read_text(encoding="utf-8"), containers._visible(texts)):
        assert text.count("[GG_EVAL_ONLY_ANTHROPIC_API_KEY]") == 2 and "[OPENAI_API_KEY]" in text
        assert text.count("[ANTHROPIC_API_KEY]") == (2 if app_has_one else 1)


def test_a_key_for_gg_evals_own_models_alone_runs_no_agent(machine, repo, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setenv("GG_EVAL_ONLY_ANTHROPIC_API_KEY", KEY)
    result = gg_eval(machine, repo, "--agent", "claude", "--limit", "1")
    assert result.exit_code == 1 and "not for your agent" in result.output and KEY not in result.output
    assert not Path(machine.harbor["record"]).exists()
    # Nor would Harbor be started without the check before it.
    with pytest.raises(containers.RunError, match="not for your agent"):
        containers.harbor_environment(containers.EVALS[EVAL], None, "/usr/bin")


@pytest.mark.parametrize("how", ["Ctrl-C", "SIGTERM"])
def test_a_finished_run_is_not_lost_to_a_stop_while_the_key_is_taken_out(machine, repo, monkeypatch, how):
    if how == "SIGTERM" and sys.platform == "win32":
        pytest.skip("Windows has no signal to send")
    before = [signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)]
    hidden = []
    real = containers.hide_key

    def hide_key(job: Path, key: str, name: str) -> list[Path]:
        if how == "Ctrl-C":
            _thread.interrupt_main()
        else:
            signal.raise_signal(signal.SIGTERM)
        # Where Python acts on it.
        time.sleep(0.01)
        hidden.append(job)
        return real(job, key, name)

    monkeypatch.setattr(containers, "hide_key", hide_key)
    machine.harbor |= {"trials": [trial(1.0)], "files": {"job.log": KEY}}
    result = run_json(machine, repo, "--agent", "claude", "--limit", "1")
    assert result["scores"]["correct"] == 1 and hidden == [Path(result["log"])]
    assert KEY not in Path(result["log"], "job.log").read_text(encoding="utf-8")
    assert [signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)] == before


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
    assert ["container", "rm", "--force", "--volumes", "c1"] in machine.docker_was_asked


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


def test_the_key_is_taken_out_of_text_of_any_size(tmp_path, monkeypatch):
    from gg_eval import hide_key

    monkeypatch.setattr(hide_key, "MOST_BINARY_BYTES", 200)
    monkeypatch.setattr(hide_key, "CHUNK_BYTES", 64)
    # At every place against the ends of the chunks it is read in.
    texts = {f"{n}.txt": f"{'x' * n}{KEY}{KEY} b{'y' * 300}{KEY}" for n in range(64)}
    texts["almost.txt"] = KEY[:-1] * 20
    for name, text in texts.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / "0.txt").chmod(0o640)
    assert hide_key.hide_key(tmp_path, KEY) == []
    for name, text in texts.items():
        assert (tmp_path / name).read_text(encoding="utf-8") == text.replace(KEY, "[ANTHROPIC_API_KEY]")
    if sys.platform != "win32":
        assert (tmp_path / "0.txt").stat().st_mode & 0o777 == 0o640
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(texts)


def test_hiding_the_key_leaves_alone_what_is_not_text(tmp_path, monkeypatch):
    from gg_eval import hide_key

    monkeypatch.setattr(hide_key, "MOST_BINARY_BYTES", 200)
    monkeypatch.setattr(hide_key, "CHUNK_BYTES", 64)
    files = {
        "clean.bin": b"\0" * 100,
        "clean.txt": b"nothing here",
        "huge.bin": b"\0" * 300,
        "late.bin": KEY.encode() + b"x" * 100 + b"\0",
        "with-key.bin": b"\0" + b"x" * 50 + KEY.encode(),
    }
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    left = hide_key.hide_key(tmp_path, KEY)
    assert [path.name for path in left] == ["huge.bin", "late.bin", "with-key.bin"]
    # Too short to be a key, and would be found everywhere.
    assert hide_key.hide_key(tmp_path, "nothing") == []
    assert {name: (tmp_path / name).read_bytes() for name in files} == files


# When gg-eval itself is stopped, as the desktop app does

RUN_WITH_FAKES = """
import json, sys
from gg_eval import containers
from gg_eval.cli import app

given = json.loads(sys.argv[1])
containers.UV, containers.DOCKER = given["uv"], given["docker"]
containers.SECOND_LOOK_S = 0.1
containers.PASSED = containers.PASSED | {"GG_TEST_DOCKER", "GG_TEST_HARBOR"}
tasks = tuple(containers.Needs(**task) for task in given["dataset"].pop("tasks"))
containers.EVALS[given["eval"]] = containers.Dataset(**given["dataset"], tasks=tasks)
app(args=given["args"], prog_name="gg-eval")
"""


def _start(machine: Machine, repo: Path, output, *args: str, keys: dict | None = None, **options) -> subprocess.Popen:
    """gg-eval in a process of its own, once its Harbor has started. `keys` are sent as the desktop app sends them."""
    process = _open(machine, repo, output, *args, keys=keys, **options)
    for _ in range(600):
        if list((repo / ".gg-eval" / "harbor").glob("*/started")):
            return process
        if process.poll() is not None:
            break
        time.sleep(0.05)
    process.kill()
    pytest.fail("Harbor didn't start: " + Path(output.name).read_text())


def _open(machine: Machine, repo: Path, output, *args: str, keys: dict | None = None, **options) -> subprocess.Popen:
    machine.write()
    given = {
        "uv": containers.UV,
        "docker": containers.DOCKER,
        "eval": EVAL,
        "dataset": dataclasses.asdict(containers.EVALS[EVAL]),
        "args": [
            *([] if keys is None else ["--keys-on-stdin"]),
            *("run", EVAL, "--repo", str(repo), "--agent", "claude", "--run-on", "api-key", "--limit", "1"),
            *args,
        ],
    }
    command = [sys.executable, "-c", RUN_WITH_FAKES, json.dumps(given)]
    process = subprocess.Popen(command, stdout=output, stderr=output, **options)
    if keys is not None:
        assert process.stdin
        os.write(process.stdin.fileno(), json.dumps(keys).encode() + b"\n")
    return process


@pytest.mark.parametrize("how", ["asked", "gone"])
def test_a_run_stops_when_its_standard_input_says_so(machine, repo, how, tmp_path):
    """As the desktop app stops it, on Windows too."""
    machine.harbor |= {"wait": True, "teardown_s": 1}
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


ADDED = "sk-ant-added-in-the-app-9876543210"


@pytest.mark.parametrize("how", ["asked", "asked in the same breath", "gone"])
def test_a_key_added_in_the_app_is_the_one_that_harbor_gets_and_the_run_can_still_be_stopped(
    machine, repo, how, tmp_path
):
    machine.harbor |= {"wait": True, "teardown_s": 0.5, "files": {"job.log": f"with {ADDED}"}}
    keys = {"ANTHROPIC": {"key": ADDED}}
    with open(tmp_path / "gg-eval.txt", "wb") as output:
        if how == "asked in the same breath":
            # The line of keys is read to its end and no further, and the stop is heard by who listens for it.
            process = _open(machine, repo, output, "--stop-on-stdin", keys=keys, stdin=subprocess.PIPE)
        else:
            process = _start(machine, repo, output, "--stop-on-stdin", keys=keys, stdin=subprocess.PIPE)
        assert process.stdin
        if how == "gone":
            process.stdin.close()
        else:
            process.stdin.write(b"stop\n")
            process.stdin.flush()
        # Before the run itself has begun, it ends as any command does on Ctrl-C.
        assert process.wait(timeout=60) in ((1, 130) if how == "asked in the same breath" else (1,))
    assert ADDED not in (tmp_path / "gg-eval.txt").read_text(encoding="utf-8")
    if how == "asked in the same breath":
        return
    given = machine.harbor_was_given
    # Not the one that is set where gg-eval was started.
    assert os.environ["ANTHROPIC_API_KEY"] == KEY and given["env"]["ANTHROPIC_API_KEY"] == ADDED
    assert not any(ADDED in arg for arg in given["args"])
    assert "ANTHROPIC_API_KEY" not in json.loads(Path(machine.docker["record"] + ".names").read_text(encoding="utf-8"))
    assert Path(machine.harbor["record"] + ".stopped").read_text() == "stop\n"
    [log] = (repo / ".gg-eval" / "harbor").glob("*/job.log")
    assert log.read_text(encoding="utf-8") == "with [ANTHROPIC_API_KEY]"


@pytest.mark.parametrize("sent", [{"held": True}, {"key": "sk-ant-oat01-a-plans"}])
def test_a_key_of_the_apps_that_cannot_be_used_stops_the_run_before_it_costs_anything(machine, repo, sent, tmp_path):
    with open(tmp_path / "gg-eval.txt", "wb") as output:
        keys = {"ANTHROPIC": sent}
        process = _open(machine, repo, output, "--stop-on-stdin", keys=keys, stdin=subprocess.PIPE)
        assert process.wait(timeout=60) == 1
    said = (tmp_path / "gg-eval.txt").read_text(encoding="utf-8")
    why = "can't read the key that was added in the app" if "held" in sent else "a sign-in to a Claude plan"
    assert "Terminal-Bench 4.1 CPU-only can't run yet:" in said and why in said
    # Nor is the one in the environment used in its place.
    assert not Path(machine.harbor["record"]).exists() and not (repo / ".gg-eval" / "harbor").exists()
    assert not any(asked[0] == "pull" for asked in machine.docker_was_asked)


def test_a_key_for_another_service_changes_nothing(machine, repo, tmp_path):
    machine.harbor["wait"] = True
    with open(tmp_path / "gg-eval.txt", "wb") as output:
        keys = {"OPENAI": {"key": "sk-made-up-openai"}, "MY_BOX": {"address": "https://box.example/v1"}}
        process = _start(machine, repo, output, "--stop-on-stdin", keys=keys, stdin=subprocess.PIPE)
        assert process.stdin
        process.stdin.close()
        assert process.wait(timeout=60) == 1
    given = machine.harbor_was_given
    assert given["env"]["ANTHROPIC_API_KEY"] == KEY
    assert not {name for name in given["names"] if name.startswith(("OPENAI", "MY_BOX", "GG_EVAL_ONLY"))}


def test_a_stopped_run_says_so_in_its_json(machine, repo, tmp_path):
    """Which the desktop app reads, with what it should know, and where the run's folder is."""
    machine.harbor |= {"wait": True, "running": ["task-01"]}
    machine.docker["unanswered"] = True
    with open(tmp_path / "gg-eval.txt", "wb") as output:
        process = _start(machine, repo, output, "--stop-on-stdin", "--json", "--progress", stdin=subprocess.PIPE)
        assert process.stdin
        process.stdin.write(b"stop\n")
        process.stdin.flush()
        assert process.wait(timeout=30) == 1
    lines = (tmp_path / "gg-eval.txt").read_text(encoding="utf-8").splitlines()
    [stopped] = [json.loads(line) for line in lines if line.startswith('{"event": "stopped"')]
    [job] = (repo / ".gg-eval" / "harbor").glob("*__*")
    assert stopped["log"] == str(job)
    assert stopped["message"].startswith("Stopped before the end.") and "may still be there" in stopped["message"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signals to send")
@pytest.mark.parametrize("how", ["killed", "asked, then killed"])
def test_harbor_removes_its_containers_when_gg_eval_is_killed(machine, repo, how, tmp_path):
    machine.harbor |= {"wait": True, "teardown_s": 1}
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
import json, logging
from pathlib import PurePosixPath

class ClaudeCode:
    calls = []
    logger = logging.getLogger("harbor")

    def __init__(self, logs_dir=None):
        self.logs_dir = logs_dir

    def populate_context_post_run(self, context):
        # Harbor's reads every session there, through links too, and writes what it makes of them.
        found = sorted((self.logs_dir / "sessions" / "projects").rglob("*.jsonl"))
        read = {path.name: path.read_text(encoding="utf-8") for path in found}
        context["printed"] = (self.logs_dir / "claude-code.txt").exists()
        if read:
            (self.logs_dir / "trajectory.json").write_text(json.dumps(read), encoding="utf-8")

    @property
    def remote_session_logs_dir(self):
        return PurePosixPath("/logs/agent/sessions")

    async def exec_as_root(self, environment, command, env=None, cwd=None, timeout_sec=None):
        self.calls.append(("exec_as_root", command))

    async def exec_as_agent(self, environment, command, env=None, cwd=None, timeout_sec=None):
        self.calls.append(("exec_as_agent", command))

    async def run(self, instruction, environment, context):
        self.calls.append(("run", instruction))
        for line in environment.prints:
            await environment.tell(line, "stdout")
"""

# What of Harbor's Docker the environment for gg-eval's runs changes.
STUB_DOCKER_ENVIRONMENT = """
import logging, shutil
from types import SimpleNamespace

class Capabilities(SimpleNamespace):
    def model_copy(self, update):
        return Capabilities(**{**vars(self), **update})

class DockerEnvironment:
    logger = logging.getLogger("harbor")

    def __init__(self, mounts=None, trial_paths=None, container=None, **options):
        self.mounts, self.trial_paths, self.container, self.options = mounts, trial_paths, container, options
        self.made, self.uploads = [], []
        # Harbor asks as it makes one.
        self.asked = self.capabilities.mounted

    async def start(self, force_build):
        self.started = force_build

    async def ensure_dirs(self, dirs):
        self.made += map(str, dirs)

    async def upload_dir(self, source_dir, target_dir):
        self.uploads.append((source_dir, target_dir))

    @staticmethod
    def is_main_service(service):
        return service in (None, "main")

    # As `docker cp`, which writes through a link, and beside what is there.
    async def _file(self, target_path):
        self.meanwhile(target_path)
        with open(target_path, "wb") as f:
            f.write((self.container / "reward.txt").read_bytes())

    async def _dir(self, target_dir):
        self.meanwhile(target_dir)
        shutil.copytree(self.container, target_dir, dirs_exist_ok=True)

    def meanwhile(self, target):
        pass

    async def download_file(self, source_path, target_path):
        await self._file(target_path)

    async def download_dir(self, source_dir, target_dir):
        await self._dir(target_dir)

    async def download_dir_filtered(self, *, source_dir, target_dir, include=None, exclude=None, protect=None):
        await self._dir(target_dir)

    async def download_dir_with_exclusions(self, *, source_dir, target_dir, exclude):
        await self._dir(target_dir)

    async def service_download_file(self, source_path, target_path, *, service=None):
        if self.is_main_service(service):
            return await self.download_file(source_path, target_path)
        await self._file(target_path)

    async def service_download_dir(self, source_dir, target_dir, *, service=None):
        if self.is_main_service(service):
            return await self.download_dir(source_dir, target_dir)
        await self._dir(target_dir)

    async def service_download_dir_with_exclusions(self, *, source_dir, target_dir, exclude, service=None):
        if self.is_main_service(service):
            return await self.download_dir_with_exclusions(
                source_dir=source_dir, target_dir=target_dir, exclude=exclude
            )
        await self._dir(target_dir)

    @property
    def capabilities(self):
        return Capabilities(mounted=True, disable_internet=True)
"""

STUB_PATHS = """
from pathlib import PurePosixPath

class EnvironmentPaths:
    agent_dir = PurePosixPath("/logs/agent")
    verifier_dir = PurePosixPath("/logs/verifier")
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
    inside = ("agents", "agents/installed", "cli", "environments", "environments/docker", "models", "models/trial")
    for package in ("harbor", *(f"harbor/{name}" for name in inside)):
        (root / package).mkdir(parents=True)
        (root / package / "__init__.py").write_text("", encoding="utf-8")
    (root / "harbor/agents/installed/claude_code.py").write_text(STUB_CLAUDE_CODE, encoding="utf-8")
    (root / "harbor/cli/main.py").write_text(STUB_APP, encoding="utf-8")
    (root / "harbor/environments/docker/docker.py").write_text(STUB_DOCKER_ENVIRONMENT, encoding="utf-8")
    (root / "harbor/models/trial/paths.py").write_text(STUB_PATHS, encoding="utf-8")
    return root


@pytest.fixture
def harbor_agent(stub_harbor, monkeypatch):
    monkeypatch.syspath_prepend(str(stub_harbor))
    monkeypatch.setitem(sys.modules, "no_links", no_links)
    before = set(sys.modules)
    spec = importlib.util.spec_from_file_location("harbor_agent_under_test", containers.LAUNCHER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    for name in set(sys.modules) - before:
        del sys.modules[name]


def _folders_of(*names: str) -> list[dict[str, str]]:
    return [{"type": "bind", "source": f"/here/{name}", "target": f"/logs/{name}"} for name in names]


def test_the_folder_of_the_grade_is_in_no_container(harbor_agent):
    """An agent could write its own grade there. And Docker Desktop for Mac lets anyone in a container read such a
    folder, where tests that keep theirs private don't run."""
    Docker = harbor_agent.DockerWithPrivateGrading
    agents = Docker(mounts=_folders_of("verifier", "agent", "artifacts"), network_policy="none")
    # What it prints and hands in is here even when Harbor is killed.
    assert agents.mounts == _folders_of("agent", "artifacts") and agents.capabilities.mounted and agents.asked
    tests = Docker(mounts=_folders_of("verifier"), network_policy="none")
    assert not tests.mounts and not tests.capabilities.mounted and not tests.asked
    for made in (agents, tests):
        # Harbor's own in all else.
        assert made.capabilities.disable_internet and made.options == {"network_policy": "none"}
        asyncio.run(made.start(force_build=False))
        assert made.started is False
    # The agent finds an empty folder there all the same. Harbor makes the tests' one.
    assert (agents.made, tests.made) == (["/logs/verifier"], [])


@pytest.fixture
def graded(harbor_agent, tmp_path):
    """The container of a task's tests, which gave 0, and the folder that Harbor reads the grade from."""
    container, folder = tmp_path / "container", tmp_path / "trial" / "verifier"
    container.mkdir()
    folder.mkdir(parents=True)
    (container / "reward.txt").write_text("0", encoding="utf-8")
    paths = SimpleNamespace(verifier_dir=folder, trial_dir=folder.parent)
    return harbor_agent.DockerWithPrivateGrading(
        mounts=_folders_of("verifier"), trial_paths=paths, container=container
    ), folder


def _copy_out(made, folder: Path, how: str) -> None:
    if how == "filtered":
        asyncio.run(made.download_dir_filtered(source_dir="/logs/verifier", target_dir=folder, include=["*"]))
    else:
        asyncio.run(made.download_dir(source_dir="/logs/verifier", target_dir=folder))


@pytest.mark.parametrize("how", ["whole", "filtered"])
def test_the_grade_comes_only_from_the_tests_container(graded, tmp_path, how):
    made, folder = graded
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept.txt").write_text("the user's", encoding="utf-8")
    for name, text in {"reward.json": '{"reward": 1}', "reward.txt": "1", "test-stdout.txt": "All passed."}.items():
        (folder / name).write_text(text, encoding="utf-8")
    (folder / "more").mkdir()
    (folder / "more" / "reward.json").write_text("1", encoding="utf-8")
    if sys.platform != "win32":
        (folder / "link").symlink_to(outside, target_is_directory=True)
        (folder / "more" / "link").symlink_to(outside, target_is_directory=True)
        (folder / "file-link").symlink_to(outside / "kept.txt")
    _copy_out(made, folder, how)
    assert {path.name: path.read_text(encoding="utf-8") for path in folder.iterdir()} == {"reward.txt": "0"}
    assert (outside / "kept.txt").read_text(encoding="utf-8") == "the user's"
    # Another folder is left as it is.
    _copy_out(made, outside, how)
    assert sorted(path.name for path in outside.iterdir()) == ["kept.txt", "reward.txt"]


@pytest.mark.parametrize("how", ["whole", "filtered"])
def test_there_is_no_grade_when_the_folder_for_it_cannot_be_emptied(graded, monkeypatch, how):
    made, folder = graded
    (folder / "reward.json").write_text('{"reward": 1}', encoding="utf-8")

    def refuse(path: Path, missing_ok: bool = False) -> None:
        raise PermissionError(path)

    monkeypatch.setattr(Path, "unlink", refuse)
    # Which Harbor ends the task on, before it reads a grade.
    with pytest.raises(PermissionError):
        _copy_out(made, folder, how)
    assert not (folder / "reward.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_the_folder_of_the_grade_is_never_a_link(graded, tmp_path):
    made, folder = graded
    folder.rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept.txt").write_text("the user's", encoding="utf-8")
    folder.symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="is a link"):
        _copy_out(made, folder, "whole")
    assert (outside / "kept.txt").exists()


COPIES = {
    "a file": lambda made, to: made.download_file("/app/out", to / "reward.txt"),
    "a folder": lambda made, to: made.download_dir("/app", to),
    "some of a folder": lambda made, to: made.download_dir_filtered(source_dir="/app", target_dir=to, include=["*"]),
    "most of a folder": lambda made, to: made.download_dir_with_exclusions(
        source_dir="/app", target_dir=to, exclude=["x"]
    ),
    "a service's file": lambda made, to: made.service_download_file("/app/out", to / "reward.txt", service="api"),
    "a service's folder": lambda made, to: made.service_download_dir("/app", to, service="api"),
    "most of a service's folder": lambda made, to: made.service_download_dir_with_exclusions(
        source_dir="/app", target_dir=to, exclude=["x"], service="api"
    ),
    "the agent's own, as a service": lambda made, to: made.service_download_dir("/app", to, service="main"),
}


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
@pytest.mark.parametrize("when", ["before", "meanwhile"])
@pytest.mark.parametrize("planted", ["a link to a file", "a link to a folder", "a link on the way"])
@pytest.mark.parametrize("copied", COPIES)
def test_nothing_is_copied_out_of_a_container_through_a_link(graded, tmp_path, copied, planted, when):
    """A link that an agent hands in is copied as a link, and Harbor copies the same again when it is stopped."""
    made, folder = graded
    outside, to = tmp_path / "outside", folder.parent / "artifacts" / "app"
    outside.mkdir()
    (outside / "reward.txt").write_text("the user's", encoding="utf-8")
    to.mkdir(parents=True)

    def plant(target: Path) -> None:
        # Where the copy goes first is in no folder that a container has.
        assert target == to or Path(target).relative_to(folder.parent).parts[0].startswith(".gg-eval-")
        if planted == "a link to a file":
            (to / "reward.txt").symlink_to(outside / "reward.txt")
        else:
            place = to if planted == "a link to a folder" else to.parent
            shutil.rmtree(place)
            leads = outside if place == to else tmp_path / "above"
            leads.mkdir(exist_ok=True)
            place.symlink_to(leads, target_is_directory=True)

    if when == "before":
        plant(to)
    else:
        made.meanwhile = plant
    asyncio.run(COPIES[copied](made, to))
    assert (outside / "reward.txt").read_text(encoding="utf-8") == "the user's"
    assert [path.name for path in outside.iterdir()] == ["reward.txt"]
    assert not list((tmp_path / "above").glob("*"))
    assert (to / "reward.txt").read_text(encoding="utf-8") == "0" and not (to / "reward.txt").is_symlink()
    assert not to.is_symlink() and not to.parent.is_symlink()
    # Nothing is left of the way there.
    assert sorted(path.name for path in folder.parent.iterdir()) == ["artifacts", "verifier"]


def test_what_harbor_copies_to_a_folder_of_its_own_goes_straight_there(graded, tmp_path):
    made, _ = graded
    asked = []
    made.meanwhile = asked.append
    asyncio.run(made.download_file("/app/out", tmp_path / "reward.txt"))
    assert asked == [tmp_path / "reward.txt"] and asked[0].read_text(encoding="utf-8") == "0"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permissions")
def test_a_copied_folder_keeps_the_permissions_that_docker_gave_it(graded):
    made, folder = graded
    (made.container / "closed").mkdir(0o500)
    made.container.chmod(0o500)
    asyncio.run(made.download_dir("/logs/verifier", folder))
    assert stat.S_IMODE(folder.stat().st_mode) == 0o500
    # And makes way for the next all the same.
    to = folder.parent / "artifacts" / "app"
    for _ in range(2):
        asyncio.run(made.download_dir("/app", to / "inside"))
        asyncio.run(made.download_dir("/app", to))
    assert (to / "reward.txt").read_text(encoding="utf-8") == "0"
    assert stat.S_IMODE((to / "closed").stat().st_mode) == 0o500


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_without_folder_handles_links_are_looked_for_first(tmp_path):
    """As on Windows, which has none."""
    trial, made, old, outside = (tmp_path / name for name in ("trial", "made", "old", "outside"))
    for folder in (trial, made / "both", old, outside):
        folder.mkdir(parents=True)
    (made / "one.txt").write_text("new", encoding="utf-8")
    (outside / "one.txt").write_text("the user's", encoding="utf-8")
    (trial / "agent").symlink_to(outside, target_is_directory=True)
    names = ["both", "one.txt"]
    no_links._put_in_by_path(trial, ("agent", "app"), made, names, ["gone.json"], old)
    assert sorted(path.name for path in (trial / "agent" / "app").iterdir()) == names
    assert (outside / "one.txt").read_text(encoding="utf-8") == "the user's" and len(list(outside.iterdir())) == 1
    # A link in the place of a file.
    (made / "one.txt").write_text("newer", encoding="utf-8")
    (trial / "agent" / "app" / "one.txt").unlink()
    (trial / "agent" / "app" / "one.txt").symlink_to(outside / "one.txt")
    (trial / "agent" / "app" / "gone.json").symlink_to(outside / "one.txt")
    no_links._put_in_by_path(trial, ("agent", "app"), made, ["one.txt"], ["gone.json"], old)
    assert sorted(path.name for path in (trial / "agent" / "app").iterdir()) == names
    assert (trial / "agent" / "app" / "one.txt").read_text(encoding="utf-8") == "newer"
    assert (outside / "one.txt").read_text(encoding="utf-8") == "the user's"


def test_nothing_is_put_out_of_the_trials_folder(tmp_path):
    (tmp_path / "trial").mkdir()
    (tmp_path / "made").mkdir()
    with pytest.raises(ValueError):
        no_links.put_in(tmp_path / "trial", tmp_path / "trial" / ".." / "out", tmp_path / "made")
    with pytest.raises(ValueError):
        no_links.put_in(tmp_path / "trial", tmp_path / "out", tmp_path / "made")


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_a_link_that_an_agent_hands_in_is_not_followed_on_this_computer(harbor_agent, tmp_path):
    (tmp_path / "private").mkdir()
    (tmp_path / "out").symlink_to(tmp_path / "private", target_is_directory=True)
    made = harbor_agent.DockerWithPrivateGrading(mounts=_folders_of("verifier"))
    asyncio.run(made.upload_dir(tmp_path / "out", "/app/out"))
    asyncio.run(made.upload_dir(source_dir=tmp_path / "private", target_dir="/app/out"))
    assert made.uploads == [(tmp_path / "private", "/app/out")]


def test_what_claude_code_prints_is_kept_out_of_the_agents_reach_as_it_is_printed(harbor_agent, tmp_path):
    logs = tmp_path / "trial" / "agent"
    logs.mkdir(parents=True)
    kept = tmp_path / "trial" / "claude-code.txt"

    class Killed(Exception):
        pass

    class Ending(Container):
        @contextlib.contextmanager
        def scoped_output_callback(self, tell):
            async def then_killed(text: str, stream: str) -> None:
                await tell(text, stream)
                if text == "two\n":
                    raise Killed

            self.tell = then_killed
            yield

    container = Ending(None)
    container.prints = ["one é\n", "two\n"]
    with pytest.raises(Killed):
        asyncio.run(harbor_agent.ClaudeCodeWithRepoFiles(logs).run("Fix it.", container, None))
    assert kept.read_text(encoding="utf-8") == "one é\ntwo\n" and not list(logs.iterdir())


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
@pytest.mark.parametrize("planted", ["nothing", "a file's link", "a folder's link", "a pipe", "a folder"])
def test_harbor_reads_and_writes_the_agents_logs_through_no_link(harbor_agent, tmp_path, planted):
    outside, logs = tmp_path / "outside", tmp_path / "trial" / "agent"
    outside.mkdir()
    (outside / "private.jsonl").write_text("private", encoding="utf-8")
    projects = logs / "sessions" / "projects"
    (projects / "app").mkdir(parents=True)
    (projects / "app" / "1.jsonl").write_text("mine", encoding="utf-8")
    (logs.parent / "claude-code.txt").write_text("printed", encoding="utf-8")
    trajectory = logs / "trajectory.json"
    if planted == "a file's link":
        (projects / "app" / "2.jsonl").symlink_to(outside / "private.jsonl")
        trajectory.symlink_to(outside / "private.jsonl")
    elif planted == "a folder's link":
        shutil.rmtree(projects)
        projects.symlink_to(outside, target_is_directory=True)
        trajectory.symlink_to(outside, target_is_directory=True)
    elif planted == "a pipe":
        os.mkfifo(projects / "app" / "2.jsonl")
        os.mkfifo(trajectory)
    elif planted == "a folder":
        trajectory.mkdir()
    agent, context = harbor_agent.ClaudeCodeWithRepoFiles(logs), {}
    agent.populate_context_post_run(context)
    assert context == {"printed": True} and agent.logs_dir == logs
    if planted == "a folder's link":
        assert not os.path.lexists(trajectory)
    else:
        assert not trajectory.is_symlink()
        assert json.loads(trajectory.read_text(encoding="utf-8")) == {"1.jsonl": "mine"}
    assert [path.name for path in outside.iterdir()] == ["private.jsonl"]
    assert (outside / "private.jsonl").read_text(encoding="utf-8") == "private"


def test_a_run_killed_while_harbor_reads_the_logs_leaves_no_copy_elsewhere(harbor_agent, monkeypatch, tmp_path):
    """Where the key would stay in it. What is in the trial's folder has it taken out."""
    trial, temp = tmp_path / "job" / "trial", tmp_path / "temp"
    session = trial / "agent" / "sessions" / "projects" / "app" / "1.jsonl"
    session.parent.mkdir(parents=True)
    temp.mkdir()
    session.write_text(KEY, encoding="utf-8")
    (trial / "claude-code.txt").write_text(KEY, encoding="utf-8")
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    found = {}

    def killed(self, context) -> None:
        copies = [path for path in self.logs_dir.rglob("*") if path.is_file()]
        assert len(copies) == 2 and not list(temp.iterdir())
        # Nor in the folder that the agent has.
        assert not any(path.is_relative_to(trial / "agent") for path in copies)
        assert containers.hide_key(tmp_path / "job", KEY) == []
        found.update({path.name: path.read_text(encoding="utf-8") for path in copies})

    monkeypatch.setattr(harbor_agent.ClaudeCode, "populate_context_post_run", killed)
    harbor_agent.ClaudeCodeWithRepoFiles(trial / "agent").populate_context_post_run({})
    assert found == dict.fromkeys(["1.jsonl", "claude-code.txt"], "[ANTHROPIC_API_KEY]")
    assert sorted(path.name for path in trial.iterdir()) == ["agent", "claude-code.txt"]


class Container:
    """What of Harbor's environment the agent uses."""

    def __init__(self, default_user: str | None) -> None:
        self.default_user = default_user
        self.uploads: list[tuple[str, str]] = []
        self.prints: list[str] = []

    @contextlib.contextmanager
    def scoped_output_callback(self, tell):
        self.tell = tell
        yield

    async def upload_dir(self, source, target):
        self.uploads.append((source, target))


@pytest.mark.parametrize("user", [None, "agent"])
def test_the_agents_own_user_puts_the_files_where_claude_code_reads_them(harbor_agent, monkeypatch, tmp_path, user):
    """An image can have a user that Harbor doesn't know of, when it has None."""
    container, agent = Container(user), harbor_agent.ClaudeCodeWithRepoFiles(tmp_path / "agent")
    monkeypatch.setenv("GG_EVAL_CLAUDE_FILES", str(tmp_path))
    asyncio.run(agent.run("Fix it.", container, None))
    uploaded = "/tmp/gg-eval-claude-files"
    # Root makes nothing in the folder that Claude Code writes to.
    assert container.uploads == [(str(tmp_path), uploaded)]
    assert agent.calls == [
        ("exec_as_root", f"mkdir -p {uploaded}"),
        ("exec_as_root", f"chmod -R a+rX {uploaded}"),
        ("exec_as_agent", f"mkdir -p /logs/agent/sessions && cp -R {uploaded}/. /logs/agent/sessions/"),
        ("exec_as_root", f"rm -rf {uploaded}"),
        ("run", "Fix it."),
    ]
    agent.calls.clear()
    monkeypatch.delenv("GG_EVAL_CLAUDE_FILES")
    asyncio.run(agent.run("Fix it.", container, None))
    assert agent.calls == [("run", "Fix it.")]


@pytest.mark.skipif(sys.platform == "win32", reason="the commands are for a Linux container")
def test_the_uploaded_files_can_be_read_and_written_by_the_agents_user(harbor_agent, monkeypatch, tmp_path):
    source, root = tmp_path / "source", tmp_path / "container"
    for name in ("CLAUDE.md", "rules/tests.md", "skills/.hidden/SKILL.md"):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(name, encoding="utf-8")
    # As from someone whose files are their own alone.
    for path in (source, *source.rglob("*")):
        path.chmod(0o700 if path.is_dir() else 0o600)
    (root / "tmp").mkdir(parents=True)

    async def execute(self, environment, command, **_):
        here = command.replace("/tmp/", f"{root}/tmp/").replace("/logs/", f"{root}/logs/")
        subprocess.run(["bash", "-c", here], check=True)

    class Here(Container):
        async def upload_dir(self, source, target):
            shutil.copytree(source, f"{root}{target}", dirs_exist_ok=True)

    agent = harbor_agent.ClaudeCodeWithRepoFiles(tmp_path / "agent")
    monkeypatch.setattr(type(agent), "exec_as_root", execute)
    monkeypatch.setattr(type(agent), "exec_as_agent", execute)
    monkeypatch.setenv("GG_EVAL_CLAUDE_FILES", str(source))
    asyncio.run(agent.run("Fix it.", Here(None), None))
    sessions = root / "logs" / "agent" / "sessions"
    (sessions / "debug").mkdir()
    found = {path.relative_to(sessions).as_posix() for path in sessions.rglob("*") if path.is_file()}
    assert found == {"CLAUDE.md", "rules/tests.md", "skills/.hidden/SKILL.md"}
    assert not list((root / "tmp").iterdir())


def test_files_that_cannot_be_uploaded_end_the_try_before_the_tasks_tests(harbor_agent, monkeypatch, tmp_path):
    async def failed(self, environment, command, **_):
        # As Harbor's own is, which it goes on from to the tests.
        raise RuntimeError("Command failed (exit 1): mkdir ...")

    agent = harbor_agent.ClaudeCodeWithRepoFiles(tmp_path / "agent")
    monkeypatch.setattr(type(agent), "exec_as_agent", failed)
    monkeypatch.setenv("GG_EVAL_CLAUDE_FILES", str(tmp_path))
    with pytest.raises(harbor_agent.RepoFilesError, match="couldn't be put in the container: Command failed"):
        asyncio.run(agent.run("Fix it.", Container(None), None))
    assert ("run", "Fix it.") not in agent.calls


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
    tasks = containers.dataset(e, here, print)
    assert tasks.name == "terminal-bench" and len(list(tasks.iterdir())) == TASKS + 3
    given = json.loads(Path(machine.harbor["record"] + ".download").read_text(encoding="utf-8"))
    at = given["args"].index("harbor")
    assert given["args"][at - 1] == "harbor==0.23.1.dev202609170426"
    digest = "sha256:5881c1b1c74a96f07baef00a7c869e09802704bc0dc912c870e7acccc11440da"
    assert given["args"][at : at + 3] == ["harbor", "download", f"terminal-bench/terminal-bench@{digest}"]
    # Nothing that only a run needs.
    assert "ANTHROPIC_API_KEY" not in given["names"] and "HARBOR_TELEMETRY" in given["names"]
    monkeypatch.setattr(containers, "_download", lambda *args: pytest.fail("downloaded again"))
    assert containers.dataset(e, here, print) == tasks


@pytest.mark.parametrize("change", ["a file's text", "a file more", "a task less"])
def test_tasks_that_are_not_as_published_are_refused(machine, change):
    e, here = _downloaded(machine)
    tasks = containers.dataset(e, here, print)
    # What a system or an editor leaves behind is no change.
    (tasks / "task-03" / "environment" / ".DS_Store").write_text("x", encoding="utf-8")
    (tasks / "task-03" / "environment" / "__pycache__").mkdir()
    (tasks / "task-03" / "environment" / "__pycache__" / "x.cpython-312.pyc").write_text("x", encoding="utf-8")
    # Nor is a task that isn't one of the eval's, which is never run.
    shutil.rmtree(tasks / "gpu-1")
    write_task(tasks, "task-99")
    assert containers.dataset(e, here, print) == tasks
    if change == "a file's text":
        (tasks / "task-03" / "task.toml").write_text("[agent]\ntimeout_sec = 99999.0\n", encoding="utf-8")
    elif change == "a file more":
        (tasks / "task-03" / "environment" / "hint.txt").write_text("The answer is 4.", encoding="utf-8")
    else:
        shutil.rmtree(tasks / "task-03")
    with pytest.raises(containers.RunError, match="doesn't have Terminal-Bench 4.1 CPU-only as it was published"):
        containers.dataset(e, here, print)


def test_a_digest_is_made_as_harbor_makes_it(tmp_path):
    files = {
        "task.toml": b"a",
        "instruction.md": b"b",
        "README.md": b"r",
        "trajectory.json": b"{}",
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
    # And what it says when it is given 15 GB.
    machine.docker["memory"] = int(14.6 * 2**30)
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
import asyncio, contextlib, inspect, io, json, os, sys
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
import dotenv
import harbor_agent
from harbor.agents.installed.claude_code import ClaudeCode
from harbor.cli.main import app
from harbor.environments.base import BaseEnvironment
from harbor.environments.docker.docker import DockerEnvironment
from harbor.models.agent.context import AgentContext
from harbor.agents.installed import base
from harbor.publisher.packager import Packager
from harbor.trial.errors import AgentTimeoutError

import harbor.cli.jobs
from harbor.agents.factory import AgentFactory
from harbor.environments.factory import EnvironmentFactory
from harbor.models.task.config import EnvironmentConfig, NetworkPolicy
from harbor.models.trial.paths import TrialPaths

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

    @contextlib.contextmanager
    def scoped_output_callback(self, tell):
        yield

    async def upload_file(self, source_path, target_path):
        self.copied[str(target_path)] = Path(source_path).read_text(encoding="utf-8")


asyncio.run(built.run("Do it.", Container(), AgentContext()))

# What Harbor makes of the agent's folder, with a link in the place of what it writes.
logs = Path(sys.argv[2])
session = logs / "sessions" / "projects" / "app" / "1.jsonl"
session.parent.mkdir(parents=True)
said = {"role": "assistant", "model": "m", "content": [], "usage": {"input_tokens": 2, "output_tokens": 3}}
session.write_text(json.dumps({"type": "assistant", "uuid": "u", "sessionId": "s", "message": said}))
outside = logs.parent / "outside"
outside.write_text("the user's")
(logs / "trajectory.json").symlink_to(outside)
after = AgentContext()
built.populate_context_post_run(after)


# The containers of a task and of its tests, as Harbor makes them from these arguments. None is started, and Docker
# isn't asked whether it can keep one off the internet.
DockerEnvironment._egress_control_kernel_support = classmethod(lambda cls: True)


# `docker cp` out of a container, which writes through a link.
async def compose(self, command, **options):
    source, target = command[1:]
    with open(Path(target, "out") if source.endswith("/.") else target, "w") as f:
        f.write("the agent's")


def copied(trial):
    made = EnvironmentFactory.create_environment_from_config(
        config.environment,
        environment_dir=Path(sys.argv[5]) / "environment",
        environment_name="task-00",
        session_id="task-00__x",
        trial_paths=TrialPaths(trial),
        task_env_config=EnvironmentConfig(docker_image="made-up"),
    )
    made._run_docker_compose_command = compose.__get__(made)
    got = []
    for n, copy in enumerate([
        lambda to: made.download_file("/app/out", to / "out"),
        lambda to: made.download_dir("/app", to),
        lambda to: made.service_download_file("/app/out", to / "out", service="api"),
        lambda to: made.service_download_dir("/app", to, service="api"),
        lambda to: made.service_download_file("/app/out", to / "out", service="main"),
        lambda to: made.service_download_dir("/app", to, service="main"),
    ]):
        for place in ("out", "."):
            to = trial / f"artifacts-{n}{len(place)}{place == '.'}" / "app"
            to.parent.mkdir(parents=True)
            private = trial.parent / f"private-{to.parent.name}"
            private.mkdir()
            (private / "out").write_text("the user's")
            if place == ".":
                to.symlink_to(private)
            else:
                to.mkdir()
                (to / "out").symlink_to(private / "out")
            asyncio.run(copy(to))
            got.append([(private / "out").read_text(), len(list(private.iterdir())), (to / "out").read_text()])
    return got


def container(network, *folders):
    made = EnvironmentFactory.create_environment_from_config(
        config.environment,
        environment_dir=Path(sys.argv[5]) / "environment",
        environment_name="task-00",
        session_id="task-00__x",
        trial_paths=TrialPaths(Path(sys.argv[2])),
        task_env_config=EnvironmentConfig(docker_image="made-up"),
        mounts=[{"type": "bind", "source": "/x", "target": f"/logs/{name}"} for name in folders],
        network_policy=NetworkPolicy(network_mode=network),
    )
    can = made.capabilities
    return [type(made).__name__, can.mounted, len(made._mounts), can.disable_internet, can.docker_compose]


containers = [
    container(network, *folders)
    for network in ("public", "no-network")
    for folders in (["verifier", "agent", "artifacts"], ["verifier"])
]
[started] = [said for said in Container.ran if "claude --verbose" in said["command"]]
print(json.dumps({
    "config": {
        "n_attempts": config.n_attempts,
        "max_retries": config.retry.max_retries,
        "n_concurrent": config.n_concurrent_trials,
        "environment": config.environment.import_path,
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
    "no_such_errors": [name for name in json.loads(sys.argv[3]) if not hasattr(base, name)],
    "agent_exits": sorted(
        name
        for name, made in vars(base).items()
        if isinstance(made, type) and issubclass(made, base.NonZeroAgentExitCodeError)
    ),
    "error_patterns": [[known.pattern, known.exception.__name__] for known in ClaudeCode.ERROR_PATTERNS],
    "exec_as_agent": list(inspect.signature(ClaudeCode.exec_as_agent).parameters)[:3],
    "containers": containers,
    "read": [after.n_output_tokens, (logs / "trajectory.json").is_symlink(), outside.read_text()],
    "copied_out": copied(logs.parent / "copies"),
    "downloads": sorted(name for name in dir(DockerEnvironment) if "download" in name and name[0] != "_"),
    "download_dir": list(inspect.signature(DockerEnvironment.download_dir).parameters),
    "download_dir_filtered": list(inspect.signature(DockerEnvironment.download_dir_filtered).parameters),
    "scoped_output_callback": hasattr(BaseEnvironment, "scoped_output_callback"),
    "no_network": [
        name
        for name in (
            "_engine_cmd",
            "_EGRESS_CONTROL_KERNEL_PROBE_IMAGE",
            "_egress_control_kernel_support",
            "_EGRESS_CONTROL_SIDECAR_DOCKER_NAME",
            "_EGRESS_CONTROL_SIDECAR_CONTEXT_PATH",
            "_egress_control_sidecar_dockerfile_path",
        )
        if not hasattr(DockerEnvironment, name)
    ],
    "timed_out": AgentTimeoutError.__name__,
    "digest": Packager.compute_content_hash(Path(sys.argv[5]))[0],
    "app": callable(app),
    "started": started,
    "copied": {name: json.loads(text) for name, text in Container.copied.items()},
    "reads_dotenv": dotenv.load_dotenv(stream=io.StringIO("GG_FROM_DOTENV=1")) or "GG_FROM_DOTENV" in os.environ,
}))
"""


@pytest.mark.skipif(_harbor_python() is None, reason="Harbor isn't installed here. GG_EVAL_HARBOR_PYTHON names one.")
def test_what_gg_eval_needs_from_harbor(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    python = _harbor_python()
    assert python
    tasks = tmp_path / "tasks"
    write_task(tasks, "task-00")
    (tasks / "task-00" / "tests").mkdir()
    (tasks / "task-00" / "tests" / "test.sh").write_text("true\n", encoding="utf-8")
    (tasks / "task-00" / "tests" / ".DS_Store").write_text("x", encoding="utf-8")
    # Everything that Harbor takes to be of a task, and a file that it doesn't.
    for name in ("README.md", "trajectory.json", "notes.txt"):
        if not (tasks / "task-00" / name).exists():
            (tasks / "task-00" / name).write_text("{}", encoding="utf-8")
    job, logs = tmp_path / "jobs" / "a-job", tmp_path / "trial" / "agent"
    logs.mkdir(parents=True)
    args = containers.harbor_args(tasks, ["task-00"], "anthropic/claude-sonnet-5-5", False, job)
    launcher = [
        str(containers.LAUNCHER.parent),
        str(logs),
        json.dumps([containers.TIMED_OUT, *containers.AGENT_EXITS]),
        json.dumps(args),
    ]
    done = subprocess.run(
        [python, "-c", CHECK_HARBOR, *launcher, str(tasks / "task-00")],
        capture_output=True,
        text=True,
        env=containers.harbor_environment(containers.EVALS[EVAL], None, os.environ["PATH"]),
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
    assert found["subclass"] and found["app"]
    assert found["sessions"] == "/logs/agent/sessions" and found["sessions_is_posix"]
    assert found["run"] == ["self", "instruction", "environment", "context"]
    assert found["exec_as_root"] == ["self", "environment", "command"]
    name = "DockerWithPrivateGrading"
    assert found["containers"] == [
        [name, True, 2, False, True],
        [name, False, 0, False, True],
        [name, True, 2, True, True],
        [name, False, 0, True, True],
    ]
    assert found["read"] == [3, False, "the user's"] and found["scoped_output_callback"]
    assert found["copied_out"] == [["the user's", 1, "the agent's"]] * 12
    # Each is guarded in harbor_agent.py.
    assert found["downloads"] == [
        "download_dir",
        "download_dir_filtered",
        "download_dir_with_exclusions",
        "download_file",
        "service_download_dir",
        "service_download_dir_with_exclusions",
        "service_download_file",
    ]
    assert found["download_dir"] == ["self", "source_dir", "target_dir"]
    assert found["download_dir_filtered"] == ["self", "source_dir", "target_dir", "include", "exclude", "protect"]
    assert found["no_network"] == []
    assert found["exec_as_agent"] == ["self", "environment", "command"]
    assert found["agent_exits"] == sorted(containers.AGENT_EXITS)
    patterns = TESTS / "fixtures" / "harbor" / "error-patterns.json"
    assert found["error_patterns"] == json.loads(patterns.read_text(encoding="utf-8"))
    assert found["upload_dir"] == ["self", "source_dir", "target_dir"]
    assert found["no_such_errors"] == [found["timed_out"]] == ["AgentTimeoutError"]
    assert containers.tasks_digest(tasks, ["task-00"]) == hashlib.sha256(found["digest"].encode()).hexdigest()
    assert found["config"] == {
        "n_attempts": 1,
        "max_retries": 0,
        "n_concurrent": containers.CONCURRENT,
        "environment": "harbor_agent:DockerWithPrivateGrading",
        "delete": True,
        "tasks": ["task-00"],
        "jobs_dir": str(job.parent),
        "job_name": "a-job",
        "model": "anthropic/claude-sonnet-5-5",
        "agent": "ClaudeCodeWithRepoFiles",
        "agent_flags": "--disallowedTools WebSearch,WebFetch --permission-mode=bypassPermissions",
    }
