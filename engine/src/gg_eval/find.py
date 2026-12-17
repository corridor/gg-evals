"""Finds the agents in a repository by reading its files. Nothing in the repository is run."""

import json
import re
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import chain, count
from pathlib import Path

import yaml
from pydantic import ValidationError

from gg_eval.agents import (
    AGENTS_FILE,
    LANGGRAPH_FILE,
    Agent,
    AgentError,
    ClaudeCodeAgent,
    LangGraphAgent,
    LangGraphFile,
    claude_files,
    is_javascript,
    load_agents,
    parse_agents,
)

# Other people's code. Virtual environments and folders that start with a dot are skipped too.
SKIPPED_FOLDERS = {"node_modules", "site-packages"}

# For a Claude Code agent whose repository doesn't name a model.
CLAUDE_MODEL = "claude-sonnet-5-5"


@dataclass
class Found:
    new: list[Agent] = field(default_factory=list)
    listed: list[Agent] = field(default_factory=list)
    """Already in gg-eval.yaml."""
    problems: list[str] = field(default_factory=list)


def find_agents(repo: Path) -> Found:
    found = Found(listed=load_agents(repo) if (repo / AGENTS_FILE).exists() else [])
    names = {a.name for a in found.listed}
    graphs = {(Path(a.folder), a.graph) for a in found.listed if isinstance(a, LangGraphAgent)}

    for path in _langgraph_files(repo):
        folder = path.parent.relative_to(repo)
        shown = path.relative_to(repo).as_posix()
        try:
            config = LangGraphFile.model_validate_json(path.read_bytes())
        except ValidationError as err:
            found.problems.append(f"Can't read {shown}: {err.errors()[0]['msg']}")
            continue
        for graph in config.graphs:
            if is_javascript(config.entry(graph)):
                found.problems.append(f"{graph} in {shown} is written in JavaScript, which gg-eval can't run yet.")
            elif (folder, graph) not in graphs:
                name = _unused_name(graph, folder, names)
                names.add(name)
                found.new.append(LangGraphAgent(name=name, type="langgraph", graph=graph, folder=folder.as_posix()))

    if claude_files(repo) and not any(isinstance(a, ClaudeCodeAgent) for a in found.listed):
        name = _unused_name("claude-code", Path(), names)
        found.new.append(ClaudeCodeAgent(name=name, type="claude-code", model=_claude_model(repo)))
    return found


def add_agents(repo: Path, names: list[str]) -> None:
    """Saves agents that `find_agents` found to gg-eval.yaml, keeping what is already there as it is."""
    found = find_agents(repo)
    new = {a.name: a for a in found.new}
    for name in names:
        if any(a.name == name for a in found.listed):
            raise AgentError(f"{name} is already in {AGENTS_FILE}.")
        if name not in new:
            raise AgentError(f"Didn't find an agent called {name}. Found: {', '.join(new) or 'none'}.")
    added = [new[name] for name in dict.fromkeys(names)]

    path = repo / AGENTS_FILE
    text = path.read_text(encoding="utf-8") if path.exists() else "agents:\n"
    item = re.search(r"^( *)- ", text, re.MULTILINE)
    entries = yaml.safe_dump([a.model_dump(exclude_defaults=True) for a in added], sort_keys=False, allow_unicode=True)
    text = f"{text.rstrip()}\n{textwrap.indent(entries, item[1] if item else '  ')}"
    try:
        fits = parse_agents(text) == [*found.listed, *added]
    except (AgentError, ValidationError):
        fits = False
    if not fits:
        raise AgentError(f"Can't extend {AGENTS_FILE} as it's laid out. Add this to its agents yourself:\n\n{entries}")
    path.write_text(text, encoding="utf-8")


def _langgraph_files(repo: Path) -> Iterator[Path]:
    for folder, subfolders, files in repo.walk():
        subfolders[:] = sorted(
            name
            for name in subfolders
            if not name.startswith(".") and name not in SKIPPED_FOLDERS and not (folder / name / "pyvenv.cfg").exists()
        )
        if LANGGRAPH_FILE in files:
            yield folder / LANGGRAPH_FILE


def _unused_name(name: str, folder: Path, used: set[str]) -> str:
    """Graphs in a monorepo are often all called `agent`, so as much of the folder as it takes tells them apart."""
    parts = [*folder.parts, name]
    names = ("-".join(parts[i:]) for i in reversed(range(len(parts))))
    numbered = (f"{name}-{n}" for n in count(2))
    return next(n for n in chain(names, numbered) if n not in used)


def _claude_model(repo: Path) -> str:
    try:
        model = json.loads((repo / ".claude/settings.json").read_bytes())["model"]
    except (OSError, ValueError, KeyError, TypeError):
        return CLAUDE_MODEL
    # gg-login refuses Claude Code's suffix for the longer context window.
    return model.removesuffix("[1m]") if isinstance(model, str) and model else CLAUDE_MODEL
