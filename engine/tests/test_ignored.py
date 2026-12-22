import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from gg_eval import ignored
from gg_eval.agents import LangGraphAgent
from gg_eval.find import find_agents

AGENT = "from langgraph.prebuilt import create_react_agent\nagent = create_react_agent('m', [])\n"

posix = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no pipes in folders, and links need rights")


@pytest.fixture(autouse=True)
def nothing_runs(monkeypatch):
    """A repository can come from anyone, and git runs programs that its config names."""

    def refused(*args, **options):
        raise AssertionError(f"ran {args}")

    monkeypatch.setattr(subprocess, "Popen", refused)


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    return root


def repository(root: Path, files: dict[str, str], agents: list[str]) -> Path:
    return write(root, {".git/HEAD": "ref: refs/heads/main\n", **files, **dict.fromkeys(agents, AGENT)})


def found_in(repo: Path) -> set[str]:
    """The files that agents were found in."""
    return {about.rpartition(" in ")[2] for about in find_agents(repo).about.values()}


TREE = ["a.py", "k.py", "data/k.py", "src/a.py", "src/data/a.py", "src/in/k.py"]


# What git keeps of the tree, by `git ls-files --others --exclude-standard`.
@pytest.mark.parametrize(
    ("patterns", "kept"),
    [
        ("", TREE),
        ("data/", ["a.py", "k.py", "src/a.py", "src/in/k.py"]),
        ("/data", ["a.py", "k.py", "src/a.py", "src/data/a.py", "src/in/k.py"]),
        ("k.py/\ndata/k.py", ["a.py", "k.py", "src/a.py", "src/data/a.py", "src/in/k.py"]),
        ("*.py\n!k.py", ["k.py", "data/k.py", "src/in/k.py"]),
        ("!k.py\n*.py", []),
        # Everything but what is named, folders first, as git doesn't look in a folder that is ignored.
        ("*\n!*/\n!a.py", ["a.py", "src/a.py", "src/data/a.py"]),
        ("*\n!a.py", ["a.py"]),
        ("/*\n!/src/", ["src/a.py", "src/data/a.py", "src/in/k.py"]),
        ("src/**\n!src/a.py", ["a.py", "k.py", "data/k.py", "src/a.py"]),
        ("src/*\n!src/in/", ["a.py", "k.py", "data/k.py", "src/in/k.py"]),
        ("src/**/a.py", ["a.py", "k.py", "data/k.py", "src/in/k.py"]),
        # Lines that aren't patterns are passed over, and the rest still count.
        ("# data/\n!\n\\\n[z-a]\n\nk.py  ", ["a.py", "src/a.py", "src/data/a.py"]),
        ("\ufeffdata/\r\nk.py\r\n", ["a.py", "src/a.py"]),
    ],
)
def test_patterns_mean_what_they_do_to_git(tmp_path, patterns, kept):
    assert found_in(repository(tmp_path, {".gitignore": patterns}, TREE)) == set(kept)


def test_the_deepest_patterns_count(tmp_path):
    files = {".git/info/exclude": "a.py\nlocal/\n", ".gitignore": "!src/a.py\nk.py\n", "src/.gitignore": "!in/k.py\n"}
    repo = repository(tmp_path, files, [*TREE, "local/b.py", "src/k.py"])
    assert found_in(repo) == {"src/a.py", "src/in/k.py"}


def test_part_of_a_repository_has_the_rules_above_it(tmp_path):
    files = {".gitignore": "data/\n/sub/in/made.py\n", "sub/.gitignore": "local.py\n", ".git/info/exclude": "mine.py\n"}
    names = ["bot.py", "data/a.py", "in/made.py", "in/bot.py", "in/local.py", "in/mine.py"]
    repo = repository(tmp_path, files, [f"sub/{name}" for name in names])
    assert found_in(repo / "sub") == {"bot.py", "in/bot.py"}
    assert found_in(repo / "sub" / "in") == {"bot.py"}


@pytest.mark.parametrize("patterns", ["data/", "*"])
def test_a_folder_that_is_ignored_itself_is_looked_through_when_it_is_chosen(tmp_path, patterns):
    repo = repository(tmp_path, {".gitignore": patterns}, ["data/a.py", "data/project/b.py", "data/project/in/c.py"])
    assert found_in(repo) == set()
    assert found_in(repo / "data") == {"a.py", "project/b.py", "project/in/c.py"}
    assert found_in(repo / "data" / "project") == {"b.py", "in/c.py"}


def test_each_repository_has_its_own_rules(tmp_path):
    # Not in a repository, where nothing reads it.
    write(tmp_path, {".gitignore": "*.py\n", "loose/one.py": AGENT})
    both = ["one.py", "two.py"]
    repository(tmp_path / "first", {".gitignore": "one.py\nleft-out/\n"}, both)
    repository(tmp_path / "first" / "nested", {".gitignore": "two.py\n"}, both)
    repository(tmp_path / "first" / "plain", {}, both)
    repository(tmp_path / "first" / "left-out", {}, both)
    # A worktree or a submodule, whose .git is a file. The folder that it names isn't opened.
    write(tmp_path, {"elsewhere/info/exclude": "two.py\n", "elsewhere/commondir": "."})
    write(tmp_path / "first" / "part", {".git": f"gitdir: {tmp_path / 'elsewhere'}\n", ".gitignore": "made.py\n"})
    write(tmp_path / "first" / "part", dict.fromkeys([*both, "made.py"], AGENT))
    assert found_in(tmp_path) == {
        "loose/one.py",
        "first/two.py",
        "first/nested/one.py",
        *(f"first/{folder}/{name}" for folder in ("plain", "part") for name in both),
    }


def test_a_graph_in_an_ignored_file_is_found_where_it_is_named(tmp_path):
    named = {"graphs": {"named": "./made/a.py:agent", "gone": "./made/a.py:other"}, "dependencies": ["."]}
    saved = "agents:\n  - {name: saved, type: langgraph, graph: 'made/b.py:agent', folder: .}\n"
    files = {"langgraph.json": json.dumps(named), "gg-eval.yaml": saved, ".gitignore": "made/\n"}
    found = find_agents(repository(tmp_path, files, ["made/a.py", "made/b.py", "made/c.py"]))
    assert [(a.name, a.graph) for a in found.new if isinstance(a, LangGraphAgent)] == [("named", "named")]
    assert [a.name for a in found.listed] == ["saved"]
    assert found.problems == ["gone in langgraph.json points to ./made/a.py:other, but a.py has no `other`."]


def test_an_ignored_langgraph_json_and_unreadable_folder_are_passed_over(tmp_path, monkeypatch):
    repo = repository(tmp_path, {".gitignore": "made/\n", "made/langgraph.json": "{"}, ["bot.py", "made/deep/a.py"])
    listed = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda path: (listed.append(Path(path).name), real(path))[1])
    found = find_agents(repo)
    assert (found.problems, found.skipped) == ([], [])
    # An ignored folder can hold hundreds of thousands of files.
    assert "made" not in listed and "deep" not in listed


def test_odd_names(tmp_path):
    odd = ["-dash.py", "with space.py", "é.py", "日本.py", "[a].py", "#hash.py", "!not.py"]
    odd += [] if sys.platform == "win32" else ["new\nline.py", 'quo"te.py', "back\\slash.py"]
    repo = repository(tmp_path, {".gitignore": "é/\n"}, [name for n in odd for name in (n, f"é/{n}")])
    assert found_in(repo) == set(odd)
    write(repo, {".gitignore": "\\#hash.py\n\\!not.py\n日*\n\\[a].py\nwith space.py\n-*\né*\n"})
    assert found_in(repo) == set(odd[7:])


def test_a_rules_file_that_cannot_be_read_is_no_rules(tmp_path, monkeypatch):
    repo = repository(tmp_path, {}, ["bot.py", "made.py"])
    (repo / ".gitignore").mkdir()
    assert found_in(repo) == {"bot.py", "made.py"}
    (repo / ".gitignore").rmdir()
    (repo / ".gitignore").write_bytes(b"\xff\xfe\0\n[\n\\\nmade.py\n")
    assert found_in(repo) == {"bot.py"}
    monkeypatch.setattr(ignored, "LONGEST_RULES", 5)
    assert found_in(repo) == {"bot.py", "made.py"}


def test_a_pattern_that_would_take_too_long_is_passed_over(tmp_path):
    """Someone can write a pattern that takes a regular expression years to say no to."""
    name = "a" * 250
    slow = ["*a" * 20 + "b", "*" * 30 + "b", "*a" * 7 + "*b", "*a*/" * 6 + "b", "**/a/" * 12 + "b", "a" * 1001]
    # The most that is matched.
    slow += ["*a*a*a*b", "!**/a/**/a*a*b", "**/a/**/a/**/a/**/b"]
    # As a folder, since a file of this name would be too long with .py at its end.
    deep = "/".join([name[:60]] * 3 + ["a"] * 20)
    files = {".gitignore": "\n".join([*slow, "**/made/**/*.p*", ""])}
    repo = repository(tmp_path, files, ["bot.py", "made/in/a.py"])
    rules = ignored.rules_in(repo, None)
    started = time.monotonic()
    for path in (name, f"{name}/{name}", deep, "a/" * 40 + "a"):
        assert not ignored.ignores(rules, repo / path, True)
    assert found_in(repo) == {"bot.py"}
    assert time.monotonic() - started < 10


@posix
def test_a_rules_file_is_not_read_through_a_link_or_from_a_pipe(tmp_path):
    outside = write(tmp_path / "outside", {"patterns": "made.py\n", "info/exclude": "made.py\n"})
    repo = repository(tmp_path / "repo", {}, ["bot.py", "made.py"])
    (repo / ".gitignore").symlink_to(outside / "patterns")
    (repo / ".git" / "info").symlink_to(outside / "info")
    assert found_in(repo) == {"bot.py", "made.py"}
    linked = write(tmp_path / "linked", {"bot.py": AGENT, "made.py": AGENT})
    (linked / ".git").symlink_to(outside)
    assert found_in(linked) == {"bot.py", "made.py"}
    (repo / ".gitignore").unlink()
    os.mkfifo(repo / ".gitignore")
    started = time.monotonic()
    assert found_in(repo) == {"bot.py", "made.py"}
    assert time.monotonic() - started < 10
