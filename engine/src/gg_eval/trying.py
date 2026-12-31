"""Asks an agent one question the way a run would, so that it's known to work before an eval is run on it.

When it doesn't answer, says why as a run does, and which Python it was run with when that can be the cause.
"""

import os
import re
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import anyio
from packaging.specifiers import InvalidSpecifier, SpecifierSet

from gg_eval import agreed, claude_codex
from gg_eval.agent_key import missing_key
from gg_eval.agents import (
    AGENTS_FILE,
    OLDEST_PYTHON,
    Agent,
    AgentError,
    Ask,
    ClaudeCodeAgent,
    CommandAgent,
    HttpAgent,
    LangGraphAgent,
    Launch,
    PythonAgent,
    ask_launched,
    load_agent,
    nearest_python,
)
from gg_eval.failures import IN_THE_AGENT, MODULE, Failure, _raised, why
from gg_eval.first_tasks import FirstTasks
from gg_eval.propose import ProposalError, shown
from gg_eval.run import put_on, with_model
from gg_eval.run_on import AgentOn

QUESTION = "What can you help with? Answer in one or two sentences."
MOST_ANSWER_CHARS = 20_000
MOST_MODELS = 10
MOST_NAME_CHARS = 200
VERSION_TIMEOUT_S = 10


@dataclass(frozen=True)
class Interpreter:
    """The Python that an agent was run with."""

    path: str
    version: str | None
    """None when it doesn't say."""
    source: Literal["settings", "venv", "path", "gg-eval"]
    """`python` in gg-eval.yaml, the project's .venv, or for a project without one the first on PATH that can run it, or
    else gg-eval's own."""

    def __str__(self) -> str:
        return f"{self.path}, which is Python {self.version}" if self.version else self.path

    def why(self) -> str:
        """How gg-eval came to use it."""
        if self.source == "path":
            return "The project has no .venv, so that is the one on your PATH."
        if self.source == "gg-eval":
            oldest = ".".join(map(str, OLDEST_PYTHON))
            return (
                f"The project has no .venv and no other Python {oldest} or newer was found, so that is gg-eval's own."
            )
        if self.source == "settings":
            return f"That is the one that `python` in {AGENTS_FILE} names."
        return "That is the one in the project's .venv."


@dataclass(frozen=True)
class Tried:
    agent: str
    question: str
    seconds: float
    answer: str | None = None
    cut: bool = False
    """Whether the answer was longer than is kept here."""
    models: tuple[str, ...] = ()
    """The models that answered, when it says every one. A plain Python agent doesn't."""
    failure: Failure | None = None
    """Why it didn't answer, or None when it did."""
    details: str | None = None
    """The end of what it printed, without the secrets in its environment."""
    python: Interpreter | None = None
    """None for an agent that gg-eval doesn't start with one."""

    def as_json(self) -> dict:
        failure = self.failure and {"reason": self.failure.reason, "help": self.failure.help}
        python = self.python and {"path": self.python.path, "version": self.python.version, "from": self.python.source}
        return {
            "agent": self.agent,
            "question": self.question,
            "ok": self.failure is None,
            "answer": self.answer,
            "cut": self.cut,
            "seconds": round(self.seconds, 1),
            "models": list(self.models),
            "failure": failure,
            "details": self.details,
            "python": python,
        }


def try_agent(
    repo: Path,
    name: str,
    question: str = QUESTION,
    *,
    proposal: str | None = None,
    agent_model: str | None = None,
    agent_on: AgentOn | None = None,
    agree: str | None = None,
    agree_folder: bool = False,
    warn: Callable[[dict[str, str | None]], None] | None = None,
) -> Tried:
    """With `proposal`, the id of what Claude Code proposed, an agent in that, without saving anything. `warn` is given
    what `missing_key` says of the agent, before it's asked. `agree` and `agree_folder` are as for a run, and what
    they say is remembered for both."""
    claude_codex.for_agents_of(repo)
    agent, new_file = _proposed(repo, name, proposal) if proposal is not None else (load_agent(repo, name), None)
    agent = with_model(agent, agent_model)
    if agent_on and not isinstance(agent, ClaudeCodeAgent):
        raise AgentError(f"{agent.name} chooses its model in its own code. Leave out --agent-on.")
    other = (
        put_on(agent, agent_model, FirstTasks(agent.name))
        if agent_model and not isinstance(agent, ClaudeCodeAgent)
        else None
    )
    now = agreed.check(agent, repo, agree, agree_folder=agree_folder)
    if isinstance(agent, ClaudeCodeAgent):
        assert agent.model
        on_key = agent_on == "api-key"
        try:
            claude_codex.check("claude", agent.model, repo, tools=True, api_key=on_key)
        except claude_codex.CliError as err:
            return Tried(agent.name, question, 0, failure=why(str(err), agent.name))
        ask = agent.connect(repo, api_key=on_key)
        # It runs on copies of the folder's files, which were read just now.
        now.still()
        return _asked(agent, repo, ask, question)
    if isinstance(agent, CommandAgent | HttpAgent):
        ask = agent.connect(repo, now.home, now.still) if isinstance(agent, CommandAgent) else agent.connect(repo)
        return _asked(agent, repo, ask, question)
    launch = agent.launch(repo, now.still, other)
    # On another model, it needs no key for its own.
    if warn and not other and (missing := missing_key(repo, agent)):
        warn(missing)
    if proposal is not None:
        # Python would keep what it compiled next to the project's own code.
        launch = replace(launch, new_file=new_file, env={**(launch.env or {}), "PYTHONDONTWRITEBYTECODE": "1"})
    tried = _asked(agent, repo, ask_launched(agent.name, launch, other), question, _interpreter(agent, repo, launch))
    # The answer has no model's name then, as the agent was told that its own answered.
    return replace(tried, models=(other.name,)) if other and tried.answer is not None else tried


def _proposed(repo: Path, name: str, id_: str) -> tuple[Agent, tuple[str, str] | None]:
    proposal = shown(repo, id_)
    agent = next((a for a in proposal.agents if a.name == name), None)
    if agent is None:
        raise ProposalError(f"No agent called {name} was proposed.")
    file = (str(repo / proposal.new_name), proposal.new_file) if proposal.new_file is not None else None
    return agent, file


def _asked(agent: Agent, repo: Path, ask: Ask, question: str, python: Interpreter | None = None) -> Tried:
    began = time.monotonic()
    error, answer = "", None
    try:
        answer = anyio.run(ask, question)
    except agreed.Replaced:
        raise
    except (AgentError, claude_codex.CliError) as err:
        error = str(err)
    except (OSError, ValueError, KeyError) as err:
        error = f"{type(err).__name__}: {err}"
    seconds = time.monotonic() - began
    if answer is None:
        failure = _why(error, agent, repo, python)
        if isinstance(agent, CommandAgent | HttpAgent):
            # Whole, as for a run: an address can answer on the line that is gg-eval's own.
            details = error if error != failure.reason else None
        else:
            # Its first line is gg-eval's own.
            details = error.partition("\n")[2] or None
        return Tried(agent.name, question, seconds, failure=failure, details=details, python=python)
    # What it was run with can be anyone's, so the names it gives are kept short and plain.
    named = [answer.ran_on] if answer.ran_on else answer.models or []
    models = tuple(m[:MOST_NAME_CHARS] for m in named if m.isprintable())[:MOST_MODELS]
    if not answer.text.strip():
        failure = Failure("Your agent ran, and its answer was empty.", IN_THE_AGENT)
        return Tried(agent.name, question, seconds, models=models, failure=failure, python=python)
    cut = len(answer.text) > MOST_ANSWER_CHARS
    return Tried(agent.name, question, seconds, answer.text[:MOST_ANSWER_CHARS], cut, models, python=python)


def _interpreter(agent: PythonAgent | LangGraphAgent, repo: Path, launch: Launch) -> Interpreter:
    path = launch.command[0]
    environment = launch.environment()
    version = None
    with suppress(OSError, subprocess.SubprocessError):
        said = subprocess.run(
            [path, "-I", "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
            capture_output=True,
            text=True,
            timeout=VERSION_TIMEOUT_S,
            # As the agent is run: pyenv and others choose a Python by the folder it's started in.
            **launch.there(),
        ).stdout.strip()
        version = said if re.fullmatch(r"\d+\.\d+\.\d+", said) else None
    if agent.python:
        return Interpreter(path, version, "settings")
    if nearest_python(repo / agent.folder, repo):
        return Interpreter(path, version, "venv")
    # gg-eval can itself run on the Python that is on the user's PATH.
    on_path = os.path.dirname(path) in environment.get("PATH", os.defpath).split(os.pathsep)
    return Interpreter(path, version, "gg-eval" if path == sys.executable and not on_path else "path")


# What newer versions of Python have and older ones fail on in these words.
TOO_OLD = re.compile(
    r"^(?:SyntaxError|IndentationError)\b|unsupported operand type\(s\) for \|: "
    r"|cannot import name '\w+' from '(?:typing|enum|asyncio|datetime|collections\.abc|types)'",
    re.MULTILINE,
)


def _why(error: str, agent: Agent, repo: Path, python: Interpreter | None) -> Failure:
    failure = why(error, agent.name)
    if python is None:
        return failure
    assert isinstance(agent, PythonAgent | LangGraphAgent)
    found = _raised(error)
    raised = error[found[1] :] if found else error
    module = MODULE.search(raised) if failure.python else None
    too_old = bool(TOO_OLD.search(raised)) or (module and module[1].partition(".")[0] in sys.stdlib_module_names)
    if not (failure.python or too_old):
        return failure
    used = f"gg-eval ran it with {python}. {python.why()}"
    asked = _asked_for(repo / agent.folder, repo)
    if python.version and asked and not asked.contains(python.version, prereleases=True):
        help_ = f"{used} Make a .venv with one that it asks for, or set `python` in {AGENTS_FILE} to one."
        return Failure(f"Your agent's project asks for Python {asked}.", help_)
    if too_old:
        help_ = f"{used} Its code may need a newer one. Make a .venv with that, or set `python` in {AGENTS_FILE} to it."
        return Failure(failure.reason, help_)
    return Failure(failure.reason, f"{failure.help} {used}")


def _above(home: Path, repo: Path) -> Iterator[Path]:
    for folder in (home, *home.parents):
        if not folder.is_relative_to(repo):
            return
        yield folder
        yield folder / "src"


def _asked_for(home: Path, repo: Path) -> SpecifierSet | None:
    """The versions of Python that the project says it runs on."""
    for folder in _above(home, repo):
        with suppress(OSError, ValueError, KeyError, TypeError, AttributeError, InvalidSpecifier):
            return SpecifierSet(
                tomllib.loads((folder / "pyproject.toml").read_text("utf-8"))["project"]["requires-python"]
            )
    return None
