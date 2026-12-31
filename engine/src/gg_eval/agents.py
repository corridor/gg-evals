"""The agents listed in a repository's gg-eval.yaml, and how each kind is asked a question."""

import errno
import json
import math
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
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self, get_args

import anyio
import yaml
from anyio.abc import ByteReceiveStream, ByteSendStream, Process
from dotenv import dotenv_values
from inspect_ai.model import ModelUsage
from inspect_ai.util import _subprocess as inspects
from inspect_ai.util import concurrency
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator, model_validator

from gg_eval import asking, claude_codex, models, own_keys
from gg_eval.asking import QUESTION, AskError
from gg_eval.claude_codex import Answer
from gg_eval.failures import end_of, last_error, plain_lines
from gg_eval.started import Started, start

if TYPE_CHECKING:
    from gg_eval.other_model import OtherModel

AGENTS_FILE = "gg-eval.yaml"
LANGGRAPH_FILE = "langgraph.json"
MOST_LANGGRAPH_BYTES = 1_000_000
RUNNER = Path(__file__).with_name("python_runner.py")
# What the runner needs.
OLDEST_PYTHON = (3, 9)
PYTHON_TIMEOUT_S = 10
PYTHONS_TIMEOUT_S = 20
TASK_TIMEOUT_S = 600
WINDOWS_TOO_LONG = 206
ANSWER_PATH = r"^[^.\s]+(\.[^.\s]+)*$"
# The end of what an agent printed, for an error.
MOST_ERROR_CHARS = 2000
# The start of a reply that has no answer in it.
MOST_REPLY_CHARS = 1000
# Environment variables whose values aren't to be written or shown, from an agent's own error text.
SECRET_NAME = re.compile("KEY|TOKEN|SECRET|PASS|PWD|CREDENTIAL|AUTH|DSN")
# Stops at the next /, : or @, so a long word is gone over once.
USER_OF_ADDRESS = re.compile(r"://[^\s/:@]*:")
# The most of an agent's error text that is looked through for passwords in addresses. The rest is never shown.
MOST_REDACTED_CHARS = 200_000
NEEDS_WITH_TOOLS = "{name} needs `with_tools` in " + AGENTS_FILE + ": a function that builds it with an eval's tools."

# The parts of a Claude Code setup that shape its answers. Settings are left out because they can hold hooks, which
# would run on every task.
CLAUDE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md")
CLAUDE_FOLDERS = (".claude/agents", ".claude/commands", ".claude/rules", ".claude/skills")

Ask = Callable[[str], Awaitable[Answer]]


class AgentError(Exception):
    pass


def _folder_inside(folder: str) -> str:
    folder = posixpath.normpath(PurePath(folder).as_posix())
    if folder.split("/")[0] in ("", "..") or PurePath(folder).is_absolute():
        raise ValueError("must be a folder inside the repository")
    return folder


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
        return _folder_inside(folder)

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

    def connect(self, repo: Path, still: Callable[[], None] = lambda: None, other: "OtherModel | None" = None) -> Ask:
        """`still` is as in Launch. With `other`, on that model and not its own."""
        return ask_launched(self.name, self.launch(repo, still, other), other)

    def launch(self, repo: Path, still: Callable[[], None], other: "OtherModel | None" = None) -> "Launch":
        """How to start the agent for one question. See python_runner.py."""
        return _launch(self, repo, still, other, "python", self.entry)

    def with_tools_launch(self, repo: Path, still: Callable[[], None], other: "OtherModel | None" = None) -> "Launch":
        """How to start the agent for a conversation with an eval's tools. See python_runner.py."""
        if self.with_tools is None:
            raise AgentError(NEEDS_WITH_TOOLS.format(name=self.name))
        return _launch(self, repo, still, other, "python-tools", self.with_tools)


class LangGraphEntry(BaseModel):
    path: str


class LangGraphFile(BaseModel):
    """The parts of langgraph.json that decide how a graph is loaded. Read by `langgraph_file`."""

    # `env` can hold keys.
    model_config = ConfigDict(hide_input_in_errors=True)

    graphs: dict[str, str | LangGraphEntry] = Field(
        default={},
        description="each graph's name with path/to/file.py:variable, or with an object that has that as `path`",
    )
    dependencies: list[str] = Field(default=[], description="a list of folders and packages")
    env: dict[str, str] | str = Field(
        default={}, description="the path of a .env file, or each variable's name with its value as text"
    )

    def entry(self, name: str) -> str:
        graph = self.graphs[name]
        return graph if isinstance(graph, str) else graph.path


def langgraph_file(path: Path, shown: str = LANGGRAPH_FILE) -> LangGraphFile:
    """Fails with what is wrong, never with what is in the file. Raises OSError where the system won't read it."""
    if not path.is_file():
        # Reading something else, such as a pipe, could wait forever.
        raise AgentError(f"Can't read {shown}: it isn't a file.")
    with path.open("rb") as file:
        text = file.read(MOST_LANGGRAPH_BYTES + 1)
    if len(text) > MOST_LANGGRAPH_BYTES:
        raise AgentError(f"Can't read {shown}: it is over {MOST_LANGGRAPH_BYTES // 1_000_000} MB.")
    try:
        return LangGraphFile.model_validate_json(text)
    except ValidationError as err:
        [first, *_] = errors = err.errors()
        if first["type"] == "json_invalid":
            wrong = f"it isn't valid JSON ({first['ctx']['error']})."
        elif not first["loc"]:
            wrong = "it has to be an object with `graphs` in it."
        else:
            fields = dict.fromkeys(str(error["loc"][0]) for error in errors)
            wrong = " ".join(f"`{f}` has to be {LangGraphFile.model_fields[f].description}." for f in fields)
        raise AgentError(f"Can't read {shown}: {wrong}") from None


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

    def connect(self, repo: Path, still: Callable[[], None] = lambda: None, other: "OtherModel | None" = None) -> Ask:
        """`still` is as in Launch. With `other`, on that model and not its own."""
        return ask_launched(self.name, self.launch(repo, still, other), other)

    def launch(self, repo: Path, still: Callable[[], None], other: "OtherModel | None" = None) -> "Launch":
        """How to start the agent for one question. See python_runner.py."""
        entry, folders, env = self._from_langgraph_file(repo)
        return _launch(self, repo, still, other, "langgraph", entry, folders=folders, env=env)

    def with_tools_launch(self, repo: Path, still: Callable[[], None], other: "OtherModel | None" = None) -> "Launch":
        """How to start the agent for a conversation with an eval's tools. See python_runner.py."""
        if self.with_tools is None:
            raise AgentError(NEEDS_WITH_TOOLS.format(name=self.name))
        # The graph's own folders and variables from langgraph.json, which the code that builds it needs too.
        _, folders, env = self._from_langgraph_file(repo)
        return _launch(self, repo, still, other, "langgraph-tools", self.with_tools, folders=folders, env=env)

    def _from_langgraph_file(self, repo: Path) -> tuple[str, list[str], dict[str, str] | None]:
        """Where the graph is, and the folders to import from and the variables it gets, as `langgraph dev` has them."""
        if ":" in self.graph:
            return self.graph, [], None
        home = repo / self.folder
        path = home / LANGGRAPH_FILE
        if not path.is_file():
            raise AgentError(f"{self.name} needs a {LANGGRAPH_FILE}, or `graph` set to path/to/file.py:variable.")
        config = langgraph_file(path, PurePath(self.folder, LANGGRAPH_FILE).as_posix())
        if self.graph not in config.graphs:
            names = ", ".join(filter(_can_be_shown, config.graphs)) or "none"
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
    """How to start an agent: python_runner.py in its own interpreter, or its command. In its own folder, with its own
    variables."""

    command: list[str]
    folder: Path
    env: dict[str, str] | None = field(repr=False)
    """Variables to add to the user's own."""
    new_file: tuple[str, str] | None = None
    """The path and text of a Python file that the agent needs and that isn't saved. It's loaded as if it were there."""
    given: Callable[[dict[str, str]], dict[str, str]] = dict
    """What the agent gets in place of all of those, when it is put on another model."""
    still: Callable[[], None] = lambda: None
    """Called right before each start, to fail if this is no longer what the user agreed to. See agreed.py."""

    def environment(self) -> dict[str, str]:
        return self.given(own_keys.for_agents() | (self.env or {}))

    def there(self) -> dict[str, Any]:
        """The folder and variables to start a program with. All that is started for an agent takes them from here,
        the search for its Python too, so that nothing goes past `still`."""
        self.still()
        return {"cwd": self.folder, "env": self.environment()}


def _launch(
    agent: PythonAgent | LangGraphAgent,
    repo: Path,
    still: Callable[[], None],
    other: "OtherModel | None",
    kind: str,
    entry: str,
    *,
    folders: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> Launch:
    home = home_of(agent, repo)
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
    launch = Launch([], home, env, given=other.without_keys if other else dict, still=still)
    return replace(launch, command=[_interpreter(agent, repo, launch), str(RUNNER), kind, entry, *folders])


def home_of(agent: "PythonAgent | LangGraphAgent | CommandAgent", repo: Path) -> Path:
    home = repo / agent.folder
    if not home.is_dir():
        raise AgentError(f"{agent.name} is set to run in {agent.folder}, which isn't a folder in {repo}.")
    return home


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


def redact_part(text: str, env: Mapping[str, str] | None = None, *, start: bool = False) -> str:
    """The end of a text of any length, or its start, redacted. Cut any shorter only after this: half of a secret isn't
    known for one."""
    text = own_keys.without_secrets(text.strip(), lambda name: SECRET_NAME.search(name.upper()), env or {})
    if len(text) <= MOST_REDACTED_CHARS:
        return redact(text, env)
    # The cut can be inside an address, with its password on this side of it and what tells that it is one on the other.
    if start:
        text = text[:MOST_REDACTED_CHARS]
        word = len(text) if text[-1].isspace() else len(text) - len(text.rsplit(None, 1)[-1])
        user = USER_OF_ADDRESS.search(text, word)
        text = text[: user.end()] if user else text
    else:
        text = text[-MOST_REDACTED_CHARS:]
        password = re.match(r"\S*@", text)
        text = text[password.end() :] if password else text
    return redact(text, env)


def for_an_error(text: str, env: Mapping[str, str] | None) -> str:
    """The end of what an agent wrote, fit to go in an error."""
    if "\r\n" in text:
        # First as it is, and then as it was before Windows printed each \n as \r\n, for a secret of several lines.
        text = own_keys.without_secrets(text, lambda name: SECRET_NAME.search(name.upper()), env or {})
        text = text.replace("\r\n", "\n")
    text = plain_lines(own_keys.without_secrets(text.strip(), lambda name: SECRET_NAME.search(name.upper()), env or {}))
    error = last_error(text)
    if error and len(error) > MOST_ERROR_CHARS:
        # Its start says what went wrong, and can be further from the end than redact_part looks.
        indent = error[: len(error) - len(error.lstrip())]
        return end_of(indent + redact_part(error, env, start=True), MOST_ERROR_CHARS)
    return end_of(redact_part(text, env), MOST_ERROR_CHARS)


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


def _asks(told: Callable[[str], Awaitable[Answer | AgentError]]) -> Ask:
    """Raises the error that `told` gives back. With INSPECT_TRACEBACK_LOCALS=1, the log has the variables of each
    function that an error goes through, and those of `told` can have a key in them."""

    async def ask(question: str) -> Answer:
        answer = await told(question)
        if isinstance(answer, AgentError):
            raise answer
        return answer

    return ask


def ask_launched(name: str, launch: Launch, other: "OtherModel | None" = None) -> Ask:
    if other:
        return other.ask(launch, partial(ask_launched, name))

    async def told(question: str) -> Answer | AgentError:
        asked = {"question": question, "new_file": launch.new_file} if launch.new_file else question
        try:
            async with concurrency("agents", inspects.default_max_subprocesses()):
                with anyio.fail_after(TASK_TIMEOUT_S):
                    ended = await _run(launch, json.dumps(asked))
        except TimeoutError:
            return _too_long(name)
        except OSError as err:
            return AgentError(f"{name} couldn't start: {redact(str(err), launch.env)}")
        if ended.code != 0:
            return AgentError(f"{name} failed:\n{for_an_error(ended.printed, launch.env)}")
        try:
            answer = json.loads(own_keys.without_models_keys(ended.said, launch.env))
            return Answer(answer["text"], reported_usage(answer["usage"]), models=answer["models"])
        except (ValueError, KeyError, TypeError, RecursionError):
            return _failed(name, "It ended without an answer that gg-eval can read", ended.said, launch.env)

    return _asks(told)


@dataclass(frozen=True)
class _Ended:
    """How an agent ended, and what it wrote to stdout and stderr."""

    code: int
    said: str = field(repr=False)
    printed: str = field(repr=False)
    wrote_too_much: bool = False


class _Heard:
    """What came from one stream so far. In an object, which a log of the variables doesn't look into."""

    __slots__ = ("bytes", "too_much")

    def __init__(self) -> None:
        self.bytes, self.too_much = bytearray(), False


async def _run(launch: Launch, question: str, *, most: float = math.inf) -> _Ended:
    """Starts an agent and waits for its end. It is stopped, with all that it started, when time runs out or it writes
    more than `most` bytes to either stream.

    Not by Inspect's `subprocess`, which adds all of gg-eval's environment to what it is given, own_keys.py's included.
    """
    started = await start(launch.command, **launch.there())
    process = started.process
    assert process.stdin and process.stdout and process.stderr
    said, printed = _Heard(), _Heard()
    try:
        async with anyio.create_task_group() as talk:
            talk.start_soon(_read, process.stdout, said, most, talk.cancel_scope)
            talk.start_soon(_read, process.stderr, printed, most, talk.cancel_scope)
            talk.start_soon(_give, process.stdin, question.encode(errors="replace"))
        too_much = said.too_much or printed.too_much
        if too_much:
            await _stop(started)
        # It has none if it couldn't be stopped in time.
        code = -1 if too_much and process.returncode is None else await process.wait()
        texts = (heard.bytes.decode(errors="replace") for heard in (said, printed))
        return _Ended(code, *texts, wrote_too_much=too_much)
    except anyio.get_cancelled_exc_class():
        await _stop(started)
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
            # What it left running too, or each question could leave one more.
            started.kill()
            started.let_go()


async def _stop(started: Started) -> None:
    """Asks an agent to end, gives it a while to, and ends all that it started.

    Not by Inspect's own way, which then reads its output for as long as anything has that open.
    """
    process = started.process
    with anyio.CancelScope(shield=True):
        started.kill_what_it_started()
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
        with anyio.move_on_after(inspects.SUBPROCESS_SIGTERM_GRACE_SECONDS):
            await _end_of(process)
        started.kill()
        with anyio.move_on_after(inspects.SUBPROCESS_SIGTERM_GRACE_SECONDS):
            await _end_of(process)


async def _end_of(process: Process) -> None:
    # Process.wait() also waits for its output to close in some versions of Python.
    while process.returncode is None:
        await anyio.sleep(0.02)


async def _read(stream: ByteReceiveStream, heard: _Heard, most: float, talk: anyio.CancelScope) -> None:
    async for chunk in stream:
        heard.bytes += chunk
        if len(heard.bytes) > most:
            heard.too_much = True
            return talk.cancel()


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


def _interpreter(agent: PythonAgent | LangGraphAgent, repo: Path, launch: Launch) -> str:
    """`launch` is how the agent is started, but for its command."""
    home, env = repo / agent.folder, launch.environment()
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
            if left > 0 and _runs_agents(found, launch, min(left, PYTHON_TIMEOUT_S)):
                return found
    # Enough for an agent that needs no packages.
    return sys.executable


def _runs_agents(python: str, launch: Launch, timeout: float) -> bool:
    """Whether it starts, as the one that Windows has for opening its Store doesn't, and isn't too old."""

    def said(*command: str) -> str | None:
        # In a file, as a pipe would be waited for until all that a stopped one had started has ended too.
        with tempfile.TemporaryFile() as out:
            try:
                ran = subprocess.run(
                    command,
                    **launch.there(),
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


class CommandAgent(BaseModel):
    """A program in any language, started once for each question."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    type: Literal["command"]
    command: list[str] = Field(
        description="The program and its arguments, which no shell reads. The question comes on standard input, or in"
        f" the place of {QUESTION} in an argument"
    )
    answer: str | None = Field(
        default=None,
        pattern=ANSWER_PATH,
        description="Where the answer is in the JSON that it prints, such as result.text. Without it, all it prints is"
        " the answer",
    )
    folder: str = Field(default=".", description="Where in the repository the command runs")
    about: str | None = Field(default=None, description="What the agent is for, in your own words")

    @field_validator("command")
    @classmethod
    def _question_stays_a_question(cls, command: list[str]) -> list[str]:
        if problem := asking.command_problem(command):
            raise ValueError(problem)
        return command

    @field_validator("folder")
    @classmethod
    def _inside_the_repository(cls, folder: str) -> str:
        return _folder_inside(folder)

    def connect(self, repo: Path, home: Path | None = None, still: Callable[[], None] | None = None) -> Ask:
        """`home` is what `runs_in` gave before, when the user agreed to that, and `still` as in Launch."""
        launch = self._launch(repo, home or self.runs_in(repo))
        if still:
            launch = replace(launch, still=still)

        async def told(question: str) -> Answer | AgentError:
            try:
                arguments, given = asking.with_question(launch.command, question)
                async with concurrency("agents", inspects.default_max_subprocesses()):
                    with anyio.fail_after(TASK_TIMEOUT_S):
                        ended = await _run(replace(launch, command=arguments), given, most=asking.MOST_REPLY_BYTES)
                if ended.wrote_too_much:
                    most = asking.MOST_REPLY_BYTES // 1_000_000
                    return AgentError(f"{self.name} printed more than {most} MB, so gg-eval stopped it.")
                if ended.code != 0:
                    ending = for_an_error(ended.printed.strip() or ended.said, None)
                    return AgentError(f"{self.name} failed. It ended with exit code {ended.code}:\n{ending}")
                text = asking.pick(ended.said, self.answer) if self.answer else ended.said.strip()
            except AskError as err:
                return _failed(self.name, str(err), err.said)
            except TimeoutError:
                return _too_long(self.name)
            except OSError as err:
                too_long = err.errno == errno.E2BIG or getattr(err, "winerror", None) == WINDOWS_TOO_LONG
                if too_long:
                    return AgentError(
                        f"{self.name} failed. The question is too long for an argument. Leave out {QUESTION}."
                    )
                return AgentError(f"{self.name} couldn't start {self.command[0]}: {err.strerror}")
            return Answer(own_keys.without_models_keys(text, None))

        return _asks(told)

    def runs_in(self, repo: Path) -> Path:
        """Where it really runs, as its folder can be a link. Fails unless what it starts there can be asked. A link can
        change, so what is agreed to and what is started have to come from one call."""
        home = home_of(self, repo).resolve()
        if not _leads_inside(home, repo):
            raise AgentError(f"{self.name} is set to run in {self.folder}, which leads out of the repository.")

        def is_own_file(part: str) -> bool:
            try:
                return (home / part).is_file() and _leads_inside(home / part, repo)
            except OSError:
                return False

        if problem := asking.command_problem(self.command, is_own_file):
            raise AgentError(f"The command of {self.name} {problem}.")
        return home

    def _launch(self, repo: Path, home: Path) -> Launch:
        _forget_own_environment()
        # On Windows, Python would write and read in the system's own encoding.
        env = {} if "PYTHONIOENCODING" in os.environ else {"PYTHONIOENCODING": "utf-8"}
        path = _users_path(repo)
        if path is not None:
            env["PATH"] = path
        program, *arguments = self.command
        # Python looks for one with a folder in its path in different places on each system.
        found = shutil.which(str(home / program) if os.path.dirname(program) else program, path=path)
        if found is None:
            raise AgentError(f"{self.name} starts {program}, which isn't a program that this computer can start.")
        if found.lower().endswith((".cmd", ".bat")) and any(QUESTION in part for part in arguments):
            raise AgentError(
                f"{self.name} starts {Path(found).name}, which Windows runs in a shell, where a question could be"
                f" run as code. Leave {QUESTION} out of `command`, and the question comes on standard input."
            )
        return Launch([found, *arguments], home, env)


class HttpAgent(BaseModel):
    """An agent that answers at a web address."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    type: Literal["http"]
    url: str = Field(description="Its web address, with https unless it is on this computer")
    model: str | None = Field(default=None, description="The model to ask for, at an address that works like OpenAI's")
    body: dict[str, JsonValue] | None = Field(
        default=None,
        description=f"The JSON to send, with {QUESTION} in it. Without it, it is asked as OpenAI's chat API is",
    )
    answer: str | None = Field(
        default=None,
        pattern=ANSWER_PATH,
        description="Where the answer is in the JSON that comes back, such as output.0.text",
    )
    headers: dict[str, str] = Field(
        default={}, description="Headers to send, with a key only as the name of its variable: `Bearer {MY_API_KEY}`"
    )
    about: str | None = Field(default=None, description="What the agent is for, in your own words")

    @field_validator("url")
    @classmethod
    def _can_be_asked(cls, url: str) -> str:
        if problem := asking.address_problem(url):
            raise ValueError(problem.rstrip("."))
        return url

    @field_validator("headers")
    @classmethod
    def _has_no_key(cls, headers: dict[str, str]) -> dict[str, str]:
        for name, value in headers.items():
            if problem := asking.header_problem(name, value):
                raise ValueError(problem)
        return headers

    @model_validator(mode="after")
    def _has_a_place_for_both(self) -> Self:
        if self.body is None:
            if "body" in self.model_fields_set:
                # Rather than ask it another way than the file seems to say.
                raise ValueError("`body` is empty. Leave it out for an address that works like OpenAI's")
            return self
        if not asking.has_question(self.body):
            raise ValueError(f"`body` needs {QUESTION} in one of its texts")
        if self.answer is None:
            raise ValueError("`body` needs `answer` beside it: where the answer is in the JSON that comes back")
        if self.model is not None:
            raise ValueError("`model` goes inside `body` when there is one")
        return self

    @property
    def address(self) -> str:
        """Where it is asked."""
        if self.body is not None:
            return self.url
        return f"{self.url.rstrip('/').removesuffix(asking.CHAT)}{asking.CHAT}"

    @property
    def variables(self) -> list[str]:
        """The environment variables that are sent there."""
        return sorted({name for value in self.headers.values() for name in asking.VARIABLE.findall(value)})

    @property
    def is_here(self) -> bool:
        return models.is_here(self.url)

    def connect(self, repo: Path) -> Ask:
        # Now, so that a run that can't work doesn't start.
        self._headers()
        path = self.answer or asking.CHAT_ANSWER

        async def told(question: str) -> Answer | AgentError:
            try:
                with anyio.fail_after(TASK_TIMEOUT_S):
                    said = await self._post(question)
                text = asking.pick(said, path)
            except AskError as err:
                instead = None if err.said is None else self._without_keys(err.said)
                return _failed(self.name, self._without_keys(str(err)), instead)
            except TimeoutError:
                return _too_long(self.name)
            return Answer(own_keys.without_models_keys(self._without_keys(text), None))

        return _asks(told)

    async def _post(self, question: str) -> str:
        body = self.body
        if body is None:
            named = {"model": self.model} if self.model else {}
            body = {**named, "messages": [{"role": "user", "content": QUESTION}]}
        return await asking.post(self.address, self._headers(), asking.in_body(body, question))

    def _headers(self) -> dict[str, str]:
        # What the user has set, and never a key that is for gg-eval's own models.
        env = own_keys.for_agents()
        for name in self.variables:
            value = env.get(name, "").strip()
            if not value:
                raise AgentError(f"{self.name} sends {name} in a header, and it isn't set in your environment.")
            if not (value.isascii() and value.isprintable()):
                raise AgentError(f"{self.name} sends {name} in a header, which has a character that no header can.")
            if len(value) < own_keys.SHORTEST_SECRET:
                raise AgentError(
                    f"{self.name} sends {name} in a header, and its value has fewer than {own_keys.SHORTEST_SECRET}"
                    " characters. gg-eval couldn't take a key that short out of answers without changing other text."
                    " Use a longer key, or, if it isn't one, write it in `headers` itself."
                )
        return {
            name: asking.VARIABLE.sub(lambda variable: env[variable[1]].strip(), value)
            for name, value in self.headers.items()
        }

    def _without_keys(self, text: str) -> str:
        """What came back, without what was sent in the headers, whatever its variable is called."""
        return own_keys.without_secrets(text, lambda name: name in self.variables)


def _failed(name: str, why: str, said: str | None, env: Mapping[str, str] | None = None) -> AgentError:
    shown = f"{name} failed. {redact(why, env)}"
    if said is None:
        return AgentError(shown)
    said = redact_part(said, env, start=True) or "nothing"
    return AgentError(f"{shown}: {said if len(said) <= MOST_REPLY_CHARS else f'{said[:MOST_REPLY_CHARS]}...'}")


def _too_long(name: str) -> AgentError:
    return AgentError(f"{name} took longer than {TASK_TIMEOUT_S} seconds to answer.")


Agent = Annotated[
    PythonAgent | LangGraphAgent | ClaudeCodeAgent | CommandAgent | HttpAgent, Field(discriminator="type")
]


def cant_take_tools(agent: Agent, *, added: bool = False) -> str | None:
    """Why an agent can't be handed an eval's own tools, or None if it can. With `added`, the eval adds more part-way
    through a conversation."""
    if isinstance(agent, ClaudeCodeAgent):
        return "A Claude Code agent can't be given an eval's tools."
    if isinstance(agent, CommandAgent | HttpAgent):
        what = "command" if isinstance(agent, CommandAgent) else "web address"
        return f"{agent.name} is a {what}, which can't be given them. A LangGraph or Python agent can."
    if agent.with_tools is None:
        return NEEDS_WITH_TOOLS.format(name=agent.name)
    if added and isinstance(agent, PythonAgent):
        return (
            "This eval adds tools part-way through a conversation, and a `type: python` agent can't take them, since"
            " its reply function keeps the conversation itself. A LangGraph graph can."
        )
    return None


class AgentsFile(BaseModel):
    # An error doesn't repeat what is in the file, which can be a key that someone put there.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    agents: list[Agent]

    @field_validator("agents", mode="before")
    @classmethod
    def _none_left(cls, agents: object) -> object:
        # `agents:` with nothing under it, as it is once the last one is removed.
        if agents is None:
            return []
        if not isinstance(agents, list):
            # Pydantic would also take a set.
            raise ValueError("`agents` has to be a list, with each agent as `- name: my-agent` and its other fields")
        return agents

    @field_validator("agents")
    @classmethod
    def _names_differ(cls, agents: list[Agent]) -> list[Agent]:
        names = [a.name for a in agents]
        if repeated := sorted({n for n in names if names.count(n) > 1}):
            shown = [name for name in repeated if _can_be_shown(name)]
            wrong = [f"more than one agent is called {', '.join(shown)}"] if shown else []
            for hidden in (name for name in repeated if name not in shown):
                places = " and ".join(str(n) for n, name in enumerate(names, 1) if name == hidden)
                wrong.append(f"agents {places} in the list have the same name")
            raise ValueError(", and ".join(wrong))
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
        # Without the lines that it shows, or the name of an alias or a tag: a key can be in either.
        mark, problem = getattr(err, "problem_mark", None), getattr(err, "problem", None) or ""
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        why = f": {problem}" if where and problem and not re.search("alias|anchor|tag", problem) else ""
        raise AgentError(f"{AGENTS_FILE} isn't valid YAML{where}{why}.") from None
    except (ValueError, RecursionError):
        # A date that doesn't exist, or lists inside lists too deep to read.
        raise AgentError(f"{AGENTS_FILE} isn't valid YAML.") from None
    try:
        agents = AgentsFile.model_validate(loaded).agents
    except ValidationError as err:
        # Each line says where, so equal ones are of one mistake.
        wrong = "\n".join(f"  {line}" for line in dict.fromkeys(_mistake(e, loaded) for e in err.errors()))
        raise AgentError(f"{AGENTS_FILE} has something to put right:\n\n{wrong}") from None
    for agent in agents:
        if isinstance(agent, ClaudeCodeAgent) and agent.model is not None and not agent.model.strip():
            raise AgentError(
                f"{agent.name} has an empty model in {AGENTS_FILE}. Name one, such as opus, or take the line out to"
                " choose it for each run."
            )
    return agents


def _can_be_shown(text: Any) -> bool:
    return isinstance(text, str) and bool(text.strip()) and text.isprintable() and not asking.key_problem([text])


def _mistake(error: Mapping[str, Any], loaded: Any) -> str:
    """What to put right in gg-eval.yaml, from one of pydantic's errors. Never with a value, which can be a key."""
    kind, at = error["type"], error["loc"]
    said = str(error["ctx"]["error"]).rstrip(".") if kind == "value_error" else ""
    if len(at) < 2:
        said = said or "the file has to have `agents:` with a list of agents under it, and nothing else"
        return f"{said[:1].upper()}{said[1:]}."
    agents, agent = loaded["agents"], loaded["agents"][at[1]]
    who = f"Agent {at[1] + 1} in the list"
    if not isinstance(agent, dict):
        return f"{who}: has to have fields, such as `name: my-agent`."
    if _can_be_shown(name := agent.get("name")):
        alone = sum(isinstance(one, dict) and one.get("name") == name for one in agents) == 1
        who = name if alone else f"{name} ({who[0].lower()}{who[1:]})"
    kinds = {get_args(one.model_fields["type"].annotation)[0]: one for one in get_args(get_args(Agent)[0])}
    if len(at) == 2:
        return f"{who}: `type` has to be one of {', '.join(kinds)}."
    if len(at) == 3 or (said and at[3] == "headers"):
        # These name the field themselves.
        return f"{who}: {said if _can_be_shown(said) else 'one of `headers` has a name that looks like a key'}."
    fields = kinds[at[2]].model_fields
    if at[3] not in fields:
        field = f"`{at[3]}`" if _can_be_shown(str(at[3])) else f"its field {_place_in(agent, at[3])[0]}"
        can = ", ".join(dict.fromkeys(["name", "type", *fields]))
        return f"{who}: {field} isn't a field of a {at[2]} agent. It can have {can}."
    field = f"`{at[3]}`"
    if _can_be_shown(said):
        return f"{who}: {field} {said}."
    if len(at) > 4:
        field = f"{'the name of ' if at[-1] == '[key]' else ''}part {_place_of(at[4:], agent[at[3]])} of {field}"
    what = {
        "string_type": "has to be text",
        "list_type": "has to be a list",
        "dict_type": "has to have names with a value for each",
        "bool_type": "has to be true or false",
        "bool_parsing": "has to be true or false",
        "invalid-json-value": "has to be something that JSON has, so a date goes in quotes",
    }.get(kind)
    if what:
        return f"{who}: {field} {what}."
    about = fields[at[3]].description
    what = "is missing" if kind == "missing" else "isn't written as it has to be"
    return f"{who}: {field} {what}{f' ({about})' if about else ''}."


def _place_of(at: tuple[Any, ...], value: Any) -> str:
    """Where a part of a field is, by numbers: a name in it can be a key."""
    places = []
    # Pydantic puts what it took each part for after it.
    for step in at[::2]:
        place, value = _place_in(value, step) if isinstance(value, dict) else (step + 1, list(value)[step])
        places.append(str(place))
    return ".".join(places)


def _place_in(names: dict[Any, Any], name: str | int) -> tuple[int, Any]:
    """Which one it is, and what it has. Pydantic writes a name that is neither text nor a number as Python would."""
    return next((n, value) for n, (one, value) in enumerate(names.items(), 1) if one == name or repr(one) == name)


def load_agent(repo: Path, name: str) -> Agent:
    agents = load_agents(repo)
    for agent in agents:
        if agent.name == name:
            return agent
    raise AgentError(f"No agent called {name} in {AGENTS_FILE}. It has: {', '.join(a.name for a in agents) or 'none'}.")
