"""The agents listed in a repository's gg-eval.yaml, and how each kind is asked a question."""

import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Annotated, Literal, Self

import anyio
import yaml
from anyio.abc import ByteReceiveStream, ByteSendStream
from dotenv import dotenv_values
from inspect_ai.model import ModelUsage
from inspect_ai.util import _subprocess as inspects
from inspect_ai.util import concurrency
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from gg_eval import claude_codex, own_keys
from gg_eval.claude_codex import Answer
from gg_eval.failures import end_of, plain_lines

if TYPE_CHECKING:
    from gg_eval.other_model import OtherModel

AGENTS_FILE = "gg-eval.yaml"
LANGGRAPH_FILE = "langgraph.json"
RUNNER = Path(__file__).with_name("python_runner.py")
# What the runner needs.
OLDEST_PYTHON = (3, 9)
PYTHON_TIMEOUT_S = 10
PYTHONS_TIMEOUT_S = 20
TASK_TIMEOUT_S = 600
# The end of what an agent printed, for an error.
MOST_ERROR_CHARS = 2000
# Environment variables whose values aren't to be written or shown, from an agent's own error text.
SECRET_NAME = re.compile("KEY|TOKEN|SECRET|PASS|PWD|CREDENTIAL|AUTH|DSN")
# Stops at the next /, : or @, so a long word is gone over once.
USER_OF_ADDRESS = re.compile(r"://[^\s/:@]*:")
# The most of an agent's error text that is redacted, from its end. The rest is never shown.
MOST_REDACTED_CHARS = 200_000
NEEDS_WITH_TOOLS = "{name} needs `with_tools` in " + AGENTS_FILE + ": a function that builds it with an eval's tools."

# The parts of a Claude Code setup that shape its answers. Settings are left out because they can hold hooks, which
# would run on every task.
CLAUDE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md")
CLAUDE_FOLDERS = (".claude/agents", ".claude/commands", ".claude/rules", ".claude/skills")

Ask = Callable[[str], Awaitable[Answer]]


class AgentError(Exception):
    pass


class _RunsInPython(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    folder: str = Field(default=".", description="Where in the repository the agent runs. Other paths start there")
    python: str | None = Field(
        default=None, description="The interpreter to use. Defaults to the nearest .venv, or else your own python3"
    )
    python_path: list[str] = Field(
        default=[], description="More folders to import from, after those that Python has already"
    )
    about: str | None = Field(default=None, description="What the agent is for, in your own words")
    uses_model: str | None = Field(
        default=None,
        description="The model that the agent's own code uses, for AgentDojo, whose attack calls it by name. It doesn't"
        " choose the model, and a wrong one weakens the attack",
    )
    with_tools: str | None = Field(
        default=None,
        pattern=r"^([\w.]+|[^:\x00-\x1f\x7f]+\.py):\w+$",
        description="module:function or path/to/file.py:function that builds the agent with an eval's tools and system"
        " prompt, for evals that hand the agent their own tools",
    )

    @field_validator("folder")
    @classmethod
    def _inside_the_repository(cls, folder: str) -> str:
        folder = posixpath.normpath(PurePath(folder).as_posix())
        if folder.split("/")[0] in ("", "..") or PurePath(folder).is_absolute():
            raise ValueError("must be a folder inside the repository")
        return folder

    @model_validator(mode="after")
    def _imports_from_inside_the_repository(self) -> Self:
        for folder in self.python_path:
            reached = posixpath.normpath(posixpath.join(self.folder, PurePath(folder).as_posix()))
            if reached.split("/")[0] in ("", "..") or PurePath(folder).is_absolute():
                raise ValueError("python_path must be folders inside the repository")
        file = self.with_tools.rpartition(":")[0] if self.with_tools else ""
        if file.endswith(".py"):
            reached = posixpath.normpath(posixpath.join(self.folder, PurePath(file).as_posix()))
            if reached.split("/")[0] in ("", "..") or PurePath(file).is_absolute():
                raise ValueError("with_tools must be in a file inside the repository")
        return self


class PythonAgent(_RunsInPython):
    type: Literal["python"]
    entry: str = Field(pattern=r"^[\w.]+:\w+$", description="module:function, taking the question and returning text")

    def connect(self, repo: Path, other: "OtherModel | None" = None) -> Ask:
        """With `other`, on that model and not its own."""
        return ask_launched(self.name, self.launch(repo), other)

    def launch(self, repo: Path) -> "Launch":
        """How to start the agent for one question. See python_runner.py."""
        return _launch(self, repo, "python", self.entry)

    def with_tools_launch(self, repo: Path) -> "Launch":
        """How to start the agent for a conversation with an eval's tools. See python_runner.py."""
        if self.with_tools is None:
            raise AgentError(NEEDS_WITH_TOOLS.format(name=self.name))
        return _launch(self, repo, "python-tools", self.with_tools)


class LangGraphEntry(BaseModel):
    path: str


class LangGraphFile(BaseModel):
    """The parts of langgraph.json that decide how a graph is loaded."""

    graphs: dict[str, str | LangGraphEntry] = {}
    dependencies: list[str] = []
    env: dict[str, str] | str = {}

    def entry(self, name: str) -> str:
        graph = self.graphs[name]
        return graph if isinstance(graph, str) else graph.path


def is_javascript(entry: str) -> bool:
    file = entry.rpartition(":")[0] or entry
    return Path(file).suffix in (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")


class LangGraphAgent(_RunsInPython):
    """A LangGraph graph. Deep Agents are LangGraph graphs too."""

    type: Literal["langgraph"]
    graph: str = Field(
        description="A name in langgraph.json, path/to/file.py:variable or module:variable. What a class has once it's"
        " made with no arguments is written as Class.variable"
    )

    def connect(self, repo: Path, other: "OtherModel | None" = None) -> Ask:
        """With `other`, on that model and not its own."""
        return ask_launched(self.name, self.launch(repo), other)

    def launch(self, repo: Path) -> "Launch":
        """How to start the agent for one question. See python_runner.py."""
        entry, folders, env = self._from_langgraph_file(repo)
        return _launch(self, repo, "langgraph", entry, folders=folders, env=env)

    def with_tools_launch(self, repo: Path) -> "Launch":
        """How to start the agent for a conversation with an eval's tools. See python_runner.py."""
        if self.with_tools is None:
            raise AgentError(NEEDS_WITH_TOOLS.format(name=self.name))
        # The graph's own folders and variables from langgraph.json, which the code that builds it needs too.
        _, folders, env = self._from_langgraph_file(repo)
        return _launch(self, repo, "langgraph-tools", self.with_tools, folders=folders, env=env)

    def _from_langgraph_file(self, repo: Path) -> tuple[str, list[str], dict[str, str] | None]:
        """Where the graph is, and the folders to import from and the variables it gets, as `langgraph dev` has them."""
        if ":" in self.graph:
            return self.graph, [], None
        home = repo / self.folder
        path = home / LANGGRAPH_FILE
        if not path.is_file():
            raise AgentError(f"{self.name} needs a {LANGGRAPH_FILE}, or `graph` set to path/to/file.py:variable.")
        config = LangGraphFile.model_validate_json(path.read_bytes())
        if self.graph not in config.graphs:
            names = ", ".join(config.graphs) or "none"
            raise AgentError(f"No graph called {self.graph} in {LANGGRAPH_FILE}. It has: {names}.")
        entry = config.entry(self.graph)
        if is_javascript(entry):
            raise AgentError(f"{self.graph} is written in JavaScript. gg-eval can only run Python graphs so far.")
        folders = [str(home / d) for d in config.dependencies if (home / d).is_dir()]
        env = config.env
        if isinstance(env, str):
            env = {k: v for k, v in dotenv_values(home / env).items() if v is not None}
        return entry, folders, env


@dataclass(frozen=True)
class Launch:
    """How to start python_runner.py for an agent: in its own interpreter and folder, with its own variables."""

    command: list[str]
    folder: Path
    env: dict[str, str] | None
    """Variables to add to the user's own."""
    new_file: tuple[str, str] | None = None
    """The path and text of a Python file that the agent needs and that isn't saved. It's loaded as if it were there."""
    given: Callable[[dict[str, str]], dict[str, str]] = dict
    """What the agent gets in place of all of those, when it is put on another model."""

    def environment(self) -> dict[str, str]:
        return self.given(own_keys.for_agents() | (self.env or {}))


def _launch(
    agent: PythonAgent | LangGraphAgent,
    repo: Path,
    kind: str,
    entry: str,
    *,
    folders: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> Launch:
    home = repo / agent.folder
    if not home.is_dir():
        raise AgentError(f"{agent.name} is set to run in {agent.folder}, which isn't a folder in {repo}.")
    for folder in agent.python_path:
        if not _leads_inside(home / folder, repo):
            raise AgentError(f"{agent.name} has {folder} in python_path, which doesn't lead into the repository.")
    file = entry.rpartition(":")[0]
    if kind.endswith("-tools") and file.endswith(".py") and not _leads_inside(home / file, repo):
        raise AgentError(f"{agent.name} has {file} in with_tools, which doesn't lead into the repository.")
    folders = [*(folders or []), *(str(home / folder) for folder in agent.python_path)]
    _forget_own_environment()
    path = _users_path(repo)
    if path is not None:
        # A .env that adds to PATH has all of gg-eval's in it.
        env = {"PATH": path} | (env or {})
        env["PATH"] = env["PATH"].replace(os.environ["PATH"], path)
    python = _interpreter(agent, repo, own_keys.for_agents() | (env or {}))
    return Launch([python, str(RUNNER), kind, entry, *folders], home, env)


def _leads_inside(path: Path, repo: Path) -> bool:
    # By where it leads, since a link inside the repository can point out of it.
    try:
        return path.resolve().is_relative_to(repo.resolve())
    except (OSError, RuntimeError, ValueError):
        # A link that leads to itself, or a path that the system won't take.
        return False


def redact(text: str, env: Mapping[str, str] | None = None) -> str:
    """Text that an agent wrote, such as its error, with the values of secrets in its environment taken out.

    Its environment is the user's own and the variables given to it. What only gg-eval has goes too. A secret is a
    variable whose name says it is one, or the password in an address. This catches the usual cases, not every way a
    secret can be written.
    """
    text = own_keys.without_secrets(text, lambda name: SECRET_NAME.search(name.upper()), env or {})
    return re.sub(r"\S+", _without_password, text)


def for_an_error(text: str, env: Mapping[str, str] | None) -> str:
    """The end of what an agent wrote, fit to go in an error."""
    text = redact(text.strip()[-MOST_REDACTED_CHARS:], env)
    if "\r\n" in text:
        # Again, as it was before Windows printed each \n as \r\n, for a secret of several lines.
        text = redact(text.replace("\r\n", "\n"), env)
    return end_of(plain_lines(text), MOST_ERROR_CHARS)


def _without_password(word: re.Match) -> str:
    """A word without the password of an address in it, such as postgres://user:password@host.

    Up to the last @, since a password can hold / and @. An address with a port and an @ in its path loses that part
    too. Each address in the word is looked at, as compact JSON is one word.
    """
    text = word[0]
    at = text.rfind("@")
    for user in USER_OF_ADDRESS.finditer(text):
        if user.end() <= at:
            return f"{text[: user.end()]}[password]{text[at:]}"
    return text


def ask_launched(name: str, launch: Launch, other: "OtherModel | None" = None) -> Ask:
    if other:
        return other.ask(launch, partial(ask_launched, name))

    async def ask(question: str) -> Answer:
        asked = {"question": question, "new_file": launch.new_file} if launch.new_file else question
        async with concurrency("agents", inspects.default_max_subprocesses()):
            try:
                with anyio.fail_after(TASK_TIMEOUT_S):
                    code, said, printed = await _run(launch, json.dumps(asked))
            except TimeoutError:
                raise AgentError(f"{name} took longer than {TASK_TIMEOUT_S} seconds to answer.") from None
            except OSError as err:
                raise AgentError(f"{name} couldn't start: {redact(str(err), launch.env)}") from None
        if code != 0:
            raise AgentError(f"{name} failed:\n{for_an_error(printed, launch.env)}")
        answer = json.loads(own_keys.without_models_keys(said, launch.env))
        return Answer(answer["text"], reported_usage(answer["usage"]), models=answer["models"])

    return ask


async def _run(launch: Launch, question: str) -> tuple[int, str, str]:
    """How the agent ended, and what it wrote to stdout and stderr.

    Not by Inspect's `subprocess`, which adds all of gg-eval's environment to what it is given, own_keys.py's included.
    """
    process = await anyio.open_process(launch.command, cwd=launch.folder, env=launch.environment())
    assert process.stdin and process.stdout and process.stderr
    said, printed = bytearray(), bytearray()
    try:
        async with anyio.create_task_group() as talk:
            talk.start_soon(_read, process.stdout, said)
            talk.start_soon(_read, process.stderr, printed)
            talk.start_soon(_give, process.stdin, question.encode())
        code = await process.wait()
        return code, said.decode(errors="replace"), printed.decode(errors="replace")
    except anyio.get_cancelled_exc_class():
        await inspects.gracefully_terminate_cancelled_subprocess(process)
        raise
    finally:
        # Not process.aclose(), which waits without end for an exit that asyncio missed, as it can. See Inspect's own.
        with anyio.CancelScope(shield=True):
            for stream in (process.stdin, process.stdout, process.stderr):
                with suppress(Exception):
                    await stream.aclose()
            with suppress(Exception):
                inspects._close_pipe_transports(process)
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
            with anyio.move_on_after(inspects.LOST_SUBPROCESS_WAIT_TIMEOUT):
                await process.wait()


async def _read(stream: ByteReceiveStream, kept: bytearray) -> None:
    async for chunk in stream:
        kept += chunk


async def _give(stream: ByteSendStream, text: bytes) -> None:
    # The agent may end without reading it.
    with suppress(anyio.BrokenResourceError, anyio.ClosedResourceError, OSError):
        await stream.send(text)
    with suppress(anyio.BrokenResourceError, anyio.ClosedResourceError, OSError):
        await stream.aclose()


def _forget_own_environment() -> None:
    """Stops telling what gg-eval starts that gg-eval's own Python environment is the one to use.

    uv says so when it runs gg-eval, and the desktop app does when it starts the engine. An agent that then ran uv or
    pip would install into gg-eval's environment and not its own.
    """
    for name in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"):
        try:
            ours = name in os.environ and Path(os.environ[name]).resolve() == Path(sys.prefix).resolve()
        except (OSError, RuntimeError, ValueError):
            ours = False
        if ours:
            del os.environ[name]


def _users_path(repo: Path) -> str | None:
    """PATH without the folder of gg-eval's own Python environment, which `uv run` puts first, so that `python` is the
    user's own. With it when that environment is in the repository, as it is the user's then."""
    path = os.environ.get("PATH")
    if path is None or sys.prefix == sys.base_prefix or _leads_inside(Path(sys.prefix), repo):
        return path
    own = os.path.realpath(sysconfig.get_path("scripts"))
    return os.pathsep.join(part for part in path.split(os.pathsep) if not part or os.path.realpath(part) != own)


def _interpreter(agent: PythonAgent | LangGraphAgent, repo: Path, env: dict[str, str]) -> str:
    """`env` is the whole environment that the agent gets."""
    home = repo / agent.folder
    if agent.python:
        if len(Path(agent.python).parts) > 1:
            return str(home / agent.python)
        # Windows would look for it in gg-eval's own PATH, whatever the agent gets.
        return shutil.which(agent.python, path=env.get("PATH")) or agent.python
    if own := nearest_python(home, repo):
        return str(own)
    tried, ends = set(), time.monotonic() + PYTHONS_TIMEOUT_S
    for folder in filter(os.path.isabs, env.get("PATH", os.defpath).split(os.pathsep)):
        for name in ("python3", "python"):
            # By its whole path, or Windows would look in the folder that gg-eval was started in first.
            found = shutil.which(os.path.join(folder, name))
            if found is None or (file := os.path.realpath(found)) in tried:
                continue
            tried.add(file)
            left = ends - time.monotonic()
            if left > 0 and _runs_agents(found, home, env, min(left, PYTHON_TIMEOUT_S)):
                return found
    # Enough for an agent that needs no packages.
    return sys.executable


def _runs_agents(python: str, home: Path, env: dict[str, str], timeout: float) -> bool:
    """Whether it starts, as the one that Windows has for opening its Store doesn't, and isn't too old."""

    def said(*command: str) -> str | None:
        # In a file, as a pipe would be waited for until all that a stopped one had started has ended too.
        with tempfile.TemporaryFile() as out:
            try:
                ran = subprocess.run(
                    command,
                    cwd=home,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=subprocess.DEVNULL,
                    timeout=timeout,
                )
            except (OSError, subprocess.TimeoutExpired):
                return None
            out.seek(0)
            return os.fsdecode(out.read()).strip() if ran.returncode == 0 else None

    if sys.platform == "darwin" and os.path.dirname(os.path.realpath(python)) == "/usr/bin":
        # Without Apple's developer tools, starting it opens a window that offers to install them. This doesn't.
        tools = said("/usr/bin/xcode-select", "-p")
        if not tools or not os.path.exists(os.path.join(tools, "usr/bin/python3")):
            return False
    return said(python, "-I", "-c", f"import sys; print(sys.version_info >= {OLDEST_PYTHON})") == "True"


def nearest_python(home: Path, repo: Path) -> Path | None:
    """The interpreter of the nearest .venv, from a folder up to the top of its repository."""
    for folder in (home, *home.parents):
        if not folder.is_relative_to(repo):
            break
        for path in (folder / ".venv/bin/python", folder / ".venv/Scripts/python.exe"):
            if path.exists():
                return path
    return None


def reported_usage(tokens: dict[str, int] | None) -> ModelUsage | None:
    if tokens is None:
        return None
    read, written = tokens["cache_read"], tokens["cache_write"]
    return ModelUsage(
        input_tokens=tokens["input"] - read - written,
        output_tokens=tokens["output"],
        total_tokens=tokens["input"] + tokens["output"],
        input_tokens_cache_read=read,
        input_tokens_cache_write=written,
    )


class ClaudeCodeAgent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    type: Literal["claude-code"]
    model: str | None = Field(default=None, description="Left out, it is chosen for each run")
    web: bool = Field(default=False, description="Allow web search and fetch")
    about: str | None = Field(default=None, description="What the agent is for, in your own words")

    def connect(self, repo: Path, keep_steps: Callable[[dict], None] | None = None, *, api_key: bool = False) -> Ask:
        """With `keep_steps`, given what the agent does on the way to each answer, as claude_codex.ask gives it."""
        files = claude_files(repo)
        # Such as the scripts of its skills.
        programs = [name for name in files if os.access(repo / name, os.X_OK)]

        async def ask(question: str) -> Answer:
            return await claude_codex.ask(
                question,
                cli="claude",
                model=self.model or claude_codex.AGENT_MODEL,
                files=files,
                programs=programs,
                tools=True,
                web=self.web,
                api_key=api_key,
                keep_steps=keep_steps,
            )

        return ask


Agent = Annotated[PythonAgent | LangGraphAgent | ClaudeCodeAgent, Field(discriminator="type")]


def cant_take_tools(agent: Agent, *, added: bool = False) -> str | None:
    """Why an agent can't be handed an eval's own tools, or None if it can. With `added`, the eval adds more part-way
    through a conversation."""
    if isinstance(agent, ClaudeCodeAgent):
        return "A Claude Code agent can't be given an eval's tools."
    if agent.with_tools is None:
        return NEEDS_WITH_TOOLS.format(name=agent.name)
    if added and isinstance(agent, PythonAgent):
        return (
            "This eval adds tools part-way through a conversation, and a `type: python` agent can't take them, since"
            " its reply function keeps the conversation itself. A LangGraph graph can."
        )
    return None


class AgentsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agents: list[Agent]

    @field_validator("agents", mode="before")
    @classmethod
    def _none_left(cls, agents: object) -> object:
        # `agents:` with nothing under it, as it is once the last one is removed.
        return [] if agents is None else agents

    @field_validator("agents")
    @classmethod
    def _names_differ(cls, agents: list[Agent]) -> list[Agent]:
        names = [a.name for a in agents]
        if repeated := {n for n in names if names.count(n) > 1}:
            raise ValueError(f"more than one agent is called {', '.join(sorted(repeated))}")
        return agents


def claude_paths(repo: Path) -> list[Path]:
    root = repo.resolve()
    paths = [repo / name for name in CLAUDE_FILES]
    for folder in CLAUDE_FOLDERS:
        try:
            if (repo / folder).resolve().is_relative_to(root):
                paths += sorted((repo / folder).rglob("*"))
        except (OSError, RuntimeError):
            # A link that leads to itself.
            continue
    # A link to somewhere outside the repository is not part of the agent.
    return [p for p in paths if os.path.isfile(p) and p.resolve().is_relative_to(root)]


def claude_files(repo: Path) -> dict[str, bytes]:
    return {p.relative_to(repo).as_posix(): p.read_bytes() for p in claude_paths(repo)}


def load_agents(repo: Path) -> list[Agent]:
    path = repo / AGENTS_FILE
    if not path.exists():
        raise AgentError(f"No {AGENTS_FILE} in {repo.resolve()}. `gg-eval find` looks for agents to put in one.")
    if path.is_symlink() and not path.resolve().is_relative_to(repo.resolve()):
        raise AgentError(f"{AGENTS_FILE} is a link to a file outside the repository, so gg-eval won't read it.")
    if not path.is_file():
        # Reading something else, such as a pipe, could wait forever.
        raise AgentError(f"{AGENTS_FILE} isn't a file.")
    try:
        return parse_agents(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        raise AgentError(f"{AGENTS_FILE} isn't text in UTF-8.") from None
    except OSError as err:
        raise AgentError(f"Can't read {AGENTS_FILE}: {err.strerror}") from None


def parse_agents(text: str) -> list[Agent]:
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise AgentError(f"{AGENTS_FILE} isn't valid YAML: {err}") from None
    except (ValueError, RecursionError):
        # A date that doesn't exist, or lists inside lists too deep to read.
        raise AgentError(f"{AGENTS_FILE} isn't valid YAML.") from None
    agents = AgentsFile.model_validate(loaded).agents
    for agent in agents:
        if isinstance(agent, ClaudeCodeAgent) and agent.model is not None and not agent.model.strip():
            raise AgentError(
                f"{agent.name} has an empty model in {AGENTS_FILE}. Name one, such as opus, or take the line out to"
                " choose it for each run."
            )
    return agents


def load_agent(repo: Path, name: str) -> Agent:
    agents = load_agents(repo)
    for agent in agents:
        if agent.name == name:
            return agent
    raise AgentError(f"No agent called {name} in {AGENTS_FILE}. It has: {', '.join(a.name for a in agents) or 'none'}.")
