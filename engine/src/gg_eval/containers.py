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
import time
import tomllib
import uuid
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from typing import Any, BinaryIO

import psutil
import yaml

from gg_eval import claude_codex, own_keys, store
from gg_eval.agent_steps import Steps
from gg_eval.agents import Agent, ClaudeCodeAgent, claude_config_files, redact
from gg_eval.catalog import Eval, load_catalog
from gg_eval.hide_key import hide_key
from gg_eval.run import NO_MESSAGE, Outcome, Result, RunError, Stopped, TaskOutcome, as_type
from gg_eval.run_on import AgentOn, PaidBy, RunOn

LAUNCHER = Path(__file__).with_name("harbor_agent.py")
BESIDE_LAUNCHER = [Path(__file__).with_name(name) for name in ("hide_key.py", "no_links.py", "stop_on_stdin.py")]
NO_NETWORK = Path(__file__).with_name("harbor_no_network.py")
AGENT = "harbor_agent:ClaudeCodeWithRepoFiles"
ENVIRONMENT = "harbor_agent:DockerWithPrivateGrading"
CLAUDE_SETTINGS = {"disableAllHooks": True}
ABOUT = "gg-eval.json"
"""What gg-eval writes of a run in its job folder."""
FILES = "GG_EVAL_CLAUDE_FILES"
# Each is looked for once, as a full path, which is then what every command uses. Tests replace them.
UV = ["uv"]
DOCKER = ["docker"]

CONCURRENT = 4
"""Tasks at once, or fewer, if Docker hasn't the memory or the CPUs that this many ask for."""
# Harbor gives each task's containers compose's 10 seconds to stop, after copying out what the task left. The desktop
# app waits for that and for what follows, removing what Harbor left: CONTAINER_GRACE_MS in app/src/main/engine.ts.
STOP_WAIT_S = 180
CLEAN_UP_S = 120
CHECK_TIMEOUT_S = 30
SECOND_LOOK_S = 5
"""How long Docker has to finish what it was asked for by a program that has been ended since."""

# Read from a job folder, which someone else could have written.
MOST_RESULT_BYTES = 5_000_000
MOST_TRIALS = 5_000
MOST_JOBS = 10_000
MOST_ERROR_CHARS = 300
MOST_NAME_CHARS = 200
MOST_STREAM_BYTES = 500_000_000
"""Of what Claude Code printed on one task, which can go on for hours."""
MOST_LINE_BYTES = 20_000_000
MOST_END_BYTES = 1_000_000
"""Of the start and the end of the same, to tell how it ended."""
MOST_OUTPUT_BYTES = 200_000
"""Of the end of what a task's tests printed."""
MOST_WARNINGS = 20
MOST_WARNING_CHARS = 5_000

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
    " the free and open-source Colima."
)
# See supports_compose_wait in harbor/environments/docker/runtime.py, which is on for whatever `docker` is.
NOT_PODMAN = (
    "`docker` here is Podman, on which Harbor waits forever for a task's containers to be ready. Use Docker Desktop,"
    " OrbStack or Colima."
)
KEY_CAN_BE_SEEN = "Use a separate, low-limit API key: the agent and others on this computer can read it."
# As a variable in the container, and as an argument of `docker compose exec`.
WHY_IT_CAN = (
    "Harbor gives the key to each task's container, where the agent's commands can read it, and does so on Docker's"
    " command line, which every user of this computer can list."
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
    taken = source.tasks[:count]
    picked = [task.id for task in taken]
    tell = _teller(progress)
    try:
        with _stop_signals_as_interrupts():
            tasks = dataset(e, machine)
            _check_grading(tasks, picked)
            at_once = _say_what_will_happen(e, agent, taken, machine)
            pull_images(images(tasks, picked), source, machine, tell)
            if kept_off := without_network(tasks, picked):
                _prepare_no_network(kept_off, source, machine)
    except KeyboardInterrupt:
        raise Stopped("Stopped before any task started.") from None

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
    watch = _Watch(job, picked, tell) if progress else None
    tell({"event": "start", "eval": e.id, "agent": agent.name, "tasks": len(picked)})
    warnings: list[str] = []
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
            code = _run_harbor(argv, env, job, machine, watch, warnings)
        finally:
            # What has finished is paid for, so a Ctrl-C from here on doesn't lose it.
            with _stop_signals_held():
                warnings += _hide_key(job)
    if code is None:
        raise Stopped("\n".join([f"Stopped before the end. What finished is in {job}.", *warnings]), str(job))
    if code != 0:
        said = f"Harbor stopped with exit code {code}. What it said is above, and its log is {job / 'job.log'}."
        raise RunError("\n".join([said, *warnings]))
    if warnings:
        (job / ABOUT).write_text(json.dumps(about | {"warnings": warnings}), encoding="utf-8")
    result = read_job(job, e)
    if result is None:
        raise RunError("\n".join([f"Harbor finished without the job's result in {job}.", *warnings]))
    return result


def _teller(progress: Callable[[dict[str, Any]], None] | None) -> Callable[[dict[str, Any]], None]:
    def tell(event: dict[str, Any]) -> None:
        # Whoever was reading may have gone, which mustn't leave Harbor running with nobody waiting for it.
        with suppress(OSError, ValueError):
            if progress:
                progress(event)

    return tell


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
    docker, uv = (find(command) for command in (DOCKER, UV))
    path = safe_path([found[0] for found in (docker, uv) if found])
    if not docker:
        problems.append(f"No `docker` command found. {ENGINES}")
    elif _is_podman(docker, path):
        problems.append(NOT_PODMAN)
    elif (has := _quiet([*docker, "info", "--format", "{{.MemTotal}} {{.NCPU}}"], path)) is None:
        problems.append(
            "Docker isn't running, or gg-eval can't reach it. Start Docker Desktop, OrbStack or Colima, then try again."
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


def _is_podman(docker: list[str], path: str) -> bool:
    """Whether `docker` is Podman's own command by that name, or Docker's with Podman as its engine."""
    engine = [*docker, "version", "--format", "{{range .Server.Components}}{{.Name}} {{end}}"]
    return any("podman" in (_quiet(asked, path) or "").lower() for asked in ([*docker, "--version"], engine))


def check(e: Eval, repo: Path) -> dict[str, Any]:
    """Whether this computer can run a container eval, and what a run takes, as `check --json` prints it. It asks only
    Docker, and nothing is downloaded or billed."""
    source = EVALS[e.id]
    problems, machine = look_at_machine(repo)
    too_much = _too_much(source, machine) if machine else {}
    download, disk, so_far = [], [], 0
    for n, task in enumerate(source.tasks, 1):
        so_far += task.download_mb
        download.append(round(so_far / 1000, 1))
        disk.append(round(_disk_mb(source.tasks[:n], machine) / 1000, 1))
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
        # The same, with what the tasks that run at once write.
        "disk_gb": disk,
        # And how many of its tasks run at once.
        "at_once": [how_many_at_once(source.tasks[:n], machine)[0] for n in range(1, len(source.tasks) + 1)],
        "free_gb": round(shutil.disk_usage(repo).free / 1e9, 1),
        "hours": source.hours,
        "emulated": _emulated(source, machine) if machine else None,
    }


def find(command: list[str]) -> list[str] | None:
    """The command with its program as a full path, or None if the user has none: see claude_codex.find_program. A
    command that names its program in full is kept as it is."""
    if Path(command[0]).is_absolute():
        return command if Path(command[0]).is_file() else None
    found = claude_codex.find_program(command[0])
    return [found, *command[1:]] if found else None


def safe_path(programs: list[str]) -> str:
    """The PATH for what gg-eval runs, and what that runs in turn, such as Harbor's own `docker`: the folders of the
    programs gg-eval found first, then the ones it looks in."""
    first = [str(Path(program).parent) for program in programs if Path(program).is_absolute()]
    return os.pathsep.join(dict.fromkeys([*first, *claude_codex.program_folders()]))


def _quiet(command: list[str], path: str, timeout: float = CHECK_TIMEOUT_S) -> str | None:
    """A command's output, or None if it failed."""
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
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


def images(tasks: Path, names: list[str]) -> dict[str, str]:
    """Every image that the named tasks and their tests run, just as the tasks name it, each with the first task that
    does."""
    found: dict[str, str] = {}
    for name in names:
        asked = tomllib.loads((tasks / name / "task.toml").read_text(encoding="utf-8"))
        tests = _dict(_dict(asked.get("verifier")).get("environment"))
        named = [_dict(asked.get("environment")).get("docker_image"), tests.get("docker_image")]
        # The other services that some tasks run beside their own container.
        compose = tasks / name / "environment" / "docker-compose.yaml"
        if compose.is_file():
            services = _dict(_dict(yaml.safe_load(compose.read_text(encoding="utf-8"))).get("services"))
            named += [_dict(service).get("image") for service in services.values()]
        for image in named:
            if isinstance(image, str):
                found.setdefault(image, name)
    return found


def pull_images(
    wanted: dict[str, str], source: Dataset, machine: Machine, tell: Callable[[dict[str, Any]], None]
) -> None:
    """Downloads the images that aren't here yet, before any model is called.

    Harbor would do it while it starts a task, where a slow download runs into the task's time to start, and for a
    task's tests only once the agent is done.
    """
    for n, (image, task) in enumerate(wanted.items(), 1):
        tell({"event": "images", "done": n - 1, "images": len(wanted)})
        platform = _quiet(
            [*machine.docker, "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image], machine.path
        )
        # Docker Hub counts every pull against a limit, even of an image that is here.
        if platform and platform.strip() == source.platform:
            continue
        print(f"Downloading image {n} of {len(wanted)}, for {task}...", file=sys.stderr, flush=True)
        problem = _pull(image, source, machine)
        if problem is not None:
            lines = [
                f"Docker couldn't download an image that {task} needs, so no task was started and nothing was billed.",
                f"{image}: {problem}",
                "The images that were downloaded are kept, and the next run goes on from there.",
            ]
            if re.search("toomanyrequests|rate limit", problem, re.IGNORECASE):
                lines.append("Docker Hub allows more downloads after `docker login`, or again in a few hours.")
            raise RunError("\n".join(lines))
    if wanted:
        tell({"event": "images", "done": len(wanted), "images": len(wanted)})


def _check_grading(tasks: Path, names: list[str]) -> None:
    """Fails for a task whose tests would run in the agent's own container, where the agent could write its grade."""
    for name in names:
        tests = _dict(tomllib.loads((tasks / name / "task.toml").read_text(encoding="utf-8")).get("verifier"))
        # As harbor/models/task/verifier_mode.py has it.
        if tests.get("environment_mode", "separate" if "environment" in tests else "shared") != "separate":
            raise RunError(f"{name} is graded in the agent's own container, which gg-eval doesn't run.")


def without_network(tasks: Path, names: list[str]) -> list[str]:
    """The named tasks that Harbor has to keep off the internet, or their tests."""
    found = []
    for name in names:
        asked = tomllib.loads((tasks / name / "task.toml").read_text(encoding="utf-8"))
        tests = _dict(asked.get("verifier"))
        parts = [asked.get("environment"), asked.get("agent"), tests, tests.get("environment")]
        for part in map(_dict, parts):
            if part.get("allow_internet") is False or part.get("network_mode", "public") != "public":
                found.append(name)
                break
    return found


def _prepare_no_network(names: list[str], source: Dataset, machine: Machine) -> None:
    """Has Harbor make what it needs for these tasks, and check that Docker can do it, before any model is called."""
    print("Preparing to keep tests that ask for it off the internet...", file=sys.stderr, flush=True)
    # Not from the folder that the script is in, whose other files Harbor could import in the place of its own.
    argv = [*machine.uv, *source.tool, "python", "-P", str(NO_NETWORK)]
    env = _harbors_own(machine.path) | {"DOCKER_DEFAULT_PLATFORM": source.platform}
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=2, env=env, start_new_session=True)
    except OSError as err:
        raise RunError(f"Harbor couldn't start: {err.strerror or err}") from None
    try:
        code = _wait(process, None)
    finally:
        _end_what_is_left(process)
    if code != 0:
        raise RunError(
            f"Docker can't keep a container off the internet the way Harbor does it, which {', '.join(names)}"
            f" need{'s' * (len(names) == 1)}, so no task was started and nothing was billed. What went wrong is above."
        )


def _pull(image: str, source: Dataset, machine: Machine) -> str | None:
    """Downloads an image, and returns what Docker said if it couldn't."""
    command = [*machine.docker, "pull", "--quiet", "--platform", source.platform, image]
    env = passed_environment(machine.path)
    with tempfile.TemporaryFile() as output:
        try:
            # In gg-eval's own process group, so that it ends with it even when gg-eval has no time to end it.
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=output, env=env)
        except OSError as err:
            return f"{err.strerror or err}"
        try:
            code = _wait(process, None)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        output.seek(0)
        said = output.read(MOST_OUTPUT_BYTES).decode("utf-8", errors="replace")
    return None if code == 0 else _shown(said) or f"exit code {code}"


# What a task is made of, and what is left out of it, as harbor/publisher/packager.py has them.
TASK_FILES = ("task.toml", "instruction.md", "README.md", "trajectory.json")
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


# Docker says it has a little less memory than it was given, as its own system keeps some of it: 15.6 GB of 16.
KEPT_BACK = 1.05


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
    at_once, why = how_many_at_once(taken, machine)
    if why:
        say(f"{at_once} task{'s run' if at_once != 1 else ' runs'} at once, not {CONCURRENT}, since Docker has {why}.")
    else:
        say(f"Up to {at_once} tasks run at once.")
    if at_once == 1 and len(taken) > 1:
        say(one_at_a_time(len(taken), source.hours))
    if emulated := _emulated(source, machine):
        say(f"{emulated['what']} {emulated['why']}")
    if short := short_of_disk(_disk_mb(taken, machine) / 1000, machine.free_bytes / 1e9):
        say(short)
    source = claude_codex.agent_key_source()
    said = f", {claude_codex.KEY_FROM[source]}" if source else ""
    say(f"What Claude Code uses is billed to your Anthropic API key{said}.")
    say(f"{KEY_CAN_BE_SEEN} {WHY_IT_CAN}")
    say()
    return at_once


def how_many_at_once(taken: Sequence[Needs], machine: Machine | None) -> tuple[int, str]:
    """How many tasks run at once, and what Docker has too little of for CONCURRENT of them, or nothing."""
    if machine is None:
        return CONCURRENT, ""
    # As _too_much compares them.
    memory_bytes = round(machine.memory_bytes * KEPT_BACK) if machine.memory_bytes else None
    memory = at_once_in([task.memory_mb * 2**20 for task in taken], memory_bytes)
    cpus = at_once_in([task.cpus for task in taken], machine.cpus)
    at_once = min(memory, cpus)
    why = []
    if memory == at_once < CONCURRENT:
        most = max(task.memory_mb for task in taken) / 1024
        why.append(f"{(machine.memory_bytes or 0) / 2**30:.0f} GB of memory and the tasks ask for up to {most:.0f} GB")
    if cpus == at_once < CONCURRENT:
        why.append(f"{machine.cpus} CPUs and the tasks ask for up to {max(task.cpus for task in taken)}")
    return at_once, ", and ".join(f"{reason} each" for reason in why)


def at_once_in(asked: list[int], has: int | None) -> int:
    """CONCURRENT, or fewer, so that the tasks that ask for the most fit together in what Docker has."""
    at_once = CONCURRENT
    if has:
        most = sorted(asked, reverse=True)
        while at_once > 1 and sum(most[:at_once]) > has:
            at_once -= 1
    return at_once


def one_at_a_time(count: int, hours: int) -> str:
    return f"One at a time, {count} tasks can take very long: up to {count * hours} hours."


# An estimate: images are mostly programs and libraries, which gzip makes about two and a half times smaller.
UNPACKED = 2.5


def _disk_mb(taken: Sequence[Needs], machine: Machine | None) -> int:
    """An estimate of what the tasks' images take, and of what the ones that run at once can write."""
    at_once, _ = how_many_at_once(taken, machine)
    images = round(sum(task.download_mb for task in taken) * UNPACKED)
    return images + sum(sorted((task.storage_mb for task in taken), reverse=True)[:at_once])


def short_of_disk(needs_gb: float, free_gb: float) -> str | None:
    """No more than a warning: the disk that Docker writes to can be another than the repository's."""
    if free_gb >= needs_gb:
        return None
    return (
        f"The unpacked images and the running tasks can take an estimated {needs_gb:.0f} GB, and the disk that this"
        f" repository is on has {free_gb:.0f} GB free. Docker may keep them on another disk."
    )


def harbor_args(
    tasks: Path, names: list[str], model: str, web: bool, job: Path, at_once: int = CONCURRENT
) -> list[str]:
    """`harbor run`'s arguments."""
    args = ["run", "--path", str(tasks), "--agent", AGENT, "--model", model]
    args += ["--env", ENVIRONMENT, "--delete"]
    # One attempt at each task, and none again after an error, as for every eval gg-eval runs.
    args += ["--n-attempts", "1", "--max-retries", "0", "--n-concurrent", str(at_once)]
    args += ["--jobs-dir", str(job.parent), "--job-name", job.name]
    # Harbor's agent gives these to Claude Code as a settings file. A skill of the repository's can have hooks too.
    args += ["--agent-kwarg", f"config={json.dumps(CLAUDE_SETTINGS)}"]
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
    key = own_keys.agent_key("ANTHROPIC")
    if key is None:
        raise RunError(claude_codex.agent_key_problem() or "The agent can't run on your API key.")
    env["ANTHROPIC_API_KEY"] = key.value
    # Docker elsewhere, as on Apple Silicon, otherwise looks for images of its own kind, which there are none of.
    env["DOCKER_DEFAULT_PLATFORM"] = source.platform
    if staged:
        env[FILES] = str(staged)
    return env


def _run_harbor(
    argv: list[str], env: dict[str, str], job: Path, machine: Machine, watch: "_Watch | None", warnings: list[str]
) -> int | None:
    """Harbor's exit code, or None if it was stopped. Adds to `warnings` what it may have left behind."""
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
        _ask_to_stop(process)
        return None
    finally:
        warnings += _clean_up(process, job, machine)


def _ask_to_stop(process: subprocess.Popen) -> None:
    print(
        "\nStopping. Harbor is ending its tasks and removing their containers, which can take a few minutes.",
        file=sys.stderr,
        flush=True,
    )
    with suppress(OSError):
        assert process.stdin is not None
        process.stdin.write(b"stop\n")
        process.stdin.close()
    with suppress(KeyboardInterrupt, subprocess.TimeoutExpired), _stop_signals_as_interrupts():
        _wait(process, STOP_WAIT_S)


def _clean_up(process: subprocess.Popen, job: Path, machine: Machine) -> list[str]:
    """Ends what is left of Harbor, then removes what is left of its containers, and returns what to tell the user of
    any that may still be there."""
    until = time.monotonic() + CLEAN_UP_S
    try:
        with _stop_signals_as_interrupts():
            ended = _end_what_is_left(process)
            left = remove_leftovers(job, machine.docker, machine.path, until)
            if ended:
                time.sleep(SECOND_LOOK_S)
                left = remove_leftovers(job, machine.docker, machine.path, until)
            return left
    except KeyboardInterrupt:
        return [_not_known(job)]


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
        self.job, self.picked, self.tell = job, picked, tell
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


@contextmanager
def _stop_signals_held() -> Generator[None]:
    """Goes on through a Ctrl-C or SIGTERM, for what has to be finished once it is started."""

    def hold(_signum, _frame) -> None:
        with suppress(OSError):
            os.write(2, b"\nHarbor is done. Taking your API key out of the run's files first.\n")

    before = {}
    # Not in the main thread, where neither gets through.
    with suppress(ValueError):
        for number in (signal.SIGINT, signal.SIGTERM):
            before[number] = signal.signal(number, hold)
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def _end_what_is_left(process: subprocess.Popen) -> bool:
    """Ends Harbor, if it is still running, and what it started and left running, such as a `docker compose up` that
    goes on making containers. Returns whether there may have been any."""
    stopped = process.returncode is None
    if stopped:
        _kill(process)
    if sys.platform == "win32":
        # There, what a program that has ended had started can't be told from anything else.
        return True
    found = False
    for _ in range(50):
        left = _in_session(process.pid)
        # Another program only gets Harbor's process id, and a session of that id, once nothing is left of Harbor's.
        if not left or (process.returncode is not None and process.pid in left):
            break
        found = True
        for pid in left:
            with suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.02)
    return stopped or found


def _in_session(session: int) -> list[int]:
    """What runs in a session, which the Docker command's plugins stay in, though not in its process group."""
    found = []
    for pid in psutil.pids():
        with suppress(OSError):
            if sys.platform != "win32" and os.getsid(pid) == session:
                found.append(pid)
    return found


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


# What Docker has of a Compose project: how it is listed, what it goes by, and how it is removed.
LEFT_BY_COMPOSE = {
    "container": (["ls", "--all"], "ID", ["rm", "--force", "--volumes"]),
    "network": (["ls"], "ID", ["rm", "--force"]),
    "volume": (["ls"], "Name", ["rm", "--force"]),
}


def remove_leftovers(job: Path, docker: list[str], path: str, until: float) -> list[str]:
    """Removes what Harbor started for a job's tasks and left behind, and returns what to tell the user of anything that
    may still be there.

    Harbor names each task's Compose project after its trial's folder, which no other run's has the name of.
    """
    try:
        prefixes = _projects(job)
    except OSError:
        return [_not_known(job)]
    if not prefixes:
        return []

    def ask(*args: str) -> str | None:
        left = until - time.monotonic()
        return _quiet([*docker, *args], path, min(left, CHECK_TIMEOUT_S)) if left > 0 else None

    def there(kind: str) -> list[str] | None:
        listing, name, _ = LEFT_BY_COMPOSE[kind]
        listed = ask(kind, *listing, "--format", f'{{{{.Label "com.docker.compose.project"}}}} {{{{.{name}}}}}')
        if listed is None:
            return None
        lines = (line.partition(" ") for line in listed.splitlines())
        return [found for project, _, found in lines if project.startswith(prefixes) and _is_name(found)]

    said = []
    for kind, (_, _, remove) in LEFT_BY_COMPOSE.items():
        found = there(kind)
        if found and ask(kind, *remove, *found) is None:
            # Some of them may be gone all the same.
            found = there(kind)
        elif found:
            found = []
        if found is None:
            return [*said, _not_known(job)]
        if found:
            command = " ".join(["docker", kind, *remove, *found])
            said.append(f"Docker couldn't remove every {kind} of this run. To remove what is left: {command}")
    return said


def _projects(job: Path) -> tuple[str, ...]:
    """How the Compose projects of a job's tasks start."""
    return tuple(_project(f"{trial.name}__") for trial in _folders(job))


def _not_known(job: Path) -> str:
    said = "Docker didn't say whether anything of this run is left, so its containers may still be there."
    said += " To check, run `docker container ls --all`, `docker network ls` and `docker volume ls`"
    try:
        projects = _projects(job)
    except OSError:
        projects = ()
    if not projects:
        return f"{said}."
    more = f", and so on for its {len(projects)} tasks" if len(projects) > 3 else ""
    return f"{said}, and look for names that start with {', '.join(projects[:3])}{more}."


def _hide_key(job: Path) -> list[str]:
    """Takes the key out of the job's files, as Harbor's own clean-up doesn't for all of them, or at all when it is
    stopped before the end. Returns what to tell the user of any that it may still be in."""
    keys = dict.fromkeys(value for _, value in own_keys.secrets(claude_codex.SIGNS_IN.__contains__))
    left = list(dict.fromkeys(path for key in keys for path in hide_key(job, key)))
    if not left:
        return []
    shown = ", ".join(_visible(path) for path in left[:5]) + (f" and {len(left) - 5} more" if len(left) > 5 else "")
    return [
        "Your API key may be in these files, which gg-eval didn't change, as they aren't text or couldn't be read and"
        f" written: {shown}"
    ]


def _visible(path: Path | str) -> str:
    """A path from a job folder, or a text with one, whole, with what a terminal would act on or can't show written as
    its code: a task's container can name its files anything."""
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
    def problem(self) -> str | None:
        """Why the agent didn't get its try at the task, or None if it did. The tests can have run all the same, on what
        was there."""
        if self.result is None:
            return "Harbor's result.json can't be read."
        info = self.result.get("exception_info")
        if isinstance(info, dict) and info.get("exception_type") in NO_GRADE:
            return f"The task's own grader couldn't run, so there is no grade.{self._graders_words}"
        if isinstance(info, dict) and info.get("exception_type") not in (TIMED_OUT, *AGENT_EXITS):
            return _failure(info)
        if self.ending.fault:
            reason = FAULTS.get(self.ending.fault, "The API didn't answer Claude Code.")
        elif not self.ending.replied:
            reason = "Claude Code didn't start, or never got an answer from the model."
        else:
            return None
        return f"{reason} It said: {_shown(self.ending.said)}" if self.ending.said else reason

    @cached_property
    def ending(self) -> "Ending":
        return _ending(self)

    @cached_property
    def reward(self) -> float | None:
        """What the task's tests gave, or None where the agent didn't get its try at the task."""
        rewards = _dict(_dict((self.result or {}).get("verifier_result")).get("rewards"))
        reward = rewards.get("reward")
        if isinstance(reward, bool) or not isinstance(reward, int | float) or self.problem:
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
        if self.reward is not None or self.problem:
            return self.problem
        # The agent had its try, however that ended, and Harbor says no more than that.
        ended = self.ended or ""
        ended += "" if ended.endswith((".", "!", "?")) else "."
        return f"{ended} The task's own grader gave no grade.{self._graders_words}".removeprefix(". ")

    @property
    def _graders_words(self) -> str:
        said = _shown(_first_line(self))
        return f" It said: {said}" if said else ""

    @property
    def ended(self) -> str | None:
        """What went wrong, which a task that was graded can have too, such as its time running out."""
        info = (self.result or {}).get("exception_info")
        if self.problem or not isinstance(info, dict):
            return self.problem
        if info.get("exception_type") == TIMED_OUT:
            return _failure(info)
        code = re.match(r"Command failed \(exit (\d+)\)", str(info.get("exception_message") or ""))
        ended = f"Claude Code stopped with {f'exit code {code[1]}' if code else 'an error'}."
        return f"{ended} It said: {_shown(self.ending.said)}" if self.ending.said else ended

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
    warnings = about.get("warnings")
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
        warnings=[
            _visible(said)[:MOST_WARNING_CHARS]
            for said in (warnings if isinstance(warnings, list) else [])[:MOST_WARNINGS]
            if isinstance(said, str)
        ],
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
        with _opened(trial, "claude-code.txt") as f:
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
        with _opened(trial, "verifier/test-stdout.txt") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - MOST_OUTPUT_BYTES))
            return _without_key(f.read(MOST_OUTPUT_BYTES).decode("utf-8", errors="replace")).strip() or None
    except OSError:
        return None


def _first_line(trial: Trial) -> str:
    """The first line that the task's tests printed."""
    try:
        with _opened(trial, "verifier/test-stdout.txt") as f:
            lines = f.read(MOST_OUTPUT_BYTES).decode("utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return next((line for line in lines if line.strip()), "")


def instruction(e: Eval, task: str) -> str | None:
    """What a task asked, from the tasks that were downloaded to run it, which may be gone since."""
    try:
        with store.open_file(dataset_folder(e) / task / "instruction.md") as f:
            return f.read(MOST_OUTPUT_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None


def _opened(trial: Trial, name: str) -> BinaryIO:
    """A file of a trial's, which a task's container could have written. Raises OSError for one behind a link."""
    file = trial.folder / name
    if file.parent.is_symlink():
        raise OSError(f"{file.parent.name} is a link.")
    return store.open_file(file)


ANTHROPIC_KEY = re.compile(r"sk-ant-[A-Za-z0-9_-]+")


def _without_key(text: str) -> str:
    """Without the API key, which is taken out of a job's files, but not if that is cut short."""
    text = own_keys.without_secrets(text, claude_codex.SIGNS_IN.__contains__)
    # The key may be another one since the run.
    return ANTHROPIC_KEY.sub("[ANTHROPIC_API_KEY]", text)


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
    given, made = _count(context.get("n_input_tokens")), _count(context.get("n_output_tokens"))
    return None if given is None or made is None else given + made


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


TIMED_OUT = "AgentTimeoutError"
# What Harbor calls it when a task's tests ended without writing a grade.
NO_GRADE = ("RewardFileNotFoundError", "RewardFileEmptyError")
# What Harbor calls a try whose Claude Code ended with an error. It picks one by words it finds anywhere in what Claude
# Code printed, the output of the agent's own commands too, so gg-eval goes by how Claude Code says it ended instead.
AGENT_EXITS = (
    "NonZeroAgentExitCodeError",
    "ApiError",
    "ApiRateLimitError",
    "ApiUsageLimitError",
    "ApiInternalServerError",
    "ApiOverloadedError",
    "ApiConnectionClosedError",
    "ApiResponseStalledError",
    "OutputTokenExceededError",
    "ContextWindowExceededError",
    "UnknownApiError",
    "ApiProviderResourceNotFoundError",
    "AgentSafetyRefusalError",
    "AgentAuthenticationError",
    "ModelNotFoundError",
    "NetworkConnectionError",
)

# Claude Code's own names for why a request to the API failed: `error` in a message it writes in the model's place. One
# that isn't here is a fault too.
FAULTS = {
    "authentication_failed": "Claude Code couldn't sign in with the API key.",
    "oauth_org_not_allowed": "Claude Code couldn't sign in with the API key.",
    "account_on_hold": "The API key's account is on hold.",
    "verification_required": "The API key's account has to be verified.",
    "billing_error": "The API key's credit or usage limit ran out, or its organization is disabled.",
    "rate_limit": "The API's rate limit was reached.",
    "overloaded": "The API was overloaded.",
    "server_error": "The API failed.",
    "model_not_found": "The API doesn't have the agent's model, or not for this key.",
}
BY_STATUS = {
    400: "invalid_request",
    401: "authentication_failed",
    402: "billing_error",
    403: "authentication_failed",
    404: "model_not_found",
    413: "invalid_request",
    429: "rate_limit",
    529: "overloaded",
}
# These come of what the agent sent, such as a conversation that got too long, and are graded, but the API also turns
# down an account that way.
AGENTS_OWN = ("invalid_request", "max_output_tokens")
OF_THE_ACCOUNT = re.compile(r"credit balance|API usage limits|organization has been disabled", re.IGNORECASE)
# What the API says to the agent's own request, whatever name Claude Code gives it: that it is too long, or a refusal,
# in the words that Harbor knows one by.
OF_THE_REQUEST = re.compile(
    r"prompt is too long|request too large|output token maximum|safety measures that flagged|Cyber Verification Program"
    r"|flagged for possible cybersecurity risk|request was blocked by our safety systems"
    r"|can.t help with this\. Start a new session to continue|blocked by content filtering policy"
    r"|violate our Usage Policy|anthropic\.com/legal/aup|triggered cyber-related safeguards",
    re.IGNORECASE,
)
REFUSED = "model_refusal_no_fallback"
# Claude Code's `terminal_reason` for a conversation that it couldn't go on with. Another is `api_error`.
OWN_ENDINGS = (
    "blocking_limit",
    "image_error",
    "malformed_tool_use_exhausted",
    "prompt_too_long",
    "rapid_refill_breaker",
)


@dataclass(frozen=True)
class Ending:
    """How Claude Code's try at a task ended, by what it printed."""

    replied: bool
    """Whether the model ever answered it."""
    fault: str | None
    """Claude Code's name for what ended it, if that was the API, the account or the network."""
    said: str
    """Claude Code's own words for what went wrong, or the last ones it printed that aren't JSON."""


def _ending(trial: Trial) -> Ending:
    result: dict[str, Any] = {}
    last: dict[str, Any] = {}
    plain, refused = "", ""
    replied = (_count(_dict((trial.result or {}).get("agent_result")).get("n_output_tokens")) or 0) > 0
    # Back to the last answer that isn't a subagent's, which can fail without ending the try.
    for line in _printed(trial):
        if isinstance(line, str):
            plain = plain or line
        elif line.get("type") == "result":
            result = result or line
        elif line.get("type") == "system" and line.get("subtype") == REFUSED:
            refused = refused or str(line.get("content") or REFUSED)
        elif line.get("type") == "assistant":
            answered = _is_an_answer(line)
            replied = replied or answered
            if line.get("parent_tool_use_id") is None:
                last = last or line
                if answered:
                    break
    replied = replied or any(isinstance(line, dict) and _is_an_answer(line) for line in _printed(trial, start=True))
    failed = last.get("error") or result.get("is_error") is True
    error = last.get("error") if isinstance(last.get("error"), str) else None
    if failed and not error:
        status = result.get("api_error_status")
        if isinstance(status, int):
            error = BY_STATUS.get(status, "server_error" if status >= 500 else "unknown")
        elif result.get("terminal_reason") == "api_error":
            error = "unknown"
    said = (_words(last, result) if failed else "") or ("" if replied else plain)
    if result.get("terminal_reason") in OWN_ENDINGS:
        return Ending(True, None, said)
    if error in (*AGENTS_OWN, "unknown", None) and (refused or (error and OF_THE_REQUEST.search(said))):
        return Ending(True, None, said or refused)
    if error in AGENTS_OWN:
        error = "billing_error" if OF_THE_ACCOUNT.search(said) else None
    return Ending(replied, error, said)


def _words(last: dict[str, Any], result: dict[str, Any]) -> str:
    content = _dict(last.get("message")).get("content") if last.get("error") else None
    texts = [_dict(block).get("text") for block in content] if isinstance(content, list) else []
    errors = result.get("errors")
    texts += [result.get("result"), *(errors if isinstance(errors, list) else [])]
    return next((text.strip() for text in texts if isinstance(text, str) and text.strip()), "")


def _is_an_answer(line: dict[str, Any]) -> bool:
    """Whether a line is the model's. A message with an error, or of no model, is Claude Code's own."""
    model = _dict(line.get("message")).get("model")
    return line.get("type") == "assistant" and not line.get("error") and model != "<synthetic>"


def _printed(trial: Trial, *, start: bool = False) -> Generator[dict[str, Any] | str]:
    """The last lines that Claude Code printed on a task, the last one first: those of JSON, and others as text. Or, of
    an output too long to be read whole, the first ones, which don't say how it ended."""
    try:
        with _opened(trial, "claude-code.txt") as f:
            size = f.seek(0, os.SEEK_END)
            if start and size <= MOST_END_BYTES:
                return
            f.seek(0 if start else max(0, size - MOST_END_BYTES))
            lines = f.read(MOST_END_BYTES).splitlines()
            if size > MOST_END_BYTES:
                # Cut where the reading starts or stops.
                lines = lines[:-1] if start else lines[1:]
    except OSError:
        return
    for line in reversed(lines):
        try:
            said = json.loads(line)
        except (ValueError, RecursionError):
            said = line.decode("utf-8", errors="replace").strip()
        if said and isinstance(said, dict | str):
            yield said


def _failure(info: dict[str, Any]) -> str:
    kind = _shown(str(info.get("exception_type") or "Error"))
    message = str(info.get("exception_message") or "").strip()
    line = (message.splitlines() or [""])[0]
    return f"{kind}: {_shown(line) if line else NO_MESSAGE}"


def _shown(text: str) -> str:
    """Text from a job folder as one plain line, without the API key or other secrets if they are somehow in it."""
    text = redact(_without_key(text))
    text = re.sub(r"\[/?[a-z ]+\]", "", text)
    line = re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in text)).strip()
    return line if len(line) <= MOST_ERROR_CHARS else line[: MOST_ERROR_CHARS - 1].rstrip() + "…"
