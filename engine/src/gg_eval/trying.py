"""Asks an agent one question the way a run would, so that it's known to work before an eval is run on it.

When it doesn't answer, says why in words for someone who may not write code, as far as its error shows that.
"""

import re
import subprocess
import sys
import time
import tomllib
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import anyio
from packaging.specifiers import InvalidSpecifier, SpecifierSet

from gg_eval import claude_codex, own_keys
from gg_eval.agents import (
    AGENTS_FILE,
    TASK_TIMEOUT_S,
    Agent,
    AgentError,
    Ask,
    ClaudeCodeAgent,
    LangGraphAgent,
    Launch,
    PythonAgent,
    ask_launched,
    load_agent,
    nearest_python,
)
from gg_eval.dotenv_keys import with_reason
from gg_eval.propose import ProposalError, shown
from gg_eval.run_on import AgentOn

QUESTION = "What can you help with? Answer in one or two sentences."
MOST_ANSWER_CHARS = 20_000
MOST_MODELS = 10
MOST_NAME_CHARS = 200
VERSION_TIMEOUT_S = 10

Reason = Literal["package", "python", "key", "refused_key", "model", "timeout", "empty", "other"]


@dataclass(frozen=True)
class Interpreter:
    """The Python that an agent was run with."""

    path: str
    version: str | None
    """None when it doesn't say."""
    source: Literal["settings", "venv", "path"]
    """`python` in gg-eval.yaml, the project's .venv, or the python3 on PATH, for a project without one."""

    def __str__(self) -> str:
        return f"{self.path}, which is Python {self.version}" if self.version else self.path

    def why(self) -> str:
        """How gg-eval came to use it, and what to do about that."""
        if self.source == "path":
            return (
                f"The project has no .venv, so gg-eval used the one on your PATH. Make a .venv in the project with what"
                f" it needs in it, or set `python` in {AGENTS_FILE} to a Python that has that."
            )
        if self.source == "settings":
            return f"It's the one that `python` in {AGENTS_FILE} names."
        return "It's the one in the project's .venv."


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
    reason: Reason | None = None
    """What kind of failure it was, or None when it answered."""
    said: str | None = None
    """Why it didn't answer."""
    details: str | None = None
    """The end of what it printed, without the secrets in its environment."""
    python: Interpreter | None = None
    """None for a Claude Code agent."""

    def as_json(self) -> dict:
        python = self.python and {"path": self.python.path, "version": self.python.version, "from": self.python.source}
        return {
            "agent": self.agent,
            "question": self.question,
            "ok": self.reason is None,
            "answer": self.answer,
            "cut": self.cut,
            "seconds": round(self.seconds, 1),
            "models": list(self.models),
            "reason": self.reason,
            "said": self.said,
            "details": self.details,
            "python": python,
        }


def try_agent(
    repo: Path, name: str, question: str = QUESTION, *, proposal: str | None = None, agent_on: AgentOn | None = None
) -> Tried:
    """With `proposal`, the id of what Claude Code proposed, an agent in that, without saving anything."""
    claude_codex.for_agents_of(repo)
    agent, new_file = _proposed(repo, name, proposal) if proposal is not None else (load_agent(repo, name), None)
    if isinstance(agent, ClaudeCodeAgent):
        on_key = agent_on == "api-key"
        try:
            claude_codex.check("claude", agent.model or claude_codex.AGENT_MODEL, repo, tools=True, api_key=on_key)
        except claude_codex.CliError as err:
            return Tried(agent.name, question, 0, reason="other", said=str(err))
        return _asked(agent, repo, agent.connect(repo, api_key=on_key), question)
    if agent_on:
        raise AgentError(f"{agent.name} chooses its model in its own code. Leave out --agent-on.")
    launch = agent.launch(repo)
    if proposal is not None:
        # Python would keep what it compiled next to the project's own code.
        launch = replace(launch, new_file=new_file, env={**(launch.env or {}), "PYTHONDONTWRITEBYTECODE": "1"})
    return _asked(agent, repo, ask_launched(agent.name, launch), question, _interpreter(agent, repo, launch))


def _proposed(repo: Path, name: str, id_: str) -> tuple[Agent, tuple[str, str] | None]:
    proposal = shown(repo, id_)
    agent = next((a for a in proposal.agents if a.name == name), None)
    if agent is None:
        raise ProposalError(f"No agent called {name} was proposed.")
    file = (str(repo / proposal.new_name), proposal.new_file) if proposal.new_file is not None else None
    return agent, file


def _asked(agent: Agent, repo: Path, ask: Ask, question: str, python: Interpreter | None = None) -> Tried:
    began = time.monotonic()
    error, details, answer = "", None, None
    try:
        answer = anyio.run(ask, question)
    except TimeoutError:
        said = f"It didn't answer in {TASK_TIMEOUT_S // 60} minutes, so gg-eval stopped it."
        return Tried(agent.name, question, time.monotonic() - began, reason="timeout", said=said, python=python)
    except AgentError as err:
        # Its first line is gg-eval's own.
        error = details = str(err).partition("\n")[2] or str(err)
    except claude_codex.CliError as err:
        error = str(err)
    except (OSError, ValueError, KeyError) as err:
        error = f"{type(err).__name__}: {err}"
        if isinstance(err, OSError) and python:
            said = f"gg-eval couldn't start the Python that it's run with, {python}. {python.why()}"
            return Tried(agent.name, question, time.monotonic() - began, reason="python", said=said, python=python)
    seconds = time.monotonic() - began
    if answer is None:
        reason, said = _why(error, agent, repo, python)
        return Tried(agent.name, question, seconds, reason=reason, said=said, details=details, python=python)
    # What it was run with can be anyone's, so the names it gives are kept short and plain.
    named = [answer.ran_on] if answer.ran_on else answer.models or []
    models = tuple(m[:MOST_NAME_CHARS] for m in named if m.isprintable())[:MOST_MODELS]
    if not answer.text.strip():
        said = "It ran, and its answer was empty."
        return Tried(agent.name, question, seconds, models=models, reason="empty", said=said, python=python)
    cut = len(answer.text) > MOST_ANSWER_CHARS
    return Tried(agent.name, question, seconds, answer.text[:MOST_ANSWER_CHARS], cut, models, python=python)


def _interpreter(agent: PythonAgent | LangGraphAgent, repo: Path, launch: Launch) -> Interpreter:
    path = launch.command[0]
    version = None
    with suppress(OSError, subprocess.SubprocessError):
        said = subprocess.run(
            [path, "-I", "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
            capture_output=True,
            text=True,
            timeout=VERSION_TIMEOUT_S,
            # As the agent is run: pyenv and others choose a Python by the folder it's started in.
            cwd=launch.folder,
            env=launch.environment(),
        ).stdout.strip()
        version = said if re.fullmatch(r"\d+\.\d+\.\d+", said) else None
    source = "settings" if agent.python else "venv" if nearest_python(repo / agent.folder, repo) else "path"
    return Interpreter(path, version, source)


# The last line of a traceback that says what went wrong. LangGraph can add lines of its own after it.
RAISED = re.compile(r"^[A-Za-z_][\w.]*(?:: .*)?$", re.MULTILINE)
NO_MODULE = re.compile(r"No module named '([\w.]+)'")
TO_INSTALL = re.compile(r"\bpip install (?:-U |--upgrade )?[\"'`]*([A-Za-z0-9][\w.-]*)")
# What newer versions of Python have and older ones fail on in these words.
TOO_OLD = re.compile(
    r"^(?:SyntaxError|IndentationError)\b|unsupported operand type\(s\) for \|: "
    r"|cannot import name '\w+' from '(?:typing|enum|asyncio|datetime|collections\.abc|types)'",
    re.MULTILINE,
)
MODEL = re.compile(
    r"model_not_found|issue with the selected model|models/\S+ is not found"
    r"|\bmodel\b[^\n]{0,120}\b(?:does not exist|doesn't exist|not found|not_found)"
    r"|not_found_error[^\n]{0,80}\bmodel\b",
    re.IGNORECASE,
)
MODEL_NAME = re.compile(r"\bmodels?(?:: |[ /])[\"'`]*([A-Za-z0-9][\w./:-]*\d[\w./:-]*)")
SETTING = re.compile(r"^KeyError: '([A-Z][A-Z0-9_]+)'", re.MULTILINE)
NO_KEY = re.compile(
    r"api[_ ]?key[^\n]{0,120}(?:must be set|is required|required for|missing|not set|isn't set|not found)"
    r"|(?:missing|did not find|didn't provide|no) (?:an? )?(?:\w+_)?(?:api[_ ]key|key inputs|credentials)"
    r"|could not resolve authentication method|default credentials were not found",
    re.IGNORECASE,
)
KEY_NAME = re.compile(r"\b[A-Z][A-Z0-9_]*_API_KEY\b")
REFUSED_KEY = re.compile(
    r"incorrect api key|invalid x-api-key|invalid_api_key|api key not valid|api_key_invalid|\bcode: 401\b"
    r"|\b401 unauthorized",
    re.IGNORECASE,
)


def _why(error: str, agent: Agent, repo: Path, python: Interpreter | None) -> tuple[Reason, str]:
    raised = list(RAISED.finditer(error))
    last = error[raised[-1].start() :] if raised else error
    # Then in the errors before it, which it can be the outcome of, without the lines of code that a traceback shows.
    before = "\n".join(line for line in error.splitlines() if not line.startswith(" "))
    for text in (last, before):
        if python and (found := _about_python(text, agent, repo, python)):
            return found
        if MODEL.search(text):
            named = MODEL_NAME.search(text)
            which = f", {named[1].rstrip('.:')}," if named else ""
            said = f"The model that it asks for{which} wasn't found. Check its name, and that your account can use it."
            return "model", said
        if setting := SETTING.search(text):
            return "key", _needs(setting[1])
        if NO_KEY.search(text):
            named = KEY_NAME.search(text)
            return "key", _needs(named[0] if named else None)
        if REFUSED_KEY.search(text):
            return "refused_key", "Its model's provider refused the key that it used. Check the key that is set for it."
    line = " ".join((raised[-1][0] if raised else error.strip().rpartition("\n")[2]).split())[:300]
    return "other", f"It failed: {line}" if python else error


def _needs(name: str | None) -> str:
    said = f"It needs {name or 'an API key'}, which isn't set for it."
    if name and own_keys.is_given(name.removesuffix(own_keys.KEY)):
        said += " The one that gg-eval has is for its own models, such as a grader, and not for your agent."
    return with_reason(f"{said} Set it in your shell, or in a .env that the agent's own code loads.")


def _about_python(text: str, agent: Agent, repo: Path, python: Interpreter) -> tuple[Reason, str] | None:
    """Why it failed, when that is about the Python it was run with, or what is installed there."""
    assert isinstance(agent, PythonAgent | LangGraphAgent)
    home = repo / agent.folder
    missing = NO_MODULE.search(text)
    install = TO_INSTALL.search(text) if "ImportError" in text else None
    top = missing[1].partition(".")[0] if missing else ""
    too_old = bool(TOO_OLD.search(text)) or top in sys.stdlib_module_names
    if not (missing or install or too_old):
        return None
    asked = _asked_for(home, repo)
    if python.version and asked and not asked.contains(python.version, prereleases=True):
        return "python", f"The project asks for Python {asked}, and gg-eval ran it with {python}. {python.why()}"
    if too_old:
        return "python", f"Its code doesn't run in the Python that gg-eval ran it with, {python}. {python.why()}"
    if missing and any((folder / top).is_dir() or (folder / f"{top}.py").is_file() for folder in _above(home, repo)):
        said = f"Python couldn't import {missing[1]}, which looks like the project's own code. Check `folder` and"
        return "other", f"{said} `python_path` in {AGENTS_FILE}, which say where it's imported from."
    if missing and not install and "." in missing[1]:
        # Python looks for `google` first, and would have said so if that weren't there.
        said = f"Python has {missing[1].rpartition('.')[0]}, but couldn't find {missing[1]} in it. The package that has"
        said += " that may not be installed, or be another version, in the Python that gg-eval ran it with,"
        return "package", f"{said} {python}. {python.why()}"
    package = install[1] if install else top
    said = f"It needs the Python package {package}, which isn't installed in the Python that gg-eval ran it with,"
    return "package", f"{said} {python}. {python.why()}"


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
