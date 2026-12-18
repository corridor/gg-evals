"""Finds the agents in a repository by reading its files. Nothing in the repository is run."""

import json
import os
import re
import sys
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import chain, count
from pathlib import Path

import yaml
from pydantic import ValidationError

from gg_eval import find_python
from gg_eval.agents import (
    AGENTS_FILE,
    LANGGRAPH_FILE,
    Agent,
    AgentError,
    ClaudeCodeAgent,
    LangGraphAgent,
    LangGraphFile,
    claude_paths,
    is_javascript,
    load_agents,
    parse_agents,
)

# Other people's code, and tests, whose graphs aren't agents anyone wants scored. Virtual environments and folders
# that start with a dot are skipped too.
SKIPPED_FOLDERS = {"node_modules", "site-packages", "tests", "test"}

# Where a Python project starts. An agent found in code runs from the nearest one.
PROJECT_FILES = ("pyproject.toml", "setup.py", "requirements.txt")

# Generated code. No one writes an agent in a file this long.
LONGEST_FILE = 1_000_000

# For a Claude Code agent whose repository doesn't name a model.
CLAUDE_MODEL = "claude-sonnet-5-5"


@dataclass
class Found:
    new: list[Agent] = field(default_factory=list)
    about: dict[str, str] = field(default_factory=dict)
    """What each new agent is and where it was found, by its name."""
    listed: list[Agent] = field(default_factory=list)
    """Already in gg-eval.yaml."""
    problems: list[str] = field(default_factory=list)
    out_of_reach: list[str] = field(default_factory=list)
    """Agents that the code makes somewhere gg-eval can't get them from."""


def find_agents(repo: Path) -> Found:
    found = Found(listed=load_agents(repo) if (repo / AGENTS_FILE).exists() else [])
    names = {a.name for a in found.listed}
    graphs = {(Path(a.folder), a.graph) for a in found.listed if isinstance(a, LangGraphAgent)}
    # The file and variable of each graph in gg-eval.yaml, so that it isn't found again.
    known = {
        _target(repo / a.folder, a.graph) for a in found.listed if isinstance(a, LangGraphAgent) and ":" in a.graph
    }
    # The files that a langgraph.json points into. It has named their graphs, and the rest of each is those graphs'
    # parts, such as subgraphs.
    named: set[Path] = set()
    files = list(_files(repo))

    for path in (f for f in files if f.name == LANGGRAPH_FILE):
        folder = path.parent.relative_to(repo)
        shown = path.relative_to(repo).as_posix()
        try:
            config = LangGraphFile.model_validate_json(path.read_bytes())
        except ValidationError as err:
            found.problems.append(f"Can't read {shown}: {err.errors()[0]['msg']}")
            continue
        except OSError as err:
            found.problems.append(f"Can't read {shown}: {err.strerror}")
            continue
        for graph in config.graphs:
            entry = config.entry(graph)
            if target := _target(path.parent, entry, config.dependencies):
                named.add(target[0])
            if is_javascript(entry):
                found.problems.append(f"{graph} in {shown} is written in JavaScript, which gg-eval can't run yet.")
            elif ":" not in entry:
                found.problems.append(f"{graph} in {shown} doesn't name a variable, as in path/to/file.py:variable.")
            elif ":" in graph:
                # In gg-eval.yaml a colon means path/to/file.py:variable.
                found.problems.append(f"{graph} in {shown} has a colon in its name, which gg-eval can't run.")
            elif (folder, graph) not in graphs:
                name = _unused_name(graph, folder, names)
                names.add(name)
                found.new.append(LangGraphAgent(name=name, type="langgraph", graph=graph, folder=folder.as_posix()))
                found.about[name] = f"LangGraph, {graph} in {shown}"

    for path in (f for f in files if f.suffix == ".py"):
        if path.resolve() not in named:
            _read_python(repo, path, found, names, known)

    if claude_paths(repo) and not any(isinstance(a, ClaudeCodeAgent) for a in found.listed):
        agent = ClaudeCodeAgent(
            name=_unused_name("claude-code", Path(), names), type="claude-code", model=_claude_model(repo)
        )
        found.new.append(agent)
        found.about[agent.name] = f"Claude Code, on {agent.model}"
    return found


def _read_python(repo: Path, path: Path, found: Found, names: set[str], known: set[tuple[Path, str] | None]) -> None:
    shown = path.relative_to(repo).as_posix()
    try:
        # A link may lead out of the repository, or to something that isn't a file at all.
        if path.is_symlink() or not path.is_file() or path.stat().st_size > LONGEST_FILE:
            return
        source = path.read_bytes()
        if not find_python.may_make_a_graph(source):
            return
        in_file = find_python.read(source)
    except OSError as err:
        found.problems.append(f"Can't read {shown}: {err.strerror}")
        return
    except (SyntaxError, ValueError, RecursionError):
        running = ".".join(map(str, sys.version_info[:2]))
        found.problems.append(f"Can't read {shown}: it isn't valid in Python {running}, which gg-eval is running on.")
        return
    home = next(
        folder for folder in path.parents if folder == repo or any((folder / f).is_file() for f in PROJECT_FILES)
    )
    found.out_of_reach += [f"{shown}: {where}" for where in in_file.out_of_reach]
    for in_code in in_file.agents:
        variable, made = in_code.name, in_code.made
        if any((path.resolve(), same) in known for same in (variable, *in_code.also)):
            continue
        # `agent` in research/agent.py is told apart by `research`, and `graph` in it by `agent`.
        where = path.relative_to(repo).with_suffix("")
        name = re.sub(r"[^\w.-]+", "-", made.name or "").strip("-") or variable
        name = _unused_name(name, where.parent if where.name == name else where, names)
        names.add(name)
        found.new.append(
            LangGraphAgent(
                name=name,
                type="langgraph",
                graph=f"{path.relative_to(home).as_posix()}:{variable}",
                folder=home.relative_to(repo).as_posix(),
            )
        )
        found.about[name] = f"{made.label}, {variable} in {shown}"


def _target(home: Path, entry: str, dependencies: list[str] | None = None) -> tuple[Path, str] | None:
    """The file and variable that a graph's entry points to, if it's clear from the files alone."""
    source, _, variable = entry.rpartition(":")
    try:
        if source.endswith(".py"):
            return (home / source).resolve(), variable
        for root in (home, home / "src", *(home / d for d in dependencies or [])) if source else ():
            module = root.joinpath(*source.split("."))
            for file in (module.parent / f"{module.name}.py", module / "__init__.py"):
                if file.is_file():
                    return file.resolve(), variable
    except (OSError, RuntimeError):
        pass
    return None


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
    if path.is_symlink():
        raise AgentError(f"{AGENTS_FILE} is a link to another file, so gg-eval won't change it.")
    text = path.read_bytes().decode() if path.exists() else ""
    item = re.search(r"^( *)- ", text, re.MULTILINE)
    entries = yaml.safe_dump([a.model_dump(exclude_defaults=True) for a in added], sort_keys=False, allow_unicode=True)
    addition = textwrap.indent(entries, item[1] if item else "  ")
    if not text:
        addition = f"agents:\n{addition}"
    elif not text.endswith("\n"):
        addition = f"\n{addition}"
    if "\r\n" in text:
        addition = addition.replace("\n", "\r\n")
    try:
        fits = parse_agents(text + addition) == [*found.listed, *added]
    except (AgentError, ValidationError):
        fits = False
    if not fits:
        raise AgentError(f"Can't extend {AGENTS_FILE} as it's laid out. Add this to its agents yourself:\n\n{entries}")
    # Only ever appends, so a write that fails can't lose the agents already there.
    with path.open("a", encoding="utf-8", newline="") as f:
        f.write(addition)


def _files(repo: Path) -> Iterator[Path]:
    """Every langgraph.json and Python file that could belong to the repository's own agents."""
    for folder, subfolders, files in repo.walk():
        subfolders[:] = sorted(
            name
            for name in subfolders
            if not name.startswith(".")
            and name not in SKIPPED_FOLDERS
            and not os.path.exists(folder / name / "pyvenv.cfg")
        )
        for name in sorted(files):
            if name == LANGGRAPH_FILE or (name.endswith(".py") and not _is_test(name)):
                yield folder / name


def _is_test(name: str) -> bool:
    return name.startswith("test_") or name.endswith("_test.py") or name in ("tests.py", "conftest.py")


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
