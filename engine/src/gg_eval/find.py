"""Finds the agents in a repository by reading its files. Nothing in the repository is run."""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import textwrap
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import chain, count
from pathlib import Path, PurePath

import yaml
from pydantic import ValidationError

from gg_eval import find_python, store
from gg_eval.agents import (
    AGENTS_FILE,
    LANGGRAPH_FILE,
    Agent,
    AgentError,
    ClaudeCodeAgent,
    LangGraphAgent,
    LangGraphFile,
    PythonAgent,
    _leads_inside,
    claude_paths,
    is_javascript,
    load_agents,
    parse_agents,
)
from gg_eval.ignored import ignores, rules_above, rules_in

# Other people's code, and tests, whose graphs aren't agents anyone wants scored. Virtual environments and folders
# that start with a dot are skipped too.
SKIPPED_FOLDERS = {"node_modules", "site-packages", "tests", "test"}

# In the name of a folder or a file, these say that its agents are there to test, show or measure something, or are out
# of use. Such agents are found, and said to be apart from the ones that people use.
EXAMPLES = {
    *("test", "tests", "testing", "testdata", "fixture", "fixtures", "mock", "mocks", "e2e", "example", "examples"),
    *("sample", "samples", "demo", "demos", "playground", "playgrounds", "tutorial", "tutorials", "cookbook"),
    *("cookbooks", "legacy", "deprecated", "archive", "archived"),
}
# These say so of a folder only. A docs_agent.py may well be an agent that people use to read docs.
EXAMPLE_FOLDERS = EXAMPLES | {"docs", "notebooks", "benchmark", "benchmarks", "eval", "evals"}

# The files that hold code, in any language.
CODE = {
    *(".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".scala", ".rb"),
    *(".php", ".swift", ".m", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".ex", ".exs", ".clj", ".lua", ".r", ".jl"),
}

# Where a Python project starts. An agent found in code runs from the nearest one.
PROJECT_FILES = ("pyproject.toml", "setup.py", "requirements.txt", ".venv/pyvenv.cfg")

# Generated code. No one writes an agent in a file this long.
LONGEST_FILE = 1_000_000

# How much of the files that others import is kept at once, in bytes of code. Once read it takes about a hundred times
# as much.
MOST_KEPT = 1_000_000


@dataclass(frozen=True)
class OutOfReach:
    """Code that makes an agent somewhere gg-eval can't get it from, or one that it can't run."""

    file: str
    line: int
    why: str
    needs_a_function: bool
    """Whether a function that returns the agent would let gg-eval run it."""


@dataclass(frozen=True)
class Place:
    """Where an agent is in the repository."""

    file: str
    example: bool = False
    """Whether it's likely a test, an example, a benchmark or old code, by the names of its folders and file."""
    worktree: tuple[str, str] | None = None
    """The git worktree that it's in, as its folder and the name of the repository that it's another checkout of."""


Known = dict[tuple[Path, str], list[str]]
"""The names of the listed agents at each file and variable, or folder and graph."""


@dataclass
class Found:
    new: list[Agent] = field(default_factory=list)
    about: dict[str, str] = field(default_factory=dict)
    """What each new agent is and where it was found, by its name."""
    places: dict[str, Place] = field(default_factory=dict)
    """Where each agent is, new or listed, by its name. Without a listed one whose file isn't clear."""
    unsure: dict[str, str] = field(default_factory=dict)
    """Why a new agent may not be the one that the repository is about, or may not answer, by its name, for a reason
    other than its place."""
    listed: list[Agent] = field(default_factory=list)
    """Already in gg-eval.yaml."""
    again: dict[str, Agent] = field(default_factory=dict)
    """What would be found in place of a listed agent if it were taken out of gg-eval.yaml, by its name."""
    problems: list[str] = field(default_factory=list)
    out_of_reach: list[OutOfReach] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    """Folders and files that couldn't be read, relative to the repository."""

    def sure(self, name: str) -> bool:
        """Whether a new agent is likely one that the repository is about, and answers."""
        place = self.places[name]
        return name not in self.unsure and not place.example and not place.worktree


def _same(a: Path, b: Path) -> bool:
    """Whether two paths are one folder, however they're spelled: another case, or a link."""
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def _too_broad(repo: Path) -> str | None:
    """What makes this folder too much to look through: the home folder, one that holds it, or the top of a drive."""
    try:
        home = Path.home()
        above = [home, *home.resolve().parents] if str(home) not in ("", ".", "~") else []
    except (OSError, RuntimeError, KeyError):
        above = []
    if above and _same(repo, above[0]):
        return "your home folder"
    if repo == repo.parent or any(_same(repo, p) for p in above):
        return "too much to look through"
    return None


def check_folder(repo: Path) -> None:
    if what := _too_broad(repo):
        raise AgentError(f"That's {what}. Choose the folder of the project your agents are in.")


def find_agents(repo: Path) -> Found:
    check_folder(repo)
    found = Found(listed=load_agents(repo) if (repo / AGENTS_FILE).exists() else [])
    names = {a.name for a in found.listed}
    graphs: Known = {}
    # The file and variable of each graph in gg-eval.yaml, so that it isn't found again.
    known: Known = {}
    for a in (a for a in found.listed if isinstance(a, LangGraphAgent)):
        graphs.setdefault((Path(a.folder), a.graph), []).append(a.name)
        if ":" in a.graph and (target := _target(repo, repo / a.folder, a.graph, a.python_path, True)):
            known.setdefault(target, []).append(a.name)
    # The files that a langgraph.json points into. It has named their graphs, and the rest of each is those graphs'
    # parts, such as subgraphs.
    named: set[Path] = set()
    everything = list(own_files(repo, found.skipped, lambda name: _may_have_agents(name) or _is_code(name)))
    files = [path for path in everything if _may_have_agents(path.name)]
    look = _Imports(repo, files)
    for agent in found.listed:
        if file := _file_of(repo, agent):
            found.places[agent.name] = _place(repo, file)

    for path in (f for f in files if f.name == LANGGRAPH_FILE):
        folder = path.parent.relative_to(repo)
        shown = path.relative_to(repo).as_posix()
        try:
            outside, is_file = _leads_outside(repo, path), path.is_file()
        except OSError:
            found.skipped.append(shown)
            continue
        if outside:
            found.problems.append(f"Didn't read {shown}: it's a link to a file outside the repository.")
            continue
        if not is_file:
            # Reading something else, such as a pipe, could wait forever.
            found.problems.append(f"Can't read {shown}: it isn't a file.")
            continue
        try:
            config = LangGraphFile.model_validate_json(path.read_bytes())
        except ValidationError as err:
            found.problems.append(f"Can't read {shown}: {err.errors()[0]['msg']}")
            continue
        except OSError:
            found.skipped.append(shown)
            continue
        for graph in config.graphs:
            entry = config.entry(graph)
            if is_javascript(entry):
                found.problems.append(f"{graph} in {shown} is written in JavaScript, which gg-eval can't run yet.")
                continue
            if not all(entry.rpartition(":")):
                found.problems.append(f"{graph} in {shown} doesn't name a variable, as in path/to/file.py:variable.")
                continue
            if ":" in graph:
                # In gg-eval.yaml a colon means path/to/file.py:variable.
                found.problems.append(f"{graph} in {shown} has a colon in its name, which gg-eval can't run.")
                continue
            if "\0" in entry:
                found.problems.append(f"{graph} in {shown} doesn't point to a file that gg-eval can load.")
                continue
            target = _target(repo, path.parent, entry, config.dependencies)
            if target and (lacks := _lacks(target)):
                found.problems.append(f"{graph} in {shown} points to {entry}, but {lacks}.")
                continue
            if target:
                named.add(target[0])
            # Not when gg-eval.yaml has it already, under this name or as the file and variable themselves.
            same = [*graphs.get((folder, graph), []), *(known.get(target, []) if target else [])]
            name = _unused_name(graph, folder, names - set(same))
            agent = LangGraphAgent(name=name, type="langgraph", graph=graph, folder=folder.as_posix())
            if same:
                _note_again(found, same, agent)
            else:
                names.add(name)
                found.new.append(agent)
                found.about[name] = f"LangGraph, {graph} in {shown}"
                found.places[name] = _place(repo, _shown(repo, target[0]) if target else shown)
                file = look.file(target[0], path.parent, config.dependencies) if target else None
                if target and file and (why := find_python.cant_answer(file, target[1])):
                    found.unsure[name] = f"It {why}."

    for path in (f for f in files if f.suffix == ".py"):
        # A link may lead out of the repository, to itself, or to something that isn't a file at all.
        try:
            if not path.is_symlink() and path.resolve() not in named:
                _read_python(repo, path, found, names, known, look)
        except OSError:
            found.skipped.append(path.relative_to(repo).as_posix())

    if claude_paths(repo):
        same = [a.name for a in found.listed if isinstance(a, ClaudeCodeAgent)]
        agent = ClaudeCodeAgent(
            name=_unused_name("claude-code", Path(), names - set(same)), type="claude-code", model=_claude_model(repo)
        )
        if same:
            _note_again(found, same, agent)
        else:
            found.new.append(agent)
            found.about[agent.name] = f"Claude Code, on {agent.model}" if agent.model else "Claude Code"
            found.places[agent.name] = _place(repo, _file_of(repo, agent) or "CLAUDE.md")
            if any(_is_code(path.name) for path in everything):
                # A folder of instructions alone is an agent made of them.
                found.unsure[agent.name] = (
                    "It's Claude Code with this repository's CLAUDE.md and .claude, which are mostly there for working"
                    " on the code. If the code has an agent of its own, that's another one."
                )
    return found


def _note_again(found: Found, listed: list[str], agent: Agent) -> None:
    # Of two that are the same one, the other is still listed once one is removed, so neither would be found.
    if len(set(listed)) == 1:
        found.again.setdefault(listed[0], agent)


def by_hand(found: Found, agent: Agent) -> list[str] | None:
    """What gg-eval.yaml says of a listed agent that saving it again wouldn't, or None if it wouldn't be found."""
    again = found.again.get(agent.name)
    if again is None:
        return None
    said = agent.model_dump(exclude_defaults=True)
    where = ("type", "graph", "folder")
    return [key for key, value in said.items() if key not in where and value != getattr(again, key)]


def identity(repo: Path, agent: Agent) -> str:
    """Changes when an agent's name comes to mean another agent: one defined otherwise, or in another place."""
    leads_to = _leads_to(repo, agent)
    place = [_shown(repo, leads_to[0]), leads_to[1]] if leads_to else _file_of(repo, agent)
    return hashlib.sha256(json.dumps([agent.model_dump(), place]).encode()).hexdigest()


def _shown(repo: Path, file: Path) -> str:
    """A path as it's written in the repository, for one that a link may have been followed to."""
    return file.relative_to(repo if file.is_relative_to(repo) else repo.resolve()).as_posix()


def _file_of(repo: Path, agent: Agent) -> str | None:
    """The file that an agent is in, if the repository's files show it."""
    if isinstance(agent, ClaudeCodeAgent):
        paths = claude_paths(repo)
        return _shown(repo, paths[0]) if paths else None
    try:
        leads_to = _leads_to(repo, agent)
        return _shown(repo, leads_to[0]) if leads_to and leads_to[0].is_file() else None
    except (OSError, ValueError):
        return None


def _place(repo: Path, file: str) -> Place:
    path = PurePath(file)
    example = _in_examples(path)
    for folder in path.parents[:-1]:
        if of := _worktree_of(repo / folder):
            return Place(file, example, (folder.as_posix(), of))
    return Place(file, example)


def _in_examples(path: PurePath) -> bool:
    return any(_is_example(name) for name in path.parts[:-1]) or _is_example(path.stem, is_file=True)


def _is_example(name: str, is_file: bool = False) -> bool:
    # What a name is comes last in it: `langgraph-examples` is examples, and `test-writer` may well be a real agent. A
    # file says it first too, as in example_agent.py.
    words = [word for word in re.split(r"[^a-z0-9]+", name.lower()) if word]
    if not words:
        return False
    return bool({words[0], words[-1]} & EXAMPLES) if is_file else words[-1] in EXAMPLE_FOLDERS


def _worktree_of(folder: Path) -> str | None:
    """The name of the repository that a folder is a git worktree of, by the `.git` file that git writes in one."""
    try:
        with store.open_file(folder / ".git") as f:
            said = f.read(5_000).decode()
    except (OSError, ValueError):
        return None
    # A submodule has such a file too, which leads to `modules`.
    leads_to = re.fullmatch(r"gitdir: (.+)[/\\]worktrees[/\\][^/\\\n]+\n?", said)
    if not leads_to:
        return None
    git = Path(os.path.normpath(folder / leads_to[1]))
    name = git.parent.name if git.name == ".git" else git.name.removesuffix(".git")
    return name if name and name.isprintable() else None


class _Imports:
    """Finds the repository's files that others of them import. Only those that are looked through for agents: not what
    is ignored, a test or installed."""

    def __init__(self, repo: Path, files: list[Path]) -> None:
        self.repo = repo.resolve()
        self.own = {self.repo / file.relative_to(repo) for file in files}
        self.files: dict[tuple[Path, Path, tuple[str, ...]], find_python.File] = {}
        self.kept: dict[find_python.File, int] = {}
        """The files that may still hold what was read of them, with their sizes. The one asked for last is last."""
        self.size = 0

    def file(self, path: Path, home: Path, folders: Sequence[str] = ()) -> find_python.File | None:
        """A file, by where it is without links, of a project that runs in `home` and also imports from `folders`."""
        if path not in self.own:
            return None
        key = (path, home := home.resolve(), tuple(folders))
        try:
            if not path.is_file() or (size := path.stat().st_size) > LONGEST_FILE:
                return None
        except OSError:
            return None
        if key not in self.files:
            self.files[key] = find_python.File(path.read_bytes, self.for_file(path, home, folders))
        file = self.files[key]
        self.size += size - self.kept.pop(file, 0)
        self.kept[file] = size
        while self.size > MOST_KEPT and len(self.kept) > 1:
            oldest = next(iter(self.kept))
            self.size -= self.kept.pop(oldest)
            oldest.forget()
        return file

    def for_file(self, path: Path, home: Path, folders: Sequence[str] = ()) -> find_python.Look:
        def look(name: str) -> tuple[find_python.File, str] | None:
            module, _, variable = name.lstrip(".").rpartition(".")
            level = len(name) - len(name.lstrip("."))
            if level > len(path.parents):
                return None
            if level:
                target = _target(self.repo, path.parents[level - 1], f"{module or '__init__'}:{variable}")
            else:
                # Then from the folders above it, nearest first, as what Python is given to look in isn't known here.
                above = [str(folder) for folder in path.parents if folder.is_relative_to(self.repo)]
                target = _target(self.repo, home, f"{module}:{variable}", [*folders, *above]) if module else None
            file = target and self.file(target[0], home, folders)
            return (file, target[1]) if target and file else None

        return look


def _read_python(repo: Path, path: Path, found: Found, names: set[str], known: Known, look: _Imports) -> None:
    shown = path.relative_to(repo).as_posix()
    try:
        if not path.is_file() or path.stat().st_size > LONGEST_FILE:
            return
        source = path.read_bytes()
        if not find_python.may_make_a_graph(source):
            return
        home = next(
            folder for folder in path.parents if folder == repo or any((folder / f).is_file() for f in PROJECT_FILES)
        )
        in_file = find_python.read(source, look.for_file(path.resolve(), home.resolve()))
    except OSError:
        found.skipped.append(shown)
        return
    except RecursionError:
        found.problems.append(f"Can't read {shown}: its code is nested too deeply.")
        return
    except (SyntaxError, ValueError):
        running = ".".join(map(str, sys.version_info[:2]))
        found.problems.append(f"Can't read {shown}: it isn't valid in Python {running}, which gg-eval is running on.")
        return
    found.out_of_reach += [OutOfReach(shown, o.line, o.why, o.needs_a_function) for o in in_file.out_of_reach]
    for in_code in in_file.agents:
        variable, made = in_code.name, in_code.made
        same = [name for as_ in (variable, *in_code.also) for name in known.get((path.resolve(), as_), [])]
        # `agent` in research/agent.py is told apart by `research`, and `graph` in it by `agent`.
        where = path.relative_to(repo).with_suffix("")
        name = re.sub(r"[^\w.-]+", "-", made.name or "").strip("-") or variable.partition(".")[0]
        name = _unused_name(name, where.parent if where.name == name else where, names - set(same))
        source, python_path = _entry(repo, home, path, in_code)
        agent = LangGraphAgent(
            name=name,
            type="langgraph",
            graph=f"{source}:{variable}",
            folder=home.relative_to(repo).as_posix(),
            python_path=python_path,
        )
        if same:
            _note_again(found, same, agent)
            continue
        names.add(name)
        found.new.append(agent)
        found.about[name] = f"{made.label}, {variable} in {shown}"
        found.places[name] = _place(repo, shown)
        if in_code.asks_a_person:
            found.unsure[name] = f"It {find_python.ASKS_A_PERSON}."


def _entry(repo: Path, home: Path, path: Path, agent: find_python.InCode) -> tuple[str, list[str]]:
    """How Python is to load an agent's file from its project's folder: by what name, and which other folders to import
    from.

    It's loaded by its path, as it always was, unless it has relative imports that are sure to run, which only work in
    a module of a package. So an agent that loaded before is loaded the same way. Only the folder that holds its
    package is added, and nothing for what it imports by name: what Python finds for a name can't be told from the
    repository's files.
    """
    by_path = path.relative_to(home).as_posix()
    # The folders the file is in, nearest first, as far as the repository goes.
    above = [folder for folder in path.parents if repo in folder.parents]
    try:
        source, folders = by_path, []
        if packages := _packages(repo, home, path, above, agent):
            source = ".".join([*(folder.name for folder in reversed(packages)), path.stem])
            folders = [folder for folder in [packages[-1].parent] if folder != home]
    except OSError:
        # A folder that can't be looked into.
        return by_path, []
    return source, [Path(os.path.relpath(folder, home)).as_posix() for folder in folders]


def _packages(repo: Path, home: Path, path: Path, above: list[Path], agent: find_python.InCode) -> list[Path]:
    """The folders that make up the package of a file with relative imports, nearest first.

    None of them when the file doesn't need one, or Python couldn't import the file by a name, or would import another
    file by it.
    """
    # Python makes a package of an __init__.py that it loads by its path, and takes a package of the file's own name
    # before the file.
    if not agent.packages or path.stem == "__init__" or (path.with_suffix("") / "__init__.py").is_file():
        return []
    in_project = [folder for folder in above if home in folder.parents]
    regular = next(
        (n for n, folder in enumerate(in_project) if not (folder / "__init__.py").is_file()), len(in_project)
    )
    # A file that imports its own package by name says how far up the package goes. So does a `src` folder, which
    # holds packages and isn't one.
    named = next((n + 1 for n, folder in enumerate(above) if folder.name in agent.imports), 0)
    below_src = next((n for n, folder in enumerate(in_project) if folder.name == "src"), 0)
    count = max(agent.packages, regular, named, below_src)
    if not (regular or named or below_src):
        # Nothing says where the package starts, so it's taken to start where the project does.
        while count < len(in_project) and in_project[count].name.isidentifier():
            count += 1
    while count <= len(above):
        packages = above[:count]
        top, start = packages[-1].name, packages[-1].parent
        if not all(name.isidentifier() for name in (*(folder.name for folder in packages), path.stem)):
            break
        # `pkg.py` would be taken for a file. And Python takes a file before a folder of the same name next to it
        # that has no __init__.py.
        if path.stem == "py" or any(
            folder.with_suffix(".py").is_file() and not (folder / "__init__.py").is_file() for folder in packages
        ):
            break
        # Python has a module of its own by that name, or finds another one first in the project's folder. A longer
        # name, from one folder further up, may be free.
        taken = top in sys.stdlib_module_names
        if not taken and (start == home or not (_has_module(repo, home, top) or _would_hide(repo, [home], start))):
            return packages
        count += 1
    return []


def _has_module(repo: Path, folder: Path, name: str) -> bool:
    """Whether Python would find a module by this name in a folder: a file, or a folder with Python code in it.

    A link out of the repository isn't looked into. Python would follow it, so it's taken to find a module there.
    """
    try:
        file, package = folder / f"{name}.py", folder / name
        for found in (file, package):
            if found.exists() and not found.resolve().is_relative_to(repo.resolve()):
                return True
        if file.is_file():
            return True
        if not package.is_dir():
            return False
        looked_in = 0
        for _, subfolders, files in _walk(package, repo, []):
            if any(file.endswith(".py") for file in files):
                return True
            subfolders[:] = [s for s in subfolders if not s.startswith(".") and s not in SKIPPED_FOLDERS]
            looked_in += 1
            if looked_in > 200:
                break
        return False
    except (OSError, RuntimeError, ValueError):
        # A name the system won't take, a link that leads to itself, or a folder that can't be read.
        return False


def _would_hide(repo: Path, folders: list[Path], added: Path) -> bool:
    """Whether importing from one more folder would change what a name means that Python finds in the others.

    A folder with no __init__.py is a package only by where it is, and gives way to a file or a folder of the same name
    anywhere else, or is joined with it.
    """
    for entry in added.iterdir():
        name = entry.stem if entry.suffix == ".py" else entry.name
        for folder in folders:
            loose = folder / name
            if loose == entry or not loose.is_dir() or (loose / "__init__.py").is_file():
                continue
            if not (folder / f"{name}.py").is_file() and _has_module(repo, folder, name):
                return True
    return False


def _target(
    repo: Path, home: Path, entry: str, dependencies: list[str] | None = None, only_these: bool = False
) -> tuple[Path, str] | None:
    """The file and variable that a graph's entry points to, if it's clear from the repository's files alone.

    A project that is installed keeps its code in `src`, where Python finds it as well. With `only_these`, that is
    only looked in when the folders given don't have the module.
    """
    source, _, variable = entry.rpartition(":")

    def own(file: Path) -> Path | None:
        # By how the path is written first, so that nothing outside the repository is even looked at.
        if not Path(os.path.normpath(file)).is_relative_to(repo):
            return None
        return resolved if (resolved := file.resolve()).is_relative_to(repo.resolve()) else None

    try:
        if source.endswith(".py"):
            return (file, variable) if (file := own(home / source)) else None
        names = source.split(".")
        if not all(name.isidentifier() for name in names):
            # Not a module's name, and with a slash in it the path could lead anywhere.
            return None
        # In the order that Python looks when the agent is run, then where a project that is installed keeps its code.
        given = (home, *(home / d for d in dependencies or []))
        for roots in (given, (home / "src",)) if only_these else ((*given, home / "src"),):
            loose = None
            for root in roots:
                if not own(root):
                    continue
                module = root.joinpath(*names)
                files = (f for f in (module / "__init__.py", module.parent / f"{module.name}.py") if f.is_file())
                file = (found := next(files, None)) and own(found)
                # Python looks no further than the first folder with a file or a real package of that name. A folder
                # that is a package only by where it is gives way to those.
                if (root / names[0] / "__init__.py").is_file() or (root / f"{names[0]}.py").is_file():
                    return (file, variable) if file else None
                loose = loose or ((file, variable) if file else None)
            if loose:
                return loose
        return None
    except (OSError, RuntimeError, ValueError):
        # A link that leads to itself, or a path that the system won't take.
        return None


def _entry_of(agent: PythonAgent | LangGraphAgent) -> str:
    return agent.entry if isinstance(agent, PythonAgent) else agent.graph


def _leads_to(repo: Path, agent: Agent) -> tuple[Path, str] | None:
    """The file and variable that an agent is in, if they are the repository's own."""
    if not isinstance(agent, PythonAgent | LangGraphAgent):
        return None
    home, entry, folders = repo / agent.folder, _entry_of(agent), agent.python_path
    if ":" not in entry:
        # A name in langgraph.json, which says where the graph is.
        try:
            # Reading anything but a file, such as a pipe, could wait forever.
            if not _leads_inside(home / LANGGRAPH_FILE, repo) or not (home / LANGGRAPH_FILE).is_file():
                return None
            config = LangGraphFile.model_validate_json((home / LANGGRAPH_FILE).read_bytes())
            entry, folders = config.entry(entry), config.dependencies
        except (OSError, ValidationError, KeyError):
            return None
    return _target(repo, home, entry, folders, True)


def _lacks(target: tuple[Path, str]) -> str:
    """What a graph's entry points to that its file doesn't have, when the file shows it."""
    file, variable = target
    try:
        readable = file.is_file() and file.stat().st_size <= LONGEST_FILE
        if readable and not find_python.defines(file.read_bytes(), variable):
            return f"{file.name} has no `{variable}`"
    except (OSError, SyntaxError, ValueError, RecursionError):
        pass
    return ""


def _leads_outside(repo: Path, path: Path) -> bool:
    """Whether a file is reached by a link that leaves the repository, where the files aren't its own to show."""
    try:
        return not path.resolve().is_relative_to(repo.resolve())
    except (OSError, RuntimeError):
        return True


def add_agents(repo: Path, names: list[str], ids: list[str] | None = None) -> None:
    """Saves agents that `find_agents` found to gg-eval.yaml, keeping what is already there as it is.

    With `ids`, only if each name still means the agent that had that `identity`. A name can pass to another agent when
    gg-eval.yaml or the code changes.
    """
    if ids and len(ids) != len(names):
        raise AgentError("Give --id once for each agent, in the same order.")
    found = find_agents(repo)
    new = {a.name: a for a in found.new}
    for name in names:
        if any(a.name == name for a in found.listed):
            raise AgentError(f"{name} is already in {AGENTS_FILE}.")
        if name not in new:
            raise AgentError(f"Didn't find an agent called {name}. Found: {', '.join(new) or 'none'}.")
    for name, meant in zip(names, ids or [], strict=False):
        if identity(repo, new[name]) != meant:
            raise AgentError(
                f"{name} isn't the agent it was when you chose it, so nothing was saved. Check what is found now."
            )
    save_agents(repo, found.listed, [new[name] for name in dict.fromkeys(names)])


def add_agent(repo: Path, agent: Agent) -> None:
    """Saves an agent that the user described."""
    # A link that leads nowhere isn't a file that can be made.
    listed = load_agents(repo) if os.path.lexists(repo / AGENTS_FILE) else []
    if any(a.name == agent.name for a in listed):
        raise AgentError(f"{agent.name} is already in {AGENTS_FILE}. Use another name.")
    save_agents(repo, listed, [agent])


def addition(repo: Path, listed: list[Agent], added: list[Agent]) -> str:
    """What to put at the end of gg-eval.yaml to add these agents to those listed there."""
    path = repo / AGENTS_FILE
    if path.is_symlink():
        raise AgentError(f"{AGENTS_FILE} is a link to another file, so gg-eval won't change it.")
    text = path.read_bytes().decode() if path.exists() else ""
    item = re.search(r"^( *)- ", text, re.MULTILINE)
    entries = _entries(added)
    addition = textwrap.indent(entries, item[1] if item else "  ")
    if not text:
        addition = f"agents:\n{addition}"
    elif not text.endswith("\n"):
        addition = f"\n{addition}"
    if "\r\n" in text:
        addition = addition.replace("\n", "\r\n")
    try:
        fits = parse_agents(text + addition) == [*listed, *added]
    except (AgentError, ValidationError):
        fits = False
    if not fits:
        raise AgentError(f"Can't extend {AGENTS_FILE} as it's laid out. Add this to its agents yourself:\n\n{entries}")
    return addition


def _entries(agents: list[Agent]) -> str:
    return yaml.safe_dump([a.model_dump(exclude_defaults=True) for a in agents], sort_keys=False, allow_unicode=True)


def save_agents(repo: Path, listed: list[Agent], added: list[Agent]) -> None:
    path, text = repo / AGENTS_FILE, addition(repo, listed, added)
    # Only ever appends, so a write that fails can't lose the agents already there.
    try:
        with path.open("a", encoding="utf-8", newline="") as f:
            f.write(text)
    except OSError as err:
        why = err.strerror or err
        raise AgentError(f"Can't write {path}: {why}. Add this to its agents yourself:\n\n{_entries(added)}") from None


def remove_agents(repo: Path, names: list[str]) -> None:
    """Takes agents out of gg-eval.yaml, with the lines that each is on, and keeps every other line as it is.

    So a comment between two agents stays, as there is no telling which of them it's about.
    """
    listed = load_agents(repo)
    path = repo / AGENTS_FILE
    for name in names:
        if all(a.name != name for a in listed):
            raise AgentError(f"No agent called {name} in {AGENTS_FILE}.")
    if path.is_symlink():
        raise AgentError(f"{AGENTS_FILE} is a link to another file, so gg-eval won't change it.")
    try:
        before = path.read_bytes()
        text = before.decode()
        for name in dict.fromkeys(names):
            text = _without(text, name)
        # Not so if one shared a line with something else, or another is made from it.
        fits = parse_agents(text) == [a for a in listed if a.name not in names]
    except OSError as err:
        raise AgentError(f"Can't read {AGENTS_FILE}: {err.strerror}") from None
    except (AgentError, ValueError, yaml.YAMLError):
        fits = False
    if not fits:
        raise AgentError(
            f"Can't take {', '.join(names)} out of {AGENTS_FILE} as it's laid out, so it's unchanged. Open it and"
            " remove the lines yourself."
        )
    _replace(path, before, text.encode())


def _without(text: str, name: str) -> str:
    """The text of a gg-eval.yaml without the lines of one agent, which may hold something else too."""
    root = yaml.compose(text, yaml.SafeLoader)
    assert isinstance(root, yaml.MappingNode)
    [agents] = [value for key, value in root.value if key.value == "agents"]
    [entry] = [a for a in agents.value if any((k.value, v.value) == ("name", name) for k, v in a.value)]
    first = text.rfind("\n", 0, entry.start_mark.index) + 1
    # Without what follows its last value, where PyYAML takes a block of text to go on through the empty lines.
    last = len(text[: _end(entry)].rstrip())
    line_end = text.find("\n", last)
    return text[:first] + (text[line_end + 1 :] if line_end != -1 else "")


def _end(node: yaml.Node) -> int:
    """Where the last value in a node ends. PyYAML takes a mapping to go on to whatever comes next, over comments."""
    if isinstance(node, yaml.MappingNode) and not node.flow_style:
        return max(_end(part) for pair in node.value for part in pair)
    if isinstance(node, yaml.SequenceNode) and not node.flow_style:
        return max(_end(part) for part in node.value)
    return node.end_mark.index


def _replace(path: Path, before: bytes, text: bytes) -> None:
    """Writes a file whole or not at all, and not over a change that someone made to it meanwhile."""
    made = None
    try:
        if not os.access(path, os.W_OK):
            raise PermissionError(0, "it's read-only")
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False) as f:
            made = Path(f.name)
            f.write(text)
        shutil.copymode(path, made)
        if path.read_bytes() != before:
            raise AgentError(f"{path.name} was changed just now. Try again.")
        os.replace(made, path)
    except OSError as err:
        raise AgentError(f"Can't write {path}: {err.strerror or err}.") from None
    finally:
        if made:
            made.unlink(missing_ok=True)


def _may_have_agents(name: str) -> bool:
    return name == LANGGRAPH_FILE or (name.endswith(".py") and not _is_test(name))


def _is_code(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in CODE and not _is_test(name)


def own_files(repo: Path, skipped: list[str], wanted: Callable[[str], bool]) -> Iterator[Path]:
    """The files that are the repository's own work, and not installed or made, of those whose names are `wanted`.

    A folder that can't be read is added to `skipped`, and the rest is still looked through. What a repository's
    .gitignore files leave out is passed over.
    """
    above = {repo: rules_above(repo)}
    for folder, subfolders, files in _walk(repo, repo, skipped):
        # Windows can have two folders here whose names differ only in case, which are one path to Python.
        rules = rules_in(folder, above.pop(folder, None))
        subfolders[:] = sorted(
            name
            for name in subfolders
            if not name.startswith(".")
            and name not in SKIPPED_FOLDERS
            and not os.path.exists(folder / name / "pyvenv.cfg")
            # Windows has links to folders that aren't called links, and may lead out of the repository.
            and not os.path.isjunction(folder / name)
            and not ignores(rules, folder / name, True)
        )
        above |= {folder / name: rules for name in subfolders}
        for name in sorted(files):
            if wanted(name) and not ignores(rules, folder / name, False):
                yield folder / name


def _walk(top: Path, repo: Path, skipped: list[str]) -> Iterator[tuple[Path, list[str], list[str]]]:
    """Like `Path.walk`, but a folder that fails to open, or part way through being listed, is skipped.

    `Path.walk`'s `on_error` doesn't cover errors raised while listing, such as iCloud folders that aren't downloaded.
    """
    try:
        subfolders: list[str] = []
        files: list[str] = []
        with os.scandir(top) as entries:
            for entry in entries:
                try:
                    is_folder = entry.is_dir(follow_symlinks=False)
                except OSError:
                    is_folder = False
                (subfolders if is_folder else files).append(entry.name)
    except OSError:
        skipped.append(top.relative_to(repo).as_posix())
        return
    yield top, subfolders, files
    for name in subfolders:
        yield from _walk(top / name, repo, skipped)


def _is_test(name: str) -> bool:
    return name.startswith("test_") or name.endswith("_test.py") or name in ("tests.py", "conftest.py")


def _unused_name(name: str, folder: Path, used: set[str]) -> str:
    """Graphs in a monorepo are often all called `agent`, so as much of the folder as it takes tells them apart."""
    parts = [*folder.parts, name]
    # A name that starts with a dash would be taken for an option of `gg-eval add`.
    names = ("-".join(parts[i:]).lstrip("-") or "agent" for i in reversed(range(len(parts))))
    numbered = (f"{name.lstrip('-') or 'agent'}-{n}" for n in count(2))
    return next(n for n in chain(names, numbered) if n not in used)


def _claude_model(repo: Path) -> str | None:
    """The model that the repository says, if it does."""
    settings = repo / ".claude/settings.json"
    try:
        readable = settings.is_file() and not _leads_outside(repo, settings)
        model = json.loads(settings.read_bytes())["model"] if readable else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    # Not text that can't be shown, such as half of a character.
    if not isinstance(model, str) or not model.isprintable():
        return None
    # claude_codex.MODEL doesn't take Claude Code's suffix for the longer context window.
    return model.removesuffix("[1m]") or None
