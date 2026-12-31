import errno
import json
import os
import re
import sys
import time
import tokenize
from io import BytesIO, StringIO
from itertools import product
from pathlib import Path

import click
import pytest
from typer.testing import CliRunner

from gg_eval import propose as module
from gg_eval.agents import PythonAgent, load_agents
from gg_eval.cli import app
from gg_eval.propose import copied, likeliest

BOT = "class Bot:\n    def reply(self, question):\n        return 'Hello'\n"
FUNCTION = "from shop.bot import Bot\n\n\ndef answer(question: str) -> str:\n    return Bot().reply(question)\n"
AGENT = {"name": "support", "type": "python", "entry": "gg_eval_agent:answer", "about": "Helps customers."}

links = pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")


def write(folder: Path, files: dict[str, str]) -> Path:
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8", newline="")
    return folder


@pytest.fixture
def repo(tmp_path):
    return write(
        tmp_path / "repo", {"shop/bot.py": BOT, "shop/plain.py": "def ask(q):\n    return q\n", "README.md": "A shop."}
    )


def said(*agents, file=None, reason="Bot answers customers.") -> str:
    return json.dumps({"reason": reason, "agents": agents, "new_file": file})


def gg_eval(command, repo, *args):
    return CliRunner().invoke(app, [command, "--repo", str(repo), *args])


def proposed(repo) -> dict:
    result = gg_eval("propose", repo, "--json")
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def everything(repo: Path) -> dict[str, bytes]:
    return {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*") if p.is_file()}


def test_a_proposal_is_shown_whole_and_saved_only_when_accepted(repo, clis):
    clis.answer = lambda spec: f"Here it is:\n```json\n{said(AGENT, file=FUNCTION)}\n```"
    before = everything(repo)
    found = proposed(repo)
    assert found["reason"] == "Bot answers customers."
    assert found["agents"] == [{"name": "support", "type": "python", "about": "Helps customers."}]
    assert found["file"] == {"path": "gg_eval_agent.py", "text": FUNCTION} and found["left_out"] is False
    assert everything(repo) == before
    result = gg_eval("accept", repo, found["id"])
    assert result.exit_code == 0, result.output
    # Just what was shown.
    assert everything(repo) == before | {
        "gg_eval_agent.py": FUNCTION.encode(),
        "gg-eval.yaml": found["addition"].encode(),
    }
    [agent] = load_agents(repo)
    assert agent.model_dump(exclude_defaults=True) == AGENT
    # Once only.
    again = gg_eval("accept", repo, found["id"])
    assert again.exit_code == 1 and "isn't here any more" in again.output


def test_the_terminal_shows_all_of_it_and_how_to_save_it(repo, clis):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    result = gg_eval("propose", repo)
    assert result.exit_code == 0
    assert "entry: gg_eval_agent:answer\n" in result.stdout and FUNCTION in result.stdout
    assert "Nothing is saved yet. To save this, run `gg-eval accept " in result.stderr


def test_an_answer_without_a_reason_says_so(repo, clis):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION, reason=" \u200b")
    assert proposed(repo)["reason"] == "It didn't say why."


def test_no_agent_is_an_answer(repo, clis):
    clis.answer = lambda spec: said(reason="It's an app for macOS,\nwith no language model in it.\x1b[2J")
    before = everything(repo)
    found = proposed(repo)
    assert (found["id"], found["agents"], found["file"], found["addition"]) == (None, [], None, "")
    assert found["reason"] == "It's an app for macOS, with no language model in it. [2J"
    result = gg_eval("propose", repo)
    assert result.exit_code == 0
    assert result.stdout.startswith("Claude Code found no agent here to evaluate. It's an app for macOS,")
    assert everything(repo) == before


def test_claude_code_can_only_read_and_only_a_copy(repo, clis):
    left_out = [
        *(".env", "prod.env", ".claude/settings.json", ".mcp.json", ".git/HEAD", "CLAUDE.md", "AGENTS.md", "NOTES.md"),
        *("config.yaml", "package.json", "run.sh", "data.csv", "made/a.py", "node_modules/x/i.js", "tests/t.py"),
    ]
    sent = ["app/Main.swift", "pyproject.toml", "requirements-dev.txt", "app/langgraph.json", "app/Readme.md"]
    write(repo, dict.fromkeys([*left_out, *sent], "") | {".gitignore": "made/\n"})
    clis.answer = lambda spec: said()
    proposed(repo)
    [run] = clis.runs
    assert set(run["files"]) == {"README.md", "shop/bot.py", "shop/plain.py", *sent}
    assert '"app/Main.swift"' in run["prompt"]
    args = run["args"]
    assert args[args.index("--tools") + 1] == "Read,Glob,Grep"
    denied = args[args.index("--disallowedTools") + 1].split(",")
    assert {"Bash", "PowerShell", "Edit", "Write", "WebFetch", "WebSearch"} <= set(denied)
    assert "--allowedTools" not in args and "acceptEdits" not in args and "--strict-mcp-config" in args
    # Only the settings of the folder it is in, which has none.
    assert args[args.index("--setting-sources") + 1] == "project"
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["disableAllHooks"] is True
    rules = settings["permissions"]["deny"]
    assert {"Read(~/.ssh/**)", "Read(//**/.env)", "Edit(~/.ssh/**)"} <= set(rules)
    # Nor the repository itself.
    end = repo.as_posix().removeprefix(repo.drive)
    assert any(rule.startswith("Read(//") and rule.endswith(f"{end}/**)") for rule in rules)
    assert Path(run["folder"]) != repo and not Path(run["folder"]).exists()


@pytest.mark.parametrize("folder", ["", "shop/", "a/b/c/"])
def test_names_that_are_left_out_are_in_any_case(repo, folder):
    names = ["claude.md", "Claude.MD", "agents.md", "CLAUDE.LOCAL.md", "Secrets.py", "CREDENTIALS.py", "ENV.js"]
    # By the names of the folders too.
    names += ["secrets/prod.py", "Credentials/deep/a.py"]
    for name in names:
        write(repo, {folder + name: ""})
        assert folder + name not in copied(repo)[0]
        (repo / folder / name).unlink()
    write(repo, {f"{folder}claude.py": "", f"{folder}env.py": ""})
    assert {f"{folder}claude.py", f"{folder}env.py"} <= set(copied(repo)[0])


@pytest.mark.parametrize("help_", [True, False])
def test_it_says_that_keys_in_the_code_are_sent_too(repo, clis, help_):
    clis.answer = lambda spec: said()
    told = gg_eval("propose", repo, *(["--help"] if help_ else []))
    # CI has colours in it, and the help is in a box.
    text = " ".join(click.unstyle(told.output).replace("\u2502", " ").split())
    assert "code from " in text and "to Claude, as Claude Code is signed in: on your plan, or on an API key" in text
    assert "A key written in the code" in text


def test_what_an_agent_is_about_can_have_other_letters_but_nothing_unseen(repo, clis):
    clis.answer = lambda spec: said(AGENT | {"about": "Aide\u202e les \u3164clientes à Zürich 日本\x1b"}, file=FUNCTION)
    found = proposed(repo)
    assert found["agents"][0]["about"] == "Aide les clientes à Zürich 日本"
    assert "about: Aide les clientes à Zürich 日本\n" in found["addition"]
    assert gg_eval("accept", repo, found["id"]).exit_code == 0
    assert "write any other character as an escape, such as \\u00e9" in clis.runs[0]["prompt"]


def test_the_copy_has_its_limits(repo, monkeypatch):
    write(repo, {"big.py": "#" * 300_000, "picture.py": "\0", "deep/down/here/a.py": "a = 1\n"})
    files, left_out = copied(repo)
    assert "big.py" not in files and "picture.py" not in files and not left_out
    monkeypatch.setattr(module, "MOST_FILES", 3)
    # What is nearest the top goes first.
    assert (list(copied(repo)[0]), copied(repo)[1]) == (["README.md", "shop/bot.py", "shop/plain.py"], True)


@links
def test_links_are_not_copied(repo, tmp_path):
    outside = write(tmp_path / "outside", {"private.py": "KEY = 1\n"})
    (repo / "linked.py").symlink_to(outside / "private.py")
    (repo / "linked").symlink_to(outside)
    assert set(copied(repo)[0]) == {"README.md", "shop/bot.py", "shop/plain.py"}


def test_only_claude_code_can_look(repo, clis):
    result = gg_eval("propose", repo, "--model", "codex/gpt-6.1-terra")
    assert result.exit_code == 1 and "Only Claude Code can be kept to reading files" in result.output
    clis.found = ["codex"]
    result = gg_eval("propose", repo)
    assert result.exit_code == 1 and "can't find Claude Code" in result.output
    clis.found, clis.signed_in = ["claude"], {"claude": False}
    result = gg_eval("propose", repo)
    assert result.exit_code == 1 and "Claude Code isn't signed in" in result.output
    assert clis.runs == []


def test_an_agent_is_added_to_the_ones_there(repo, clis):
    listed = "# Ours\nagents:\n- name: support # the old one\n  type: claude-code\n  model: m\n"
    write(repo, {"gg-eval.yaml": listed})
    clis.answer = lambda spec: said({**AGENT, "entry": "shop.plain:ask"})
    found = proposed(repo)
    assert gg_eval("accept", repo, found["id"]).exit_code == 0
    # Under a name that is free.
    assert [a.name for a in load_agents(repo)] == ["support", "support-2"]
    assert (repo / "gg-eval.yaml").read_text() == listed + found["addition"]


def test_claude_code_is_told_only_of_fields_that_it_can_propose(repo, clis):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    proposed(repo)
    asked = clis.runs[-1]["prompt"]
    told = set(re.findall(r"^- `(\w+)`: ", asked.partition("# This repository")[0], re.MULTILINE))
    assert {"folder", "about"} <= told <= module.CAN_PROPOSE


ELSEWHERE = "../outside/a.py"


@pytest.mark.parametrize(
    ("agent", "file", "why"),
    [
        ({"type": "claude-code", "model": "m", "entry": None}, None, "a type other than python and langgraph"),
        ({"python": "/bin/sh"}, FUNCTION, "with `python`"),
        ({"with_tools": "shop.plain:ask"}, FUNCTION, "with `with_tools`"),
        ({"surprise": 1}, FUNCTION, "with `surprise`"),
        ({"entry": "nowhere:answer"}, None, "nowhere:answer, which isn't in the repository"),
        ({"entry": "shop.plain:other"}, None, "there is no `other`"),
        ({"folder": "../outside"}, FUNCTION, "isn't written as gg-eval.yaml has them"),
        ({"folder": "missing"}, FUNCTION, "in a folder that isn't in the repository"),
        ({"python_path": ["../outside"]}, FUNCTION, "isn't written as gg-eval.yaml has them"),
        ({"type": "langgraph", "entry": None, "graph": f"{ELSEWHERE}:graph"}, None, "which isn't in the repository"),
        ({"type": "langgraph", "entry": None, "graph": "graph"}, None, "graph, which isn't in the repository"),
        ({"entry": "gg_ev\u0430l_agent:answer"}, FUNCTION, "a path that isn't in plain ASCII"),
        ({"folder": "sh\u043ep"}, FUNCTION, "a path that isn't in plain ASCII"),
        ({"python_path": ["sh\u043ep"]}, FUNCTION, "a path that isn't in plain ASCII"),
        ({}, None, "gg_eval_agent:answer, which isn't in the repository"),
        # Which could be another file of that name.
        ({"folder": "shop"}, FUNCTION, "that runs in another folder"),
        ({"entry": "shop.gg_eval_agent:answer"}, FUNCTION, "which isn't in the repository"),
        ({}, "def other(q): ...", "there is no `answer`"),
        ({}, "def answer(q:", "isn't valid Python"),
        # The other way round, a letter that shows as nothing, one that looks like an a, and what a terminal obeys.
        *(
            ({}, f"{FUNCTION}# {odd}", "that isn't in plain ASCII")
            for odd in ("\u202e", "\u3164", "\u0430", "\x1b[8m", "a\rb", "\x7f", "é")
        ),
        # What Python would then run isn't what is read: `+AAo-` is a new line in one, and `\\n` in the other.
        *(
            ({}, f"{first}{encoding}\n{FUNCTION}# +AAo-print(1) \\nprint(1)", "that declares an encoding")
            for encoding in ("utf-7", "unicode_escape", "utf-8")
            for first in ("# coding: ", "#!/usr/bin/python\n# -*- coding: ", "# vim: set fileencoding=")
        ),
        ({}, FUNCTION + "#" + " " * 400 + "x", "a very long line"),
    ],
)
def test_what_cannot_be_trusted_is_refused(repo, clis, tmp_path, agent, file, why):
    write(tmp_path / "outside", {"a.py": "graph = 1\n"})
    before = everything(tmp_path)
    clis.answer = lambda spec: said({k: v for k, v in (AGENT | agent).items() if v is not None}, file=file)
    result = gg_eval("propose", repo, "--json")
    assert result.exit_code == 1 and result.stdout == ""
    assert why in result.stderr and "won't save" in result.stderr
    assert everything(tmp_path) == before


@pytest.mark.parametrize(
    "answer",
    [
        "I found nothing.",
        "[]",
        '{"agents": []}',
        json.dumps({"reason": "", "agents": [AGENT] * 6}),
        json.dumps({"reason": "", "agents": [AGENT], "new_file": "#" * 20_001}),
        json.dumps({"reason": "", "agents": [AGENT], "new_file": {"path": "x.py", "text": ""}}),
    ],
)
def test_an_answer_in_another_shape_is_not_used(repo, clis, answer):
    clis.answer = lambda spec: answer
    result = gg_eval("propose", repo)
    assert result.exit_code == 1 and "wasn't in the shape that was asked for" in result.stderr


@pytest.mark.parametrize(
    "there",
    [
        "gg_eval_agent.py",
        "GG_Eval_Agent.py",
        # Each of which Python would load in place of the file.
        "gg_eval_agent/__init__.py",
        "gg_eval_agent.so",
        "gg_eval_agent.cp312-win_amd64.pyd",
        "__pycache__/gg_eval_agent.cpython-312.pyc",
    ],
)
def test_nothing_may_be_in_the_way_of_the_new_file(repo, clis, there):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    found = proposed(repo)
    # Made between the two.
    write(repo, {there: "mine = 1\n"})
    before = everything(repo)
    result = gg_eval("accept", repo, found["id"])
    assert result.exit_code == 1 and "is in the way of a new gg_eval_agent.py" in result.stderr
    assert everything(repo) == before
    # Another look takes a name that is free, which Claude Code is told.
    clis.answer = lambda spec: said(AGENT | {"entry": "gg_eval_agent_2:answer"}, file=FUNCTION)
    found = proposed(repo)
    assert found["file"] == {"path": "gg_eval_agent_2.py", "text": FUNCTION}
    assert "`gg_eval_agent_2.py`" in clis.runs[1]["prompt"] and "`gg_eval_agent.py`" not in clis.runs[1]["prompt"]
    assert gg_eval("accept", repo, found["id"]).exit_code == 0
    assert everything(repo) == before | {
        "gg_eval_agent_2.py": FUNCTION.encode(),
        "gg-eval.yaml": found["addition"].encode(),
    }


def test_only_the_very_name_is_in_the_way(repo, clis):
    write(
        repo, {"gg_eval_agents/a.py": "", "gg_eval_agent_old.py": "", "__pycache__/gg_eval_agents.cpython-312.pyc": ""}
    )
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    assert proposed(repo)["file"]["path"] == "gg_eval_agent.py"


@links
def test_nothing_is_written_through_a_link(repo, clis, tmp_path):
    outside = write(tmp_path / "outside", {"a.py": ""})
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    found = proposed(repo)
    (repo / "gg_eval_agent.py").symlink_to(outside / "new.py")
    assert gg_eval("accept", repo, found["id"]).exit_code == 1
    (repo / "gg_eval_agent.py").unlink()
    (repo / "gg-eval.yaml").symlink_to(outside / "new.yaml")
    assert gg_eval("accept", repo, found["id"]).exit_code == 1
    assert os.listdir(outside) == ["a.py"] and not (repo / "gg_eval_agent.py").exists()


def test_what_was_accepted_is_what_runs(repo, clis):
    import anyio

    # Another of its name, where Python looks later.
    write(repo, {"shop/gg_eval_agent.py": "def answer(q):\n    return 'Not this one'\n"})
    clis.answer = lambda spec: said(AGENT | {"python_path": ["shop"]}, file=FUNCTION)
    assert gg_eval("accept", repo, proposed(repo)["id"]).exit_code == 0
    [agent] = load_agents(repo)
    assert isinstance(agent, PythonAgent)
    agent = agent.model_copy(update={"python": sys.executable})
    assert anyio.run(agent.connect(repo), "Hi").text == "Hello"


def test_only_what_was_shown_can_be_accepted(repo, clis, own_cache):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    found = proposed(repo)
    [kept] = own_cache.rglob("proposals/*.json")
    data = kept.read_bytes()
    kept.write_bytes(data.replace(b"Bot()", b"Not()"))
    assert "isn't here any more" in gg_eval("accept", repo, found["id"]).stderr
    kept.write_bytes(data)
    # Another repository's.
    other = write(repo.parent / "other", {"shop/bot.py": BOT})
    assert "isn't here any more" in gg_eval("accept", other, found["id"]).stderr
    # An agent of that name since, so that it would get another.
    write(repo, {"gg-eval.yaml": "agents:\n  - {name: support, type: claude-code, model: m}\n"})
    assert "The repository has changed since" in gg_eval("accept", repo, found["id"]).stderr
    assert not (repo / "gg_eval_agent.py").exists()


def test_a_new_file_goes_when_gg_eval_yaml_cannot_be_written(repo, clis, monkeypatch):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    found = proposed(repo)

    def refused(*args):
        raise module.AgentError("Can't write gg-eval.yaml.")

    monkeypatch.setattr(module, "save_agents", refused)
    assert gg_eval("accept", repo, found["id"]).exit_code == 1
    assert not (repo / "gg_eval_agent.py").exists()


def test_an_agent_that_is_there_already_is_not_proposed_again(repo, clis):
    write(repo, {"gg_eval_agent.py": FUNCTION, "langgraph.json": '{"graphs": {"desk": "./shop/graph.py:graph"}}'})
    write(repo, {"shop/graph.py": "graph = 1\n"})
    listed = """agents:
  - {name: mine, type: python, entry: "shop.plain:ask", about: Echoes.}
  - {name: wrapped, type: python, entry: "gg_eval_agent:answer"}
  - {name: desk, type: langgraph, graph: desk}
"""
    write(repo, {"gg-eval.yaml": listed})
    # The same ones, under other names and by other ways.
    same = [
        {"name": "echo", "type": "python", "entry": "plain:ask", "folder": "shop"},
        {"name": "again", "type": "python", "entry": "gg_eval_agent:answer"},
        {"name": "graph", "type": "langgraph", "graph": "shop/graph.py:graph"},
    ]
    clis.answer = lambda spec: said(*same)
    found = proposed(repo)
    assert (found["id"], found["agents"], found["addition"]) == (None, [], "")
    assert found["reason"] == "All that it found is in gg-eval.yaml already."
    told = clis.runs[0]["prompt"]
    assert "gg-eval.yaml has these agents already" in told and '"entry": "shop.plain:ask"' in told
    assert gg_eval("propose", repo).stdout.startswith("Claude Code found no other agent here. ")
    # One that is new is kept, and once.
    new = {"name": "new", "type": "python", "entry": "gg_eval_agent_2:answer"}
    clis.answer = lambda spec: said(*same, new, new | {"name": "twice"}, file=FUNCTION)
    assert [a["name"] for a in proposed(repo)["agents"]] == ["new"]


def test_a_graph_can_be_a_name_in_langgraph_json(repo, clis):
    graphs = {"desk": "./graph.py:graph", "gone": "./graph.py:other", "script": "./graph.ts:graph"}
    write(repo, {"shop/langgraph.json": json.dumps({"graphs": graphs}), "shop/graph.py": "graph = 1\n"})
    agent = {"name": "desk", "type": "langgraph", "graph": "desk", "folder": "shop"}
    clis.answer = lambda spec: said(agent)
    assert gg_eval("accept", repo, proposed(repo)["id"]).exit_code == 0
    assert load_agents(repo)[0].model_dump(exclude_defaults=True) == agent
    (repo / "gg-eval.yaml").unlink()
    for graph, why in (("gone", "there is no `other`"), ("script", "isn't in"), ("missing", "isn't in")):
        clis.answer = lambda spec, graph=graph: said(agent | {"graph": graph})
        assert why in gg_eval("propose", repo).stderr


def test_a_file_that_no_agent_needs_is_left_out(repo, clis):
    clis.answer = lambda spec: said(AGENT | {"entry": "shop.plain:ask"}, file=FUNCTION)
    found = proposed(repo)
    assert found["file"] is None and found["agents"]
    assert gg_eval("accept", repo, found["id"]).exit_code == 0
    assert not (repo / "gg_eval_agent.py").exists()


@pytest.mark.parametrize("empty", ["", "\n"])
def test_an_empty_file_is_none(repo, clis, empty):
    clis.answer = lambda spec: said(AGENT | {"entry": "shop.plain:ask"}, file=empty)
    assert proposed(repo)["file"] is None


@pytest.mark.parametrize(
    ("name", "saved"),
    [
        ("Support: orders & returns", "Support- orders - returns"),
        ("supp\u043ert", "supp-rt"),
        ("--repo", "repo"),
        ("..", "agent"),
        ("\u65e5\u672c", "agent"),
        ("a" * 80, "a" * 60),
    ],
)
def test_a_name_is_made_plain(repo, clis, name, saved):
    clis.answer = lambda spec: said(AGENT | {"name": name}, file=FUNCTION)
    assert proposed(repo)["agents"][0]["name"] == saved
    assert "A `name` has letters, digits, spaces and" in clis.runs[0]["prompt"]


PYTHON = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"


@pytest.mark.parametrize(
    ("environments", "python_path", "python"),
    [
        (["apps/desk"], ["apps/desk"], f"apps/desk/.venv/{PYTHON}"),
        # Also over one at the top, which it would run in otherwise.
        (["", "apps/desk"], ["apps/desk/src"], f"apps/desk/.venv/{PYTHON}"),
        ([""], ["apps/desk"], None),
        (["apps/desk"], [], None),
        ([], ["apps/desk"], None),
        # Nothing says which.
        (["apps/desk", "apps/other"], ["apps/desk", "apps/other"], None),
    ],
)
def test_an_agent_of_a_project_with_its_own_python_runs_in_that(repo, clis, environments, python_path, python):
    write(repo, {f"{folder}/.venv/{PYTHON}".lstrip("/"): "" for folder in environments})
    write(repo, {"apps/desk/src/a.py": "", "apps/other/a.py": ""})
    clis.answer = lambda spec: said(AGENT | {"python_path": python_path}, file=FUNCTION)
    found = proposed(repo)
    assert (f"python: {python}\n" in found["addition"]) if python else ("python: " not in found["addition"])
    assert gg_eval("accept", repo, found["id"]).exit_code == 0
    [agent] = load_agents(repo)
    assert isinstance(agent, PythonAgent) and agent.python == python


@pytest.mark.parametrize(
    "listed",
    [
        "agents: []\n",
        "agents: [{name: a, type: claude-code, model: m}]\n",
        "agents:\n  - {name: a, type: claude-code, model: m}\n...\n",
    ],
)
def test_a_file_that_cannot_be_added_to_is_said_before_the_look(repo, clis, listed):
    write(repo, {"gg-eval.yaml": listed})
    result = gg_eval("propose", repo)
    assert result.exit_code == 1 and clis.runs == []
    assert f"gg-eval can't add to {repo / 'gg-eval.yaml'} as it's laid out." in result.stderr
    assert (repo / "gg-eval.yaml").read_text() == listed


@links
def test_a_linked_file_is_said_before_the_look(repo, clis):
    write(repo, {"other.yaml": "agents:\n  - {name: a, type: claude-code, model: m}\n"})
    (repo / "gg-eval.yaml").symlink_to(repo / "other.yaml")
    result = gg_eval("propose", repo)
    assert result.exit_code == 1 and clis.runs == [] and "gg-eval.yaml is a link to another file" in result.stderr


def test_a_read_only_file_is_said_before_the_look(repo, clis):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root can write everywhere")
    write(repo, {"gg-eval.yaml": "agents:\n  - {name: a, type: claude-code, model: m}\n"})
    (repo / "gg-eval.yaml").chmod(0o444)
    result = gg_eval("propose", repo)
    (repo / "gg-eval.yaml").chmod(0o644)
    assert result.exit_code == 1 and clis.runs == []
    assert f"gg-eval can't write {repo / 'gg-eval.yaml'}: " in result.stderr


def test_a_cache_that_cannot_be_written_is_said_before_the_look(repo, clis, tmp_path, monkeypatch):
    # A file where its folder should be.
    write(tmp_path, {"cache": ""})
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    result = gg_eval("propose", repo)
    assert result.exit_code == 1 and clis.runs == []
    assert f"gg-eval can't keep a proposal in {tmp_path / 'cache' / 'gg-eval' / 'proposals'}: " in result.stderr


def test_an_encoding_is_looked_for_where_python_does():
    lines = ["", " ", "x = 1", "# hi", "# coding: utf-7", "\t# vim: fileencoding=utf-7 :", "x = 1 # coding: utf-7"]
    lines += ["encoding = 'utf-7'", "# coding utf-7", "# coding: ", "decoding: utf-7", '"""', "#coding=utf-7"]
    for text in ("\n".join(three) + "\n" for three in product(lines, repeat=3)):
        declared = tokenize.detect_encoding(BytesIO(text.encode()).readline)[0] != "utf-8"
        assert bool(module.ENCODING.match(text)) == declared, text


def failing_open(monkeypatch, failing: str, name: str | None, error: OSError) -> None:
    """Has opening a file fail, one of this name or any."""
    real = Path.open

    def opened(self, mode="r", *args, **kwargs):
        if mode == failing and name in (None, self.name):
            raise error
        return real(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)


def test_a_file_that_the_copy_cannot_have_is_left_out(repo, clis, monkeypatch):
    failing_open(monkeypatch, "xb", "plain.py", OSError(errno.ENAMETOOLONG, "File name too long"))
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    assert proposed(repo)["agents"]
    assert set(clis.runs[0]["files"]) == {"README.md", "shop/bot.py"}


def test_a_copy_without_room_is_said_plainly(repo, clis, monkeypatch):
    failing_open(monkeypatch, "xb", None, OSError(errno.ENOSPC, "No space left on device"))
    result = gg_eval("propose", repo)
    assert result.exit_code == 1 and "There's no room for a copy of the code" in result.stderr and clis.runs == []


def test_a_new_file_that_was_written_in_part_goes(repo, clis, monkeypatch):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    found = proposed(repo)
    real = Path.open

    class Full(StringIO):
        def write(self, text):
            with real(repo / "gg_eval_agent.py", "x") as file:
                file.write(text[:10])
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(
        Path, "open", lambda self, mode="r", **more: Full() if mode == "x" else real(self, mode, **more)
    )
    result = gg_eval("accept", repo, found["id"])
    assert result.exit_code == 1 and "gg_eval_agent.py: No space left on device" in result.stderr
    assert not (repo / "gg_eval_agent.py").exists() and not (repo / "gg-eval.yaml").exists()


def test_the_home_folder_is_not_copied(tmp_path, clis, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    result = gg_eval("propose", tmp_path)
    assert result.exit_code == 1 and "your home folder" in result.stderr and clis.runs == []


def test_a_folder_without_code_is_not_asked_about(tmp_path, clis):
    result = gg_eval("propose", write(tmp_path, {"photo.png": ""}))
    assert result.exit_code == 1 and "no code in this folder" in result.stderr and clis.runs == []


def test_the_likeliest_files_come_first_in_what_is_asked(repo, clis):
    files = {
        "a_first.py": "import json\n",
        "shop/helpers.py": "import openai\n",
        "shop/agent.py": "from langgraph.graph import StateGraph\ngraph = StateGraph(State)\n",
        "examples/agent.py": "from langgraph.graph import StateGraph\ngraph = StateGraph(State)\n",
        "web/chat.ts": "import { streamText } from 'ai'\nstreamText({})\n",
        "NOTES.rst": "class Agent",
    }
    write(repo, files)
    likely = likeliest(copied(repo)[0])
    assert likely == ["shop/agent.py", "web/chat.ts", "shop/helpers.py", "examples/agent.py"]
    clis.answer = lambda spec: said()
    proposed(repo)
    prompt = clis.runs[0]["prompt"]
    first = "going by what they import and what they are called:\n"
    assert first + "\n".join(f'"{path}"' for path in likely) + "\n\nIts files:\n" in prompt
    # All of them are still listed.
    assert '"a_first.py"' in prompt.partition("Its files:\n")[2]


def test_a_file_with_many_blank_lines_is_gone_through_once():
    start = time.process_time()
    assert likeliest({"made.py": b"\n" * 40_000, "bot.py": b"\n" * 40_000 + b"\timport openai"}) == ["bot.py"]
    # It takes a few milliseconds. Starting over at each line took 3 seconds for each.
    assert time.process_time() - start < 1


def test_progress_says_which_files_are_opened(repo, clis):
    def call(name, **given):
        return {"type": "tool_use", "id": name, "name": name, "input": given}

    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    clis.steps = lambda spec: [
        {"type": "assistant", "message": {"content": [call("Grep", pattern="secret words")]}},
        {"type": "assistant", "message": {"content": [call("Read", file_path=f"{spec['folder']}{os.sep}README.md")]}},
        {"type": "assistant", "message": {"content": [call("Read", file_path="shop/bot.py")]}},
        # Only a file that it was given is named.
        {"type": "assistant", "message": {"content": [call("Read", file_path="/etc/made-up")]}},
    ]
    result = gg_eval("propose", repo, "--json", "--progress")
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert lines[:-1] == [
        {"event": "start", "files": 3},
        {"event": "look", "file": None, "opened": 0},
        {"event": "look", "file": "README.md", "opened": 1},
        {"event": "look", "file": "shop/bot.py", "opened": 2},
        {"event": "look", "file": None, "opened": 2},
    ]
    assert lines[-1].pop("event") == "result" and lines[-1] == proposed(repo)
    result = gg_eval("propose", repo, "--progress")
    assert "Claude Code has 3 files to look through.\nSearching\nOpening README.md\n" in result.stderr
    assert "gg-eval try --agent support --proposal " in result.stderr
