"""The agents listed in a repository's gg-eval.yaml, and how each kind is asked a question."""

import json
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Literal

import yaml
from dotenv import dotenv_values
from inspect_ai.model import ModelUsage
from inspect_ai.util import subprocess
from pydantic import BaseModel, ConfigDict, Field, field_validator

from gg_eval import gg_login
from gg_eval.gg_login import Answer

AGENTS_FILE = "gg-eval.yaml"
LANGGRAPH_FILE = "langgraph.json"
RUNNER = Path(__file__).with_name("python_runner.py")
TASK_TIMEOUT_S = 600

# The parts of a Claude Code setup that shape its answers. Settings are left out because they can hold hooks, which
# would run on every task.
CLAUDE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md")
CLAUDE_FOLDERS = (".claude/agents", ".claude/commands", ".claude/rules", ".claude/skills")

Ask = Callable[[str], Awaitable[Answer]]


class AgentError(Exception):
    pass


class PythonAgent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    type: Literal["python"]
    entry: str = Field(pattern=r"^[\w.]+:\w+$", description="module:function, taking the question and returning text")
    python: str | None = Field(default=None, description="The interpreter to use. Defaults to the repository's .venv")

    def connect(self, repo: Path) -> Ask:
        return _ask_python(self, repo, "python", self.entry)


class LangGraphEntry(BaseModel):
    path: str


class LangGraphFile(BaseModel):
    """The parts of langgraph.json that decide how a graph is loaded."""

    graphs: dict[str, str | LangGraphEntry] = {}
    dependencies: list[str] = []
    env: dict[str, str] | str = {}


class LangGraphAgent(BaseModel):
    """A LangGraph graph. Deep Agents are LangGraph graphs too."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    type: Literal["langgraph"]
    graph: str = Field(description="A name in langgraph.json, path/to/file.py:variable or module:variable")
    python: str | None = Field(default=None, description="The interpreter to use. Defaults to the repository's .venv")

    def connect(self, repo: Path) -> Ask:
        if ":" in self.graph:
            return _ask_python(self, repo, "langgraph", self.graph)
        path = repo / LANGGRAPH_FILE
        if not path.exists():
            raise AgentError(f"{self.name} needs a {LANGGRAPH_FILE}, or `graph` set to path/to/file.py:variable.")
        config = LangGraphFile.model_validate_json(path.read_bytes())
        graph = config.graphs.get(self.graph)
        if graph is None:
            names = ", ".join(config.graphs) or "none"
            raise AgentError(f"No graph called {self.graph} in {LANGGRAPH_FILE}. It has: {names}.")
        entry = graph if isinstance(graph, str) else graph.path
        if Path(entry.rpartition(":")[0]).suffix in (".ts", ".tsx", ".js", ".mjs"):
            raise AgentError(f"{self.graph} is written in JavaScript. gg-eval can only run Python graphs so far.")
        # Load the graph as `langgraph dev` does, with the same folders to import from and the same variables.
        folders = [str(repo / d) for d in config.dependencies if (repo / d).is_dir()]
        env = config.env
        if isinstance(env, str):
            env = {k: v for k, v in dotenv_values(repo / env).items() if v is not None}
        return _ask_python(self, repo, "langgraph", entry, folders=folders, env=env)


def _ask_python(
    agent: PythonAgent | LangGraphAgent,
    repo: Path,
    kind: str,
    entry: str,
    *,
    folders: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> Ask:
    command = [_interpreter(agent, repo), str(RUNNER), kind, entry, *(folders or [])]

    async def ask(question: str) -> Answer:
        result = await subprocess(command, input=json.dumps(question), cwd=repo, env=env, timeout=TASK_TIMEOUT_S)
        if not result.success:
            raise AgentError(f"{agent.name} failed:\n{result.stderr.strip()[-2000:]}")
        answer = json.loads(result.stdout)
        return Answer(answer["text"], _usage(answer["usage"]))

    return ask


def _interpreter(agent: PythonAgent | LangGraphAgent, repo: Path) -> str:
    if agent.python:
        return str(repo / agent.python) if len(Path(agent.python).parts) > 1 else agent.python
    for path in (repo / ".venv/bin/python", repo / ".venv/Scripts/python.exe"):
        if path.exists():
            return str(path)
    if found := shutil.which("python3") or shutil.which("python"):
        return found
    raise AgentError(f"No Python found for {agent.name}. Set `python` in {AGENTS_FILE}.")


def _usage(tokens: dict[str, int] | None) -> ModelUsage | None:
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
    model: str
    web: bool = Field(default=False, description="Allow web search and fetch")

    def connect(self, repo: Path) -> Ask:
        files = claude_files(repo)

        async def ask(question: str) -> Answer:
            return await gg_login.ask(question, cli="claude", model=self.model, files=files, web=self.web)

        return ask


Agent = Annotated[PythonAgent | LangGraphAgent | ClaudeCodeAgent, Field(discriminator="type")]


class AgentsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agents: list[Agent]

    @field_validator("agents")
    @classmethod
    def _names_differ(cls, agents: list[Agent]) -> list[Agent]:
        names = [a.name for a in agents]
        if repeated := {n for n in names if names.count(n) > 1}:
            raise ValueError(f"more than one agent is called {', '.join(sorted(repeated))}")
        return agents


def claude_files(repo: Path) -> dict[str, bytes]:
    root = repo.resolve()
    paths = [repo / name for name in CLAUDE_FILES]
    for folder in CLAUDE_FOLDERS:
        paths += sorted((repo / folder).rglob("*"))
    # A link to somewhere outside the repository is not part of the agent.
    return {
        p.relative_to(repo).as_posix(): p.read_bytes()
        for p in paths
        if p.is_file() and p.resolve().is_relative_to(root)
    }


def load_agent(repo: Path, name: str) -> Agent:
    path = repo / AGENTS_FILE
    if not path.exists():
        raise AgentError(f"No {AGENTS_FILE} in {repo.resolve()}.")
    agents = AgentsFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).agents
    for agent in agents:
        if agent.name == name:
            return agent
    raise AgentError(f"No agent called {name} in {AGENTS_FILE}. It has: {', '.join(a.name for a in agents) or 'none'}.")
