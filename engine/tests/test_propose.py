import json
import os
import sys
from pathlib import Path

import click
import pytest
from typer.testing import CliRunner

from gg_eval import propose as module
from gg_eval.agents import PythonAgent, load_agents
from gg_eval.cli import app
from gg_eval.propose import copied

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
    assert "code from " in text and "to Claude, on your subscription" in text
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


ELSEWHERE = "../outside/a.py"


@pytest.mark.parametrize(
    ("agent", "file", "why"),
    [
        ({"type": "claude-code", "model": "m", "entry": None}, None, "a type other than python and langgraph"),
        ({"python": "/bin/sh"}, FUNCTION, "with `python`"),
        ({"with_tools": "shop.plain:ask"}, FUNCTION, "with `with_tools`"),
        ({"surprise": 1}, FUNCTION, "with `surprise`"),
        ({"name": "--repo"}, FUNCTION, "whose name isn't plain"),
        ({"name": "supp\u043ert"}, FUNCTION, "whose name isn't plain"),
        ({"entry": "nowhere:answer"}, None, "nowhere:answer, which isn't in the repository"),
        ({"entry": "shop.plain:other"}, None, "there is no `other`"),
        ({"folder": "../outside"}, FUNCTION, "isn't written as gg-eval.yaml has them"),
        ({"folder": "missing"}, FUNCTION, "in a folder that isn't in the repository"),
        ({"python_path": ["../outside"]}, FUNCTION, "isn't written as gg-eval.yaml has them"),
        ({"type": "langgraph", "entry": None, "graph": f"{ELSEWHERE}:graph"}, None, "which isn't in the repository"),
        ({"type": "langgraph", "entry": None, "graph": "graph"}, None, "doesn't name a file"),
        ({"entry": "gg_ev\u0430l_agent:answer"}, FUNCTION, "a path that isn't in plain ASCII"),
        ({"folder": "sh\u043ep"}, FUNCTION, "a path that isn't in plain ASCII"),
        ({"python_path": ["sh\u043ep"]}, FUNCTION, "a path that isn't in plain ASCII"),
        ({}, None, "gg_eval_agent:answer, which isn't in the repository"),
        # Which could be another file of that name.
        ({"folder": "shop"}, FUNCTION, "that runs in another folder"),
        ({"entry": "shop.gg_eval_agent:answer"}, FUNCTION, "which isn't in the repository"),
        ({"entry": "shop.plain:ask"}, FUNCTION, "that none of its agents use"),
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
    for args in (("accept", repo, found["id"]), ("propose", repo)):
        result = gg_eval(*args)
        assert result.exit_code == 1 and "is in the way of a new gg_eval_agent.py" in result.stderr
    assert everything(repo) == before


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
    assert "gg-eval.yaml has changed since" in gg_eval("accept", repo, found["id"]).stderr
    assert not (repo / "gg_eval_agent.py").exists()


def test_a_new_file_goes_when_gg_eval_yaml_cannot_be_written(repo, clis, monkeypatch):
    clis.answer = lambda spec: said(AGENT, file=FUNCTION)
    found = proposed(repo)

    def refused(*args):
        raise module.AgentError("Can't write gg-eval.yaml.")

    monkeypatch.setattr(module, "save_agents", refused)
    assert gg_eval("accept", repo, found["id"]).exit_code == 1
    assert not (repo / "gg_eval_agent.py").exists()


def test_the_home_folder_is_not_copied(tmp_path, clis, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    result = gg_eval("propose", tmp_path)
    assert result.exit_code == 1 and "your home folder" in result.stderr and clis.runs == []


def test_a_folder_without_code_is_not_asked_about(tmp_path, clis):
    result = gg_eval("propose", write(tmp_path, {"photo.png": ""}))
    assert result.exit_code == 1 and "no code in this folder" in result.stderr and clis.runs == []
