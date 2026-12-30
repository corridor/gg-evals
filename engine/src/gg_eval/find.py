"""Finds the agents in a repository by reading its files. Nothing in the repository is run."""

import json
import os
import re
import sys
import textwrap
from collections.abc import Callable, Iterator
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
from gg_eval.ignored import ignores, rules_above, rules_in

# Other people's code, and tests, whose graphs aren't agents anyone wants scored. Virtual environments and folders
# that start with a dot are skipped too.
SKIPPED_FOLDERS = {"node_modules", "site-packages", "tests", "test"}

# Folders of code that shows something, tries it out or is out of use, and so mostly isn't the project's own agent.
NOT_THE_MAIN = {
    *("example", "examples", "sample", "samples", "demo", "demos", "tutorial", "tutorials", "cookbook", "cookbooks"),
    *("docs", "notebooks", "test", "tests", "testing", "fixtures", "benchmark", "benchmarks", "eval", "evals"),
    *("legacy", "deprecated", "archive", "archived"),
}

# The files that hold code, in any language.
CODE = {
    *(".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".scala", ".rb"),
    *(".php", ".swift", ".m", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".ex", ".exs", ".clj", ".lua", ".r", ".jl"),
}

# Where a Python project starts. An agent found in code runs from the nearest one.
PROJECT_FILES = ("pyproject.toml", "setup.py", "requirements.txt", ".venv/pyvenv.cfg")

# Generated code. No one writes an agent in a file this long.
LONGEST_FILE = 1_000_000

# For a Claude Code agent whose repository doesn't name a model.
CLAUDE_MODEL = "claude-sonnet-5-5"


@dataclass(frozen=True)
class OutOfReach:
    """Code that makes an agent somewhere gg-eval can't get it from, or one that it can't run."""

    file: str
    line: int
    why: str
    needs_a_function: bool
    """Whether a function that returns the agent would let gg-eval run it."""


@dataclass
class Found:
    new: list[Agent] = field(default_factory=list)
    about: dict[str, str] = field(default_factory=dict)
    """What each new agent is and where it was found, by its name."""
    unsure: dict[str, str] = field(default_factory=dict)
    """Why a new agent may not be the one that the repository is about, or may not answer, by its name. The rest are
    sure."""
    listed: list[Agent] = field(default_factory=list)
    """Already in gg-eval.yaml."""
    problems: list[str] = field(default_factory=list)
    out_of_reach: list[OutOfReach] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    """Folders and files that couldn't be read, relative to the repository."""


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
    graphs = {(Path(a.folder), a.graph) for a in found.listed if isinstance(a, LangGraphAgent)}
    # The file and variable of each graph in gg-eval.yaml, so that it isn't found again.
    saved = [a for a in found.listed if isinstance(a, LangGraphAgent) and ":" in a.graph]
    known = {target for a in saved if (target := _target(repo, repo / a.folder, a.graph, a.python_path, True))}
    # The files that a langgraph.json points into. It has named their graphs, and the rest of each is those graphs'
    # parts, such as subgraphs.
    named: set[Path] = set()
    everything = list(own_files(repo, found.skipped, lambda name: _may_have_agents(name) or _is_code(name)))
    files = [path for path in everything if _may_have_agents(path.name)]
    look = _Imports(repo, files)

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
            if (folder, graph) not in graphs and target not in known:
                name = _unused_name(graph, folder, names)
                names.add(name)
                found.new.append(LangGraphAgent(name=name, type="langgraph", graph=graph, folder=folder.as_posix()))
                found.about[name] = f"LangGraph, {graph} in {shown}"
                file = look.file(target[0], path.parent) if target else None
                why = find_python.cant_answer(file, target[1]) if target and file else ""
                if doubt := f"It {why}." if why else aside(path.relative_to(repo)):
                    found.unsure[name] = doubt

    for path in (f for f in files if f.suffix == ".py"):
        # A link may lead out of the repository, to itself, or to something that isn't a file at all.
        try:
            if not path.is_symlink() and path.resolve() not in named:
                _read_python(repo, path, found, names, known, look)
        except OSError:
            found.skipped.append(path.relative_to(repo).as_posix())

    if claude_paths(repo) and not any(isinstance(a, ClaudeCodeAgent) for a in found.listed):
        agent = ClaudeCodeAgent(
            name=_unused_name("claude-code", Path(), names), type="claude-code", model=_claude_model(repo)
        )
        found.new.append(agent)
        found.about[agent.name] = f"Claude Code, on {agent.model}"
        if any(_is_code(path.name) for path in everything):
            # A folder of instructions alone is an agent made of them.
            found.unsure[agent.name] = (
                "It's Claude Code with this repository's CLAUDE.md and .claude, which are mostly there for working on"
                " the code. If the code has an agent of its own, that's another one."
            )
    return found


def aside(path: Path) -> str:
    """Why an agent in this file, from the top of the repository, may not be the one that the repository is about."""
    for folder in path.parent.parts:
        if NOT_THE_MAIN & {folder.lower(), *re.split("[-_.]", folder.lower())}:
            return f"It's in a folder called {folder}, so it may not be this project's own agent."
    return ""


class _Imports:
    """Finds the repository's files that others of them import. Each is read once, and only those that are looked
    through for agents: not what is ignored, a test or installed."""

    def __init__(self, repo: Path, files: list[Path]) -> None:
        self.repo = repo.resolve()
        self.own = {self.repo / file.relative_to(repo) for file in files}
        self.files: dict[tuple[Path, Path], find_python.File] = {}

    def file(self, path: Path, home: Path) -> find_python.File | None:
        """A file, by where it is without links, of a project that runs in `home`."""
        if path not in self.own:
            return None
        home = home.resolve()
        if (path, home) not in self.files:
            try:
                if not path.is_file() or path.stat().st_size > LONGEST_FILE:
                    return None
                self.files[path, home] = find_python.File(path.read_bytes(), self.for_file(path, home))
            except OSError:
                return None
        return self.files[path, home]

    def for_file(self, path: Path, home: Path) -> find_python.Look:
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
                target = _target(self.repo, home, f"{module}:{variable}", above) if module else None
            file = target and self.file(target[0], home)
            return (file, target[1]) if target and file else None

        return look


def _read_python(
    repo: Path, path: Path, found: Found, names: set[str], known: set[tuple[Path, str]], look: _Imports
) -> None:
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
        if any((path.resolve(), same) in known for same in (variable, *in_code.also)):
            continue
        # `agent` in research/agent.py is told apart by `research`, and `graph` in it by `agent`.
        where = path.relative_to(repo).with_suffix("")
        name = re.sub(r"[^\w.-]+", "-", made.name or "").strip("-") or variable.partition(".")[0]
        name = _unused_name(name, where.parent if where.name == name else where, names)
        names.add(name)
        source, python_path = _entry(repo, home, path, in_code)
        found.new.append(
            LangGraphAgent(
                name=name,
                type="langgraph",
                graph=f"{source}:{variable}",
                folder=home.relative_to(repo).as_posix(),
                python_path=python_path,
            )
        )
        found.about[name] = f"{made.label}, {variable} in {shown}"
        asks = f"It {find_python.ASKS_A_PERSON}." if in_code.asks_a_person else ""
        if doubt := asks or aside(path.relative_to(repo)):
            found.unsure[name] = doubt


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


def add_agents(repo: Path, names: list[str]) -> None:
    """Saves agents that `find_agents` found to gg-eval.yaml, keeping what is already there as it is."""
    found = find_agents(repo)
    new = {a.name: a for a in found.new}
    for name in names:
        if any(a.name == name for a in found.listed):
            raise AgentError(f"{name} is already in {AGENTS_FILE}.")
        if name not in new:
            raise AgentError(f"Didn't find an agent called {name}. Found: {', '.join(new) or 'none'}.")
    save_agents(repo, found.listed, [new[name] for name in dict.fromkeys(names)])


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


def _claude_model(repo: Path) -> str:
    settings = repo / ".claude/settings.json"
    try:
        readable = settings.is_file() and not _leads_outside(repo, settings)
        model = json.loads(settings.read_bytes())["model"] if readable else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return CLAUDE_MODEL
    # Not text that can't be shown, such as half of a character.
    if not isinstance(model, str) or not model.isprintable():
        return CLAUDE_MODEL
    # claude_codex.MODEL doesn't take Claude Code's suffix for the longer context window.
    return model.removesuffix("[1m]") or CLAUDE_MODEL
