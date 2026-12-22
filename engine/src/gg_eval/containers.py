"""Runs container evals, where the agent works in a task's own container: Terminal-Bench 4.1's
CPU-only set through Harbor.

Harbor runs as a tool of its own at a fixed version, so that its many dependencies stay out of gg-eval's. Each run is a
Harbor job in the repository's .gg-eval/harbor folder, which `results` and `show` read back.
"""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from typing import Any, BinaryIO

import yaml

from gg_eval import claude_codex, store
from gg_eval.agent_steps import Steps
from gg_eval.agents import Agent, ClaudeCodeAgent, claude_config_files, redact
from gg_eval.catalog import Eval, load_catalog
from gg_eval.hide_key import hide_key
from gg_eval.run import NO_MESSAGE, Outcome, Result, RunError, TaskOutcome, as_type
from gg_eval.run_on import AgentOn, PaidBy, RunOn

LAUNCHER = Path(__file__).with_name("harbor_agent.py")
BESIDE_LAUNCHER = [Path(__file__).with_name(name) for name in ("hide_key.py", "stop_on_stdin.py")]
AGENT = "harbor_agent:ClaudeCodeWithRepoFiles"
ABOUT = "gg-eval.json"
"""What gg-eval writes of a run in its job folder."""
FILES = "GG_EVAL_CLAUDE_FILES"
# Each is looked for once, as a full path, which is then what every command uses. Tests replace them.
UV = ["uv"]
DOCKER = ["docker"]

CONCURRENT = 4
"""Tasks at once, or fewer, if Docker hasn't the memory that this many ask for."""
# Harbor gives each task's containers compose's 10 seconds to stop, after copying out what the task left. The desktop
# app waits for that and for what follows, removing what Harbor left: CONTAINER_GRACE_MS in app/src/main/engine.ts.
STOP_WAIT_S = 180
CHECK_TIMEOUT_S = 30

# Read from a job folder, which someone else could have written.
MOST_RESULT_BYTES = 5_000_000
MOST_TRIALS = 5_000
MOST_JOBS = 10_000
MOST_ERROR_CHARS = 300
MOST_NAME_CHARS = 200
MOST_STREAM_BYTES = 500_000_000
"""Of what Claude Code printed on one task, which can go on for hours."""
MOST_LINE_BYTES = 20_000_000
MOST_OUTPUT_BYTES = 200_000
"""Of the end of what a task's tests printed."""

NO_RESULT = "Harbor has no result for it."

# All that Harbor, and Docker Compose under it, is given of the user's environment. Other credentials, and settings
# that would send Claude Code to some other API or sign it in some other way, stay out.
PASSED = {
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "TZ",
    "LANG",
    "LANGUAGE",
    "TERM",
    "NO_COLOR",
    "COLUMNS",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_RUNTIME_DIR",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
    "DOCKER_DEFAULT_PLATFORM",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "all_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "UV_CACHE_DIR",
    "UV_PYTHON_INSTALL_DIR",
    "UV_PYTHON_CACHE_DIR",
    "UV_TOOL_DIR",
    "UV_NATIVE_TLS",
    # What a process needs to start on Windows.
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "USERNAME",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "COMMONPROGRAMFILES",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
}

ENGINES = (
    "Container evals need a Docker-compatible engine with a `docker` command, such as Docker Desktop, OrbStack, or"
    " the free and open-source Colima or Podman (with podman-docker)."
)
KEY_CAN_BE_SEEN = "Use a separate, low-limit API key: other users of this computer could see it."
# As an argument of `docker compose exec`.
WHY_IT_CAN = (
    "During a run, Harbor gives the key to Docker on the command line, which every user of a computer can list."
)


@dataclass(frozen=True)
class Needs:
    """A task, and what it asks Docker for, the most of its own container and its tests'."""

    id: str
    cpus: int
    memory_mb: int
    storage_mb: int
    download_mb: int
    """What its images come to as they are downloaded."""


@dataclass(frozen=True)
class Dataset:
    """An eval as it is published on Harbor's Hub, and the Harbor that runs it."""

    name: str
    version: str
    """What its publisher calls this version."""
    digest: str
    """The version's digest on the Hub, which is what gg-eval downloads. A tag can be moved."""
    tasks: tuple[Needs, ...]
    """The eval's tasks, in the order that a run takes them. What is downloaded can hold others too."""
    tasks_digest: str
    """The digest of the eval's tasks, which is worked out from the downloaded files before every run."""
    hours: int
    """How long the agent has for a task."""
    harbor: str
    """The version of Harbor that its publisher runs it with."""
    dependencies_from: str
    """Harbor's own dependencies are the newest from before this time, so that every run installs the same ones."""
    platform: str
    """What its images are made for."""

    @property
    def tool(self) -> list[str]:
        """uv's arguments to run something where its Harbor is installed."""
        pinned = ["--isolated", "--no-config", "--exclude-newer", self.dependencies_from]
        return ["tool", "run", *pinned, "--from", f"harbor=={self.harbor}"]


def _tasks(eval_id: str) -> tuple[Needs, ...]:
    listed = yaml.safe_load((files("gg_eval") / "container_tasks.yaml").read_text(encoding="utf-8"))
    return tuple(Needs(**task) for task in listed[eval_id])


EVALS = {
    "terminal_bench_4_1_cpu": Dataset(
        # All 66 tasks of 4.1. Its CPU-only set, terminal-bench/terminal-bench-cpu, isn't on the Hub, though the release
        # names it. The release has the list of its tasks, which are these with the same digests.
        name="terminal-bench/terminal-bench",
        version="4.1.0",
        digest="5881c1b1c74a96f07baef00a7c869e09802704bc0dc912c870e7acccc11440da",
        tasks=_tasks("terminal_bench_4_1_cpu"),
        # The digests in the release's own list, together.
        tasks_digest="71513d7c0e8dd3b3cc3023c50acc8eeaed1950e3969be0b5d03c979c2ea0ec58",
        hours=8,
        # .github/harbor-version in its repository at v4.1.0, which its own checks and release run on.
        harbor="0.23.1.dev202609170426",
        # When 4.1.0 was published.
        dependencies_from="2026-11-03T22:57:28Z",
        platform="linux/amd64",
    ),
}


@dataclass(frozen=True)
class Machine:
    platform: str
    """Where Docker runs its containers, such as linux/arm64."""
    free_bytes: int
    memory_bytes: int | None
    """What Docker has for its containers, as cpus is."""
    cpus: int | None
    uv: list[str]
    docker: list[str]
    path: str
    """The PATH that the commands gg-eval runs are given."""


def before_run(e: Eval) -> dict[str, str] | None:
    """What someone has to know before they start a run of the eval, and why, for the desktop app to say."""
    return {"what": KEY_CAN_BE_SEEN, "why": WHY_IT_CAN} if e.id in EVALS else None


def cant_run(agent: Agent) -> str | None:
    """Why an agent can't run container evals, or None if it can."""
    if isinstance(agent, ClaudeCodeAgent):
        return None
    return f"Only Claude Code agents can run container evals so far, and {agent.name} is a {agent.type} agent."


def run(
    e: Eval,
    agent: Agent,
    *,
    repo: Path,
    limit: int | None,
    run_on: RunOn | None = None,
    agent_on: AgentOn | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> Result:
    """`agent_on` is what run_on.check_choice() gave. Only the user's API key goes into a container, never what Claude
    Code is signed in with."""
    if problem := cant_run(agent):
        raise RunError(problem)
    assert isinstance(agent, ClaudeCodeAgent)
    if agent_on == "sign-in":
        raise RunError(f"{e.title} runs in containers, where Claude Code has no sign-in. Use --agent-on api-key.")
    # One of another provider's would have Harbor send the key there.
    claude_codex.check_model_name(agent.model)
    source = EVALS[e.id]
    machine = preflight(e, repo)
    count = e.tasks if limit is None else min(limit, e.tasks)
    # Before the tasks are downloaded.
    if problem := cant_run_here(e, count, machine):
        raise RunError(problem)
    tasks = dataset(e, machine)
    taken = source.tasks[:count]
    picked = [task.id for task in taken]
    at_once = _say_what_will_happen(e, agent, taken, machine)

    job = store.folder(repo, "harbor") / f"{datetime.now():%Y-%m-%d__%H-%M-%S}__{e.id}__{uuid.uuid4().hex[:6]}"
    job.mkdir()
    about = {
        "eval": e.id,
        "agent": agent.name,
        "agent_type": agent.type,
        "model": agent.model,
        "platform": machine.platform,
        "tasks": picked,
        "gg_eval": version("gg-eval"),
        "run_on": run_on,
        "agent_on": "api-key",
        "paid_by": PaidBy(agent="api_key"),
    }
    (job / ABOUT).write_text(json.dumps(about), encoding="utf-8")
    watch = _Watch(job, picked, progress) if progress else None
    if watch:
        watch.tell({"event": "start", "eval": e.id, "agent": agent.name, "tasks": len(picked)})
    with tempfile.TemporaryDirectory(prefix="gg-eval-harbor-") as temporary:
        # In a folder of their own, since Harbor's interpreter imports from the folder that the launcher is in.
        launcher = Path(temporary, "launcher", LAUNCHER.name)
        launcher.parent.mkdir()
        for file in (LAUNCHER, *BESIDE_LAUNCHER):
            shutil.copyfile(file, launcher.with_name(file.name))
        staged = Path(temporary, "claude")
        own = claude_config_files(repo)
        for path, data in own.items():
            (staged / path).parent.mkdir(parents=True, exist_ok=True)
            (staged / path).write_bytes(data)
        args = harbor_args(tasks, picked, f"anthropic/{agent.model}", agent.web, job, at_once)
        argv = [*machine.uv, *source.tool, "python", str(launcher), *args]
        try:
            env = harbor_environment(source, staged if own else None, machine.path)
            code = _run_harbor(argv, env, job, machine, watch)
        finally:
            _hide_key(job)
    if code != 0:
        raise RunError(
            f"Harbor stopped with exit code {code}. What it said is above, and its log is {job / 'job.log'}."
        )
    result = read_job(job, e)
    if result is None:
        raise RunError(f"Harbor finished without the job's result in {job}.")
    return result


def preflight(e: Eval, repo: Path) -> Machine:
    """What a run needs, checked before anything is downloaded. Raises with all that is missing."""
    problems, machine = look_at_machine(repo)
    if problem := claude_codex.agent_key_problem():
        problems.append(problem)
    if problems or machine is None:
        raise RunError(f"{e.title} can't run yet:\n" + "\n".join(f"- {problem}" for problem in problems))
    return machine


def look_at_machine(repo: Path) -> tuple[list[str], Machine | None]:
    """What is missing for a container eval, and what Docker has, or None where it can't be asked."""
    problems = []
    machine = None
    docker, uv = (find(command, repo) for command in (DOCKER, UV))
    path = safe_path(repo, [found[0] for found in (docker, uv) if found])
    if not docker:
        problems.append(f"No `docker` command found. {ENGINES}")
    elif (has := _quiet([*docker, "info", "--format", "{{.MemTotal}} {{.NCPU}}"], path)) is None:
        problems.append(
            "Docker isn't running, or gg-eval can't reach it. Start Docker Desktop, OrbStack, Colima or Podman, then"
            " try again."
        )
    elif _quiet([*docker, "compose", "version"], path) is None:
        problems.append("Harbor needs Docker Compose, as `docker compose`, and `docker compose version` failed.")
    else:
        platform = (_quiet([*docker, "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}"], path) or "").strip()
        memory, cpus = [int(said) if said.isdigit() else None for said in [*has.split(), "", ""][:2]]
        free = shutil.disk_usage(repo).free
        machine = Machine(platform or "unknown", free, memory, cpus, uv or [], docker, path)
    if not uv:
        problems.append("No `uv` command found. gg-eval runs Harbor with it: https://docs.astral.sh/uv/")
    return problems, machine


def check(e: Eval, repo: Path) -> dict[str, Any]:
    """Whether this computer can run a container eval, and what a run takes, as `check --json` prints it. It asks only
    Docker, and nothing is downloaded or billed."""
    source = EVALS[e.id]
    problems, machine = look_at_machine(repo)
    too_much = _too_much(source, machine) if machine else {}
    download, so_far = [], 0
    for task in source.tasks:
        so_far += task.download_mb
        download.append(round(so_far / 1000, 1))
    return {
        "eval": e.id,
        "problems": problems,
        # Apart, as `status` says it too.
        "key_problem": claude_codex.agent_key_problem(),
        "tasks": e.tasks,
        # A run of this many tasks, or fewer, has none that this computer can't run. Unknown until Docker can be asked.
        "fits": _fits(source, too_much) if machine else None,
        "cant_run": [
            {"task": task.id, "place": place, "why": too_much[task.id]}
            for place, task in enumerate(source.tasks, 1)
            if task.id in too_much
        ],
        # For a run of 1 task, of 2, and so on.
        "download_gb": download,
        "hours": source.hours,
        "emulated": _emulated(source, machine) if machine else None,
    }


def find(command: list[str], repo: Path) -> list[str] | None:
    """The command with its program as a full path, from the folders that safe_path keeps, or None if it isn't there.
    A command that names its program in full is kept as it is."""
    program = Path(command[0])
    if program.is_absolute():
        return command if program.is_file() else None
    if sys.platform == "win32":
        names = [f"{program}{ext}" for ext in (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if ext]
    else:
        names = [str(program)]
    for folder in _safe_folders(repo):
        for name in names:
            found = Path(folder, name)
            if found.is_file() and os.access(found, os.X_OK):
                return [str(found), *command[1:]]
    return None


def safe_path(repo: Path, programs: list[str]) -> str:
    """The PATH for what gg-eval runs, and what that runs in turn, such as Harbor's own `docker`: the folders of the
    programs gg-eval found first, then the user's own PATH, without the folders find leaves out."""
    first = [str(Path(program).parent) for program in programs if Path(program).is_absolute()]
    return os.pathsep.join(dict.fromkeys([*first, *_safe_folders(repo)]))


def _safe_folders(repo: Path) -> list[str]:
    """The full folders in PATH outside the repository and the current folder."""
    here, home = Path.cwd().resolve(), Path.home().resolve()
    repo = repo.resolve()
    kept = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry.strip('"'))
        if not entry.strip('"') or not folder.is_absolute():
            continue
        try:
            real = folder.resolve()
        except (OSError, RuntimeError):
            continue
        # Run from the home folder, the current folder holds where uv and others are installed.
        if real.is_relative_to(repo) or real == here or (real.is_relative_to(here) and not home.is_relative_to(here)):
            continue
        kept.append(str(folder))
    return kept


def _quiet(command: list[str], path: str) -> str | None:
    """A command's output, or None if it failed."""
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=CHECK_TIMEOUT_S,
            check=False,
            env=passed_environment(path),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def dataset_folder(e: Eval) -> Path:
    source = EVALS[e.id]
    # Harbor puts the tasks in a folder of the dataset's own name.
    return store.cache_folder("datasets") / f"{e.id}-{source.digest[:12]}" / source.name.rpartition("/")[2]


def dataset(e: Eval, machine: Machine) -> Path:
    """The folder of the eval's tasks, downloaded by Harbor into the user's cache on first use, and as published."""
    source = EVALS[e.id]
    tasks = dataset_folder(e)
    if not tasks.parent.exists():
        _download(e, source, tasks.parent, machine)
    if not tasks.is_dir() or tasks_digest(tasks, [task.id for task in source.tasks]) != source.tasks_digest:
        raise RunError(
            f"{tasks.parent} doesn't have {e.title} as it was published. Delete it, and gg-eval downloads it again."
        )
    return tasks


def _download(e: Eval, source: Dataset, folder: Path, machine: Machine) -> None:
    print(f"Downloading {e.title}'s tasks from Harbor's Hub...", file=sys.stderr, flush=True)
    folder.parent.mkdir(parents=True, exist_ok=True)
    partial = Path(tempfile.mkdtemp(prefix=f"{folder.name}-", dir=folder.parent))
    named = f"{source.name}@sha256:{source.digest}"
    command = [*machine.uv, *source.tool, "harbor", "download", named, "--output-dir", str(partial)]
    try:
        try:
            # What it says goes to standard error, as --json needs.
            env = _harbors_own(machine.path)
            done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=2, check=False, cwd=partial, env=env)
        except OSError as err:
            raise RunError(f"Harbor couldn't start: {err.strerror or err}") from None
        if done.returncode != 0:
            raise RunError(f"Harbor couldn't download {e.title}. What it said is above.")
        try:
            partial.rename(folder)
        except OSError:
            # Another run downloaded it at the same time.
            if not folder.is_dir():
                raise RunError(f"gg-eval can't write to {folder}.") from None
    finally:
        shutil.rmtree(partial, ignore_errors=True)


# What a task is made of, and what is left out of it, as harbor/publisher/packager.py has them.
TASK_FILES = ("task.toml", "instruction.md", "README.md")
TASK_FOLDERS = ("environment", "tests", "solution", "steps")
NOT_PUBLISHED = re.compile(r"(^|/)(__pycache__/.*|\.DS_Store|.*\.(pyc|swp|swo)|.*~)$")


def tasks_digest(tasks: Path, names: list[str]) -> str:
    """A digest of the named tasks' files, from their names and what is in them, made from each task's own as Harbor's
    Hub makes a dataset's."""
    digests = []
    for name in names:
        task = tasks / name
        found = [task / file for file in TASK_FILES]
        found += [path for folder in TASK_FOLDERS for path in (task / folder).rglob("*")]
        files = {path.relative_to(task).as_posix(): path for path in found if path.is_file()}
        digest = hashlib.sha256()
        for file in sorted(files):
            if NOT_PUBLISHED.search(file):
                continue
            with files[file].open("rb") as f:
                digest.update(f"{file}\0{hashlib.file_digest(f, 'sha256').hexdigest()}\n".encode())
        digests.append(digest.hexdigest())
    return hashlib.sha256(",".join(sorted(digests)).encode()).hexdigest()


def cant_run_here(e: Eval, count: int, machine: Machine) -> str | None:
    """Why this computer can't run the first `count` tasks, or None if it can. The run then doesn't start: a task is
    never left out to make the rest fit."""
    source = EVALS[e.id]
    too_much = _too_much(source, machine)
    here = [task.id for task in source.tasks[:count] if task.id in too_much]
    if not here:
        return None
    if count == e.tasks:
        said = [f"{e.title} can't run in full on this computer, and gg-eval doesn't leave tasks out of an eval."]
    else:
        said = [f"{e.title} can't run {count} task{'s' * (count != 1)} on this computer."]
    said += ["These can't run here:", *(f"- {name} {too_much[name]}." for name in here)]
    if fits := _fits(source, too_much):
        said.append(f"A run of {fits} task{'s' * (fits != 1)} or fewer has none of them (--limit {fits}).")
    said.append("Your Docker engine's settings may let you give it more.")
    return "\n".join(said)


# Docker says it has a little less memory than it was given, as its own system keeps some of it.
KEPT_BACK = 1.1


def _too_much(source: Dataset, machine: Machine) -> dict[str, str]:
    """The tasks that ask for more than Docker here has, each with what that is."""
    found = {}
    for task in source.tasks:
        asks = []
        # Docker turns down a container that is allowed more CPUs than it has.
        if machine.cpus and task.cpus > machine.cpus:
            asks.append(f"{task.cpus} CPUs, and Docker has {machine.cpus}")
        if machine.memory_bytes and task.memory_mb * 2**20 > machine.memory_bytes * KEPT_BACK:
            has = machine.memory_bytes / 2**30
            asks.append(f"{task.memory_mb / 1024:.0f} GB of memory, and Docker has {has:.0f} GB")
        if asks:
            found[task.id] = "needs " + ", and ".join(asks)
    return found


def _fits(source: Dataset, too_much: dict[str, str]) -> int:
    """The most tasks that a run can take before the first that can't run here."""
    return next((n for n, task in enumerate(source.tasks) if task.id in too_much), len(source.tasks))


def _emulated(source: Dataset, machine: Machine) -> dict[str, str] | None:
    """That the tasks run slower here, and why."""
    if machine.platform in (source.platform, "unknown"):
        return None
    where = "On Apple silicon" if machine.platform == "linux/arm64" and sys.platform == "darwin" else "On this computer"
    return {
        "what": f"{where} the tasks' images are emulated, so they run slower.",
        "why": f"The images are made for {source.platform} only. The tasks' time limits stay the same.",
    }


def _say_what_will_happen(e: Eval, agent: ClaudeCodeAgent, taken: tuple[Needs, ...], machine: Machine) -> int:
    """Says what is about to happen, and returns how many tasks run at once."""

    def say(line: str = "") -> None:
        print(line, file=sys.stderr, flush=True)

    source = EVALS[e.id]
    say(f"{e.title}: {len(taken)} of {e.tasks} tasks, on {agent.name} ({agent.model}).")
    download = sum(task.download_mb for task in taken) / 1000
    say(f"Up to about {download:.1f} GB of images to download the first time.")
    say(f"A task can take up to {source.hours} hours.")
    memory = sorted((task.memory_mb for task in taken), reverse=True)
    at_once = at_once_in(memory, machine.memory_bytes)
    if at_once == CONCURRENT or not machine.memory_bytes:
        say(f"Up to {at_once} tasks run at once.")
    else:
        say(
            f"{at_once} task{'s run' if at_once != 1 else ' runs'} at once, not {CONCURRENT}, since Docker has"
            f" {machine.memory_bytes / 2**30:.0f} GB of memory and the tasks ask for up to"
            f" {memory[0] / 1024:.0f} GB each."
        )
    if emulated := _emulated(source, machine):
        say(f"{emulated['what']} {emulated['why']}")
    disk = sum(sorted((task.storage_mb for task in taken), reverse=True)[:at_once])
    if machine.free_bytes < disk * 1_000_000:
        say(
            f"This disk has {machine.free_bytes / 1e9:.0f} GB free, and the tasks running at once ask for"
            f" {disk / 1000:.0f} GB."
        )
    say("What Claude Code uses is billed to your ANTHROPIC_API_KEY.")
    say(f"{KEY_CAN_BE_SEEN} {WHY_IT_CAN}")
    say()
    return at_once


def at_once_in(memory_mb: list[int], memory_bytes: int | None) -> int:
    """How many tasks run at once: CONCURRENT, or fewer, so that the ones that ask for the most fit in Docker's memory
    together. memory_mb is what each task asks for, the most first."""
    at_once = CONCURRENT
    if memory_bytes:
        while at_once > 1 and sum(memory_mb[:at_once]) * 2**20 > memory_bytes:
            at_once -= 1
    return at_once


def harbor_args(
    tasks: Path, names: list[str], model: str, web: bool, job: Path, at_once: int = CONCURRENT
) -> list[str]:
    """`harbor run`'s arguments."""
    args = ["run", "--path", str(tasks), "--agent", AGENT, "--model", model, "--env", "docker", "--delete"]
    # One attempt at each task, and none again after an error, as for every eval gg-eval runs.
    args += ["--n-attempts", "1", "--max-retries", "0", "--n-concurrent", str(at_once)]
    args += ["--jobs-dir", str(job.parent), "--job-name", job.name]
    if not web:
        args += ["--agent-kwarg", "disallowed_tools=WebSearch,WebFetch"]
    for name in names:
        args += ["--include-task-name", name]
    return args


def passed_environment(path: str) -> dict[str, str]:
    """What of the user's environment the commands that gg-eval runs here are given, with safe_path's PATH."""
    windows = sys.platform == "win32"
    env = {
        name: value
        for name, value in os.environ.items()
        if (name.upper() if windows else name) in PASSED - {"PATH"} or name.startswith("LC_")
    }
    env["PATH"] = path
    if windows:
        # A command is looked for in PATH alone, and not first in the folder it runs in.
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
    return env


def _harbors_own(path: str) -> dict[str, str]:
    # Harbor reads the tasks' files in the system's encoding, which on Windows isn't the UTF-8 they are in.
    # Harbor and its packages look for a .env from uv's cache upward, which gets to the user's home folder. One there
    # could have Claude Code run on a subscription, or ask another address than Anthropic's.
    return passed_environment(path) | {"HARBOR_TELEMETRY": "off", "PYTHONUTF8": "1", "PYTHON_DOTENV_DISABLED": "1"}


def harbor_environment(source: Dataset, staged: Path | None, path: str) -> dict[str, str]:
    env = _harbors_own(path)
    env["ANTHROPIC_API_KEY"] = os.environ.get("ANTHROPIC_API_KEY", "")
    # Docker elsewhere, as on Apple Silicon, otherwise looks for images of its own kind, which there are none of.
    env["DOCKER_DEFAULT_PLATFORM"] = source.platform
    if staged:
        env[FILES] = str(staged)
    return env


def _run_harbor(argv: list[str], env: dict[str, str], job: Path, machine: Machine, watch: "_Watch | None") -> int:
    # In a process group of its own, so that a Ctrl-C, or the desktop app stopping gg-eval's group, reaches gg-eval
    # alone, which then asks Harbor to stop once. Harbor's own output goes to standard error, as --json needs.
    try:
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP
            process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=2, cwd=job, env=env, creationflags=flags)
        else:
            process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=2, cwd=job, env=env, start_new_session=True)
    except OSError as err:
        raise RunError(f"Harbor couldn't start: {err.strerror or err}") from None
    try:
        with _stop_signals_as_interrupts():
            return _wait(process, None, watch)
    except KeyboardInterrupt:
        pass
    print(
        "\nStopping. Harbor is ending its tasks and removing their containers, which can take a few minutes.",
        file=sys.stderr,
        flush=True,
    )
    with suppress(OSError):
        assert process.stdin is not None
        process.stdin.write(b"stop\n")
        process.stdin.close()
    try:
        with _stop_signals_as_interrupts():
            _wait(process, STOP_WAIT_S)
    except (KeyboardInterrupt, subprocess.TimeoutExpired):
        _kill(process)
        if left := remove_leftovers(job, machine.docker, machine.path):
            raise RunError(f"Stopped, but these containers may still be there: {', '.join(left)}.") from None
    raise RunError(f"Stopped before the end. What finished is in {job}.")


def _wait(process: subprocess.Popen, most_s: float | None, watch: "_Watch | None" = None) -> int:
    """Waits a second at a time, since on Windows a Ctrl-C only gets through between waits."""
    waited = 0.0
    while True:
        try:
            code = process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            waited += 1
            if most_s is not None and waited >= most_s:
                raise
            code = None
        if watch:
            # The job's folder may be gone, which mustn't leave Harbor running either.
            with suppress(OSError):
                watch.look()
        if code is not None:
            return code


class _Watch:
    """A run whose caller is told as each of its tasks ends, which Harbor says only by writing the task's result."""

    def __init__(self, job: Path, picked: list[str], tell: Callable[[dict[str, Any]], None]) -> None:
        self.job, self.picked, self._tell = job, picked, tell
        self.ended: dict[str, Trial] = {}

    def look(self) -> None:
        for folder in _folders(self.job):
            if folder.name in self.ended:
                continue
            trial = read_trial(folder, self.picked)
            # One that can't be read may still be being written.
            if trial is None or trial.result is None or not trial.result.get("finished_at"):
                continue
            self.ended[folder.name] = trial
            outcomes = [ended.outcome for ended in self.ended.values()]
            self.tell(
                {
                    "event": "task",
                    "done": len(outcomes),
                    "tasks": len(self.picked),
                    "correct": outcomes.count("correct"),
                    "incorrect": outcomes.count("incorrect"),
                    "errors": outcomes.count("error"),
                }
            )

    def tell(self, event: dict[str, Any]) -> None:
        # Whoever was reading may have gone, which mustn't leave Harbor running with nobody waiting for it.
        with suppress(OSError, ValueError):
            self._tell(event)


@contextmanager
def _stop_signals_as_interrupts() -> Generator[None]:
    """Takes SIGTERM, as `kill` sends, for a Ctrl-C."""

    def interrupt(_signum, _frame) -> None:
        raise KeyboardInterrupt

    try:
        before = signal.signal(signal.SIGTERM, interrupt)
    except ValueError:
        # Not in the main thread, where only Ctrl-C can reach.
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


def _kill(process: subprocess.Popen) -> None:
    if sys.platform != "win32":
        with suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    else:
        # uv's child, Harbor, goes with it only when the whole tree is stopped.
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        command = [str(taskkill), "/pid", str(process.pid), "/T", "/F"]
        subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=False)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=10)


def remove_leftovers(job: Path, docker: list[str], path: str) -> list[str]:
    """Removes what Harbor started for a job's tasks and left behind, and returns the containers it couldn't remove.

    Harbor names each task's Compose project after its trial's folder.
    """
    prefixes = tuple(_project(f"{trial.name}__") for trial in _folders(job))
    left = []
    for listing, name in ((["container", "ls", "--all"], "ID"), (["network", "ls"], "ID"), (["volume", "ls"], "Name")):
        listed = _quiet(
            [*docker, *listing, "--format", f'{{{{.Label "com.docker.compose.project"}}}} {{{{.{name}}}}}'], path
        )
        lines = (line.partition(" ") for line in (listed or "").splitlines())
        ids = [found for project, _, found in lines if prefixes and project.startswith(prefixes) and _is_name(found)]
        if ids and _quiet([*docker, listing[0], "rm", "--force", *ids], path) is None and listing[0] == "container":
            left += ids
    return left


def _hide_key(job: Path) -> None:
    """Takes the key out of the job's files, as Harbor's own clean-up doesn't for all of them, or at all when it is
    stopped before the end."""
    left = hide_key(job, os.environ.get("ANTHROPIC_API_KEY", ""))
    if left:
        shown = ", ".join(_visible(path) for path in left[:5]) + (f" and {len(left) - 5} more" if len(left) > 5 else "")
        print(
            "Your API key may be in these files, which gg-eval didn't change, as they aren't text or are too big:"
            f" {shown}",
            file=sys.stderr,
            flush=True,
        )


def _visible(path: Path) -> str:
    """A path from a job folder, whole, with what a terminal would act on or can't show written as its code: a task's
    container can name its files anything."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in _without_key(str(path)))


def _project(name: str) -> str:
    """Harbor's Compose project name for a session, as harbor/environments/docker/docker.py makes it."""
    name = name.lower()
    if not re.match(r"^[a-z0-9]", name):
        name = "0" + name
    return re.sub(r"[^a-z0-9_-]", "-", name)


def _folders(job: Path) -> list[Path]:
    found = []
    for path in job.iterdir():
        if len(found) >= MOST_TRIALS:
            break
        if path.is_dir() and not path.is_symlink():
            found.append(path)
    return sorted(found)


def jobs(repo: Path) -> list[Path]:
    """The job folders in the repository, which may not all be finished, or from gg-eval."""
    folder = repo / store.FOLDER / "harbor"
    if (repo / store.FOLDER).is_symlink() or folder.is_symlink() or not folder.is_dir():
        return []
    found = []
    for path in folder.iterdir():
        if len(found) >= MOST_JOBS:
            break
        if path.is_dir() and not path.is_symlink():
            found.append(path)
    return found


@dataclass(frozen=True)
class Trial:
    """One task of a job, as Harbor's folder for it has it."""

    folder: Path
    task: str
    result: dict[str, Any] | None
    """Harbor's result.json, or None if it can't be read."""

    @cached_property
    def reward(self) -> float | None:
        """What the task's tests gave, or None where the agent didn't get its try at the task."""
        result = self.result or {}
        rewards = _dict(_dict(result.get("verifier_result")).get("rewards"))
        reward = rewards.get("reward")
        ended = _dict(result.get("exception_info")).get("exception_type")
        if isinstance(reward, bool) or not isinstance(reward, int | float) or ended not in (None, *GRADED):
            return None
        return reward

    @property
    def outcome(self) -> Outcome:
        if self.reward is None:
            return "error"
        # As the leaderboard counts them.
        return "correct" if self.reward > 0 else "incorrect"

    @property
    def error(self) -> str | None:
        """Why there is no grade."""
        return (self.ended or "No reward from the task's tests.") if self.reward is None else None

    @property
    def ended(self) -> str | None:
        """What went wrong, which a task that was graded can have too, such as its time running out."""
        if self.result is None:
            return "Harbor's result.json can't be read."
        info = self.result.get("exception_info")
        return _failure(info) if isinstance(info, dict) else None

    @property
    def tokens(self) -> int | None:
        return _tokens((self.result or {}).get("agent_result"))


@dataclass(frozen=True)
class Job:
    """A finished run of gg-eval's."""

    eval: Eval
    about: dict[str, Any]
    when: str
    picked: list[str]
    trials: dict[str, Trial]
    """By task. One that Harbor has no result for isn't there."""


def read_trial(folder: Path, picked: list[str]) -> Trial | None:
    """The trial in a job's folder, or None for a folder that has no result of a task that was picked."""
    if not os.path.lexists(folder / "result.json"):
        return None
    result = _json(folder / "result.json")
    result = result if isinstance(result, dict) else None
    said = result.get("task_name") if result else None
    if isinstance(said, str):
        task = said.rpartition("/")[2]
    else:
        # Harbor names the folder after the start of the task's name.
        start = folder.name.rpartition("__")[0]
        task = next((name for name in picked if name[:32].rstrip("_-") == start), "")
    return Trial(folder, task, result) if task in picked else None


def open_job(job: Path, e: Eval | None = None) -> Job | None:
    """A finished job, or None for a folder that isn't one of gg-eval's."""
    about, finished = _json(job / ABOUT), _json(job / "result.json")
    if not isinstance(about, dict) or not isinstance(finished, dict) or not finished.get("finished_at"):
        return None
    if e is None:
        e = next((x for x in load_catalog() if x.id == about.get("eval")), None)
    picked, when = about.get("tasks"), _when(finished.get("started_at"))
    if e is None or e.id not in EVALS or not isinstance(about.get("agent"), str) or when is None:
        return None
    if not isinstance(picked, list) or not all(isinstance(name, str) and _is_name(name) for name in picked):
        return None
    if len(set(picked)) != len(picked) or len(picked) > e.tasks:
        return None
    trials: dict[str, Trial] = {}
    for folder in _folders(job):
        if trial := read_trial(folder, picked):
            trials.setdefault(trial.task, trial)
    return Job(e, about, when, picked, trials)


def _is_name(name: str) -> bool:
    """Whether it could be a task's, which is the name of its folder too."""
    return len(name) <= MOST_NAME_CHARS and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) is not None


def read_job(job: Path, e: Eval | None = None) -> Result | None:
    """A finished job's result, or None for a folder that isn't a finished gg-eval job."""
    opened = open_job(job, e)
    if opened is None:
        return None
    e, about, trials = opened.eval, opened.about, opened.trials
    tasks = [
        TaskOutcome(id=name, outcome=trials[name].outcome if name in trials else "error") for name in opened.picked
    ]
    errors = [
        f"{name}: {trials[name].error if name in trials else NO_RESULT}"
        for name, task in zip(opened.picked, tasks, strict=True)
        if task["outcome"] == "error"
    ]
    used = [trial.tokens for trial in trials.values()]
    # None once any trial's are unknown, since a part would look like the whole.
    tokens = sum(n for n in used if n is not None) if used and None not in used else None
    versions = {
        _shown(said)
        for trial in trials.values()
        if isinstance(said := _dict((trial.result or {}).get("agent_info")).get("version"), str)
    }
    note = e.note or ""
    if isinstance(platform := about.get("platform"), str):
        note += f" This run's Docker engine was {_shown(platform)}."
    if versions:
        note += f" Claude Code {', '.join(sorted(versions))}."
    outcomes = [task["outcome"] for task in tasks]
    return Result(
        eval=e.id,
        agent=_shown(about["agent"]),
        when=opened.when,
        correct=outcomes.count("correct"),
        incorrect=outcomes.count("incorrect"),
        not_attempted=None,
        errors=errors,
        log=str(job),
        grader=None,
        grader_tokens=None,
        agent_tokens=tokens,
        eval_tasks=e.tasks,
        published_grader=None,
        note=note.strip() or None,
        tasks=tasks,
        agent_type=_said(about.get("agent_type")),
        agent_model=_said(about.get("model")),
        eval_version=EVALS[e.id].version,
        gg_eval_version=_said(about.get("gg_eval")),
        run_on=as_type(RunOn, about.get("run_on")),
        agent_on=as_type(AgentOn, about.get("agent_on")),
        paid_by=as_type(PaidBy, about.get("paid_by")) or PaidBy(),
    )


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _said(value: Any) -> str | None:
    return _shown(value)[:MOST_NAME_CHARS] or None if isinstance(value, str) else None


def job_folder(repo: Path, log: str) -> Path | None:
    """The job that `log` names, as `results` gives it or by its folder's name, or None if it isn't one of the
    repository's."""
    folder = repo / store.FOLDER / "harbor"
    job = Path(log) if Path(log).is_absolute() else folder / log
    if (repo / store.FOLDER).is_symlink() or folder.is_symlink() or not folder.is_dir() or ".." in job.parts:
        return None
    try:
        inside = job.parent.resolve() == folder.resolve()
    except (OSError, RuntimeError):
        return None
    return job if inside and not job.is_symlink() and job.is_dir() else None


def agent_record(trial: Trial) -> dict[str, Any] | None:
    """What Claude Code did on a task, as gg-eval keeps it for other evals, read from what it printed."""
    record: list[dict[str, Any]] = []
    steps = Steps(lambda kept: record.append(kept) if not record else None)
    try:
        with _opened(trial, "agent", "claude-code.txt") as f:
            read = 0
            while read < MOST_STREAM_BYTES and (line := f.readline(MOST_LINE_BYTES)):
                read += len(line)
                with suppress(ValueError, RecursionError):
                    if isinstance(said := json.loads(line), dict):
                        steps.add(said)
    except OSError:
        return None
    return json.loads(_without_key(json.dumps(record[0]))) if record else None


def tests_output(trial: Trial) -> str | None:
    """The end of what the task's tests printed."""
    try:
        with _opened(trial, "verifier", "test-stdout.txt") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - MOST_OUTPUT_BYTES))
            return _without_key(f.read(MOST_OUTPUT_BYTES).decode("utf-8", errors="replace")).strip() or None
    except OSError:
        return None


def instruction(e: Eval, task: str) -> str | None:
    """What a task asked, from the tasks that were downloaded to run it, which may be gone since."""
    try:
        with store.open_file(dataset_folder(e) / task / "instruction.md") as f:
            return f.read(MOST_OUTPUT_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None


def _opened(trial: Trial, folder: str, name: str) -> BinaryIO:
    """A file of a trial's, which a task's container could have written. Raises OSError for one behind a link."""
    if (trial.folder / folder).is_symlink():
        raise OSError(f"{folder} is a link.")
    return store.open_file(trial.folder / folder / name)


def _without_key(text: str) -> str:
    """Without the API key, which is taken out of a job's files, but not if that is cut short."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    return text.replace(key, "[ANTHROPIC_API_KEY]") if key else text


def _json(file: Path) -> Any:
    """A file's JSON, or None for one that isn't a plain file of JSON of a size that Harbor would write."""
    try:
        if file.is_symlink() or not file.is_file():
            return None
        with file.open("rb") as f:
            data = f.read(MOST_RESULT_BYTES + 1)
        return None if len(data) > MOST_RESULT_BYTES else json.loads(data)
    except (OSError, ValueError, RecursionError):
        return None


def _when(value: Any) -> str | None:
    # Harbor writes the time on the machine's own clock, without saying which zone that is.
    try:
        return datetime.fromisoformat(value).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _tokens(context: Any) -> int | None:
    if not isinstance(context, dict):
        return None
    # Harbor's input count already includes the cached tokens.
    counts = [context.get("n_input_tokens"), context.get("n_output_tokens")]
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in counts):
        return None
    return sum(counts)


# How a try ends that is graded all the same: by the agent's own doing. Any other way, such as an API that was down, the
# tests ran on what an agent that didn't get its try left.
GRADED = (
    "AgentTimeoutError",
    "NonZeroAgentExitCodeError",
    "ContextWindowExceededError",
    "OutputTokenExceededError",
    "AgentSafetyRefusalError",
)

# Harbor's message for these starts with the command that failed, which says less than this.
SAID = {
    "AgentAuthenticationError": "Claude Code couldn't sign in with the API key.",
    "ApiUsageLimitError": "The API key's usage limit or credit ran out.",
    "ApiRateLimitError": "The API's rate limit was reached.",
    "ApiOverloadedError": "The API was overloaded.",
    "ModelNotFoundError": "The API doesn't have the agent's model.",
}


def _failure(info: dict[str, Any]) -> str:
    kind = _shown(str(info.get("exception_type") or "Error"))
    if kind in SAID:
        return f"{kind}: {SAID[kind]}"
    message = str(info.get("exception_message") or "").strip()
    line = (message.splitlines() or [""])[0]
    return f"{kind}: {_shown(line) if line else NO_MESSAGE}"


def _shown(text: str) -> str:
    """Text from a job folder as one plain line, without the API key or other secrets if they are somehow in it."""
    text = redact(_without_key(text))
    text = re.sub(r"\[/?[a-z ]+\]", "", text)
    line = re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in text)).strip()
    return line if len(line) <= MOST_ERROR_CHARS else line[: MOST_ERROR_CHARS - 1].rstrip() + "…"
