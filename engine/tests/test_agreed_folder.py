"""The question about running a folder's code, which comes once for each folder."""

import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import agreed, asking, claude_codex, cli
from gg_eval import run as run_module
from gg_eval.agents import AgentError, ClaudeCodeAgent, CommandAgent, HttpAgent, PythonAgent
from gg_eval.cli import app

pytestmark = pytest.mark.usefixtures("asks_for_folders")

BOT = "open('started', 'a').write('x')\n\n\ndef answer(question):\n    return '4'\n"
GRAPH = """
from langchain_core.messages import AIMessage
from langgraph.graph import START, MessagesState, StateGraph

open('started', 'a').write('x')


def reply(state):
    return {"messages": [AIMessage(content="4")]}


graph = StateGraph(MessagesState).add_node("reply", reply).add_edge(START, "reply").compile()
"""
SCRIPT = "open('started', 'a').write('x'); print(4)"
PYTHON = {"name": "bot", "type": "python", "entry": "bot:answer", "python": sys.executable}
LANGGRAPH = {"name": "graph", "type": "langgraph", "graph": "graph.py:graph", "python": sys.executable}
COMMAND = {"name": "command", "type": "command", "command": [sys.executable, "script.py"]}
HTTP = {"name": "http", "type": "http", "url": "https://agent.example.com/v1"}
CLAUDE = {"name": "claude", "type": "claude-code"}


def project(folder: Path) -> Path:
    folder.mkdir(parents=True)
    files = {"bot.py": BOT, "graph.py": GRAPH, "script.py": SCRIPT, "CLAUDE.md": "Be brief."}
    files["gg-eval.yaml"] = yaml.safe_dump({"agents": [PYTHON, LANGGRAPH, COMMAND, HTTP, CLAUDE]})
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


@pytest.fixture
def repo(tmp_path) -> Path:
    return project(tmp_path / "my-project")


@pytest.fixture
def small_eval(monkeypatch, clis):
    task = Task(dataset=MemoryDataset([Sample(input="What is 2 plus 2?", target="4")]), scorer=simpleqa_scorer())
    runner = replace(run_module.TASKS["simpleqa_verified"], task=lambda _grader: task)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    return clis


def gg_eval(how: str, repo: Path, agent: str, *args: str, says: str | None = None):
    command = ["run", "simpleqa_verified"] if how == "run" else ["try"]
    return CliRunner().invoke(app, [*command, f"--repo={repo}", f"--agent={agent}", *args], input=says)


def asked(how: str, repo: Path, agent: str, *args: str) -> dict:
    """What it stops for, before anything is started."""
    before = started(repo)
    said = gg_eval(how, repo, agent, "--json", "--progress", *args)
    assert said.exit_code == 1 and started(repo) == before, said.output
    [event] = said.stdout.splitlines()
    return json.loads(event)


def started(repo: Path) -> bool:
    return (repo / "started").exists()


def refused(agent, repo: Path, *args, **more) -> agreed.NotAgreed | None:
    try:
        agreed.check(agent, repo, *(args or (None,)), **more)
    except agreed.NotAgreed as err:
        return err


BOT_AGENT = PythonAgent.model_validate(PYTHON)


@pytest.mark.parametrize("how", ["run", "try"])
@pytest.mark.parametrize("agent", ["bot", "graph"])
def test_nothing_in_a_folder_runs_before_the_user_agrees_and_then_it_isnt_asked_again(repo, small_eval, how, agent):
    refused = gg_eval(how, repo, agent)
    assert refused.exit_code == 1 and refused.stdout == ""
    assert refused.stderr == (
        "Running this agent runs code from my-project on this computer.\n\n"
        f"  {repo.resolve()}\n\n"
        "gg-eval asks once for each folder. If you agree, add --agree-folder.\n"
    )
    event = asked(how, repo, agent)
    assert event == {"event": "agree", "agree": event["agree"], "code_from": str(repo.resolve())}
    assert asked(how, repo, agent, f"--agree={'0' * 32}") == event
    assert not started(repo) and small_eval.runs == []

    assert gg_eval(how, repo, agent, f"--agree={event['agree']}").exit_code == 0
    assert started(repo)
    # For each way of starting it, and each of its agents.
    again, other = "try" if how == "run" else "run", "graph" if agent == "bot" else "bot"
    assert gg_eval(again, repo, other).exit_code == 0


def test_an_answer_is_only_to_the_question_that_was_shown(repo, tmp_path):
    shown = refused(BOT_AGENT, repo)
    assert shown
    agree = shown.shown["agree"]
    # A command, and another folder in its place.
    command = refused(CommandAgent.model_validate(COMMAND | {"name": "bot"}), repo, agree)
    assert command and command.shown["code_from"] == str(repo.resolve())
    repo.rename(tmp_path / "old")
    project(repo)
    assert refused(BOT_AGENT, repo, agree)
    assert refused(BOT_AGENT, repo) and refused(BOT_AGENT, tmp_path / "old")


@pytest.mark.parametrize("how", ["run", "try"])
def test_a_script_agrees_with_an_option(repo, small_eval, how):
    assert gg_eval(how, repo, "bot", "--json", "--agree-folder").exit_code == 0
    assert gg_eval(how, repo, "bot").exit_code == 0
    # Not to what a command starts, or to where questions go, which it can't have seen.
    assert asked(how, repo, "http", "--agree-folder")["address"].startswith("https://agent.example.com/")
    (repo / "started").unlink()
    event = asked(how, repo, "command", "--agree-folder")
    assert event["command"] == COMMAND["command"] and "code_from" not in event


def test_a_proposed_agent_is_asked_about_too(repo, clis):
    code = "open('started', 'w')\n\n\ndef answer(question):\n    return '4'\n"
    agent = {"name": "new", "type": "python", "entry": "gg_eval_agent:answer", "about": "Adds."}
    clis.answer = lambda spec: json.dumps({"reason": "It is.", "agents": [agent], "new_file": code})
    said = CliRunner().invoke(app, ["propose", f"--repo={repo}", "--json"])
    assert said.exit_code == 0, said.output
    proposal = json.loads(said.stdout)["id"]
    assert asked("try", repo, "new", f"--proposal={proposal}")["code_from"] == str(repo.resolve())


def test_find_reads_a_folder_without_asking_or_running_it(repo):
    said = CliRunner().invoke(app, ["find", f"--repo={repo}"])
    assert said.exit_code == 0 and "runs code" not in said.output and not started(repo)
    assert refused(BOT_AGENT, repo)


def test_an_agreement_is_for_that_folder_alone(repo, tmp_path, own_cache):
    agreed.check(BOT_AGENT, repo, None, agree_folder=True)
    assert not refused(BOT_AGENT, repo)
    # In the user's own folder, and nothing in the repository says so.
    assert len(list((own_cache / "gg-eval" / "agreed").iterdir())) == 1

    for other in (project(repo / "vendor" / "theirs"), project(repo / ".claude" / "worktrees" / "a"), tmp_path):
        assert refused(BOT_AGENT, other), other
    moved = repo.rename(tmp_path / "moved")
    assert refused(BOT_AGENT, moved)
    # Another folder in its place.
    project(repo)
    assert refused(BOT_AGENT, repo)
    shutil.rmtree(repo)
    moved.rename(repo)
    assert not refused(BOT_AGENT, repo)
    # Removed and made again, which can give it the same number on disk.
    shutil.rmtree(repo)
    project(repo)
    assert refused(BOT_AGENT, repo)


def test_a_link_to_a_folder_is_that_folder(repo, tmp_path):
    link = tmp_path / "link"
    try:
        link.symlink_to(repo, target_is_directory=True)
    except OSError:
        pytest.skip("This system won't make links.")
    said = refused(BOT_AGENT, link)
    assert said and said.shown["code_from"] == str(repo.resolve())
    agreed.check(BOT_AGENT, link, said.shown["agree"])
    assert not refused(BOT_AGENT, repo)
    link.unlink()
    link.symlink_to(project(tmp_path / "other"), target_is_directory=True)
    assert refused(BOT_AGENT, link)


@pytest.mark.parametrize("how", ["run", "try"])
def test_a_command_and_its_folder_are_one_question(repo, small_eval, how):
    text = gg_eval(how, repo, "command").stderr
    assert "script.py" in text and "runs code from my-project on this computer" in text
    assert text.count("If you agree") == 1 and str(repo.resolve()) in text
    event = asked(how, repo, "command")
    assert event["command"] == COMMAND["command"] and event["code_from"] == str(repo.resolve())
    assert gg_eval(how, repo, "command", f"--agree={event['agree']}").exit_code == 0
    # Both were agreed to.
    assert gg_eval(how, repo, "command").exit_code == 0
    assert gg_eval(how, repo, "bot").exit_code == 0


def test_a_yes_to_the_folder_isnt_one_to_a_command_or_an_address(repo):
    command, address = CommandAgent.model_validate(COMMAND), HttpAgent.model_validate(HTTP)
    agreed.check(BOT_AGENT, repo, None, agree_folder=True)
    said = refused(command, repo)
    assert said and "code_from" not in said.shown and "runs code from" not in str(said)
    assert refused(address, repo)
    agreed.check(command, repo, said.shown["agree"])
    changed = command.model_copy(update={"command": [*command.command, "--more"]})
    assert refused(changed, repo) and not refused(command, repo)


def test_a_yes_to_a_command_or_an_address_that_was_added_isnt_one_to_the_folder(repo):
    command, address = CommandAgent.model_validate(COMMAND), HttpAgent.model_validate(HTTP)
    agreed.keep(command, repo, command.runs_in(repo))
    agreed.keep(address, repo, None)
    # It says what it runs, so it isn't asked about twice.
    assert not refused(command, repo) and not refused(address, repo)
    assert refused(BOT_AGENT, repo)


def test_a_command_is_asked_about_again_in_a_folder_that_took_the_place_of_the_agreed_one(repo, tmp_path):
    command = CommandAgent.model_validate(COMMAND)
    agreed.keep(command, repo, command.runs_in(repo))
    repo.rename(tmp_path / "old")
    project(repo)
    assert refused(command, repo)


def test_an_address_runs_nothing_from_the_folder(repo, small_eval, monkeypatch):
    async def post(url, headers, body):
        return json.dumps({"choices": [{"message": {"content": "4"}}]})

    monkeypatch.setattr(asking, "post", post)
    event = asked("run", repo, "http")
    assert "code_from" not in event
    assert gg_eval("run", repo, "http", f"--agree={event['agree']}").exit_code == 0
    assert refused(BOT_AGENT, repo)


@pytest.mark.parametrize(("platform", "asks"), [("darwin", True), ("linux", True), ("win32", False)])
def test_claude_code_is_asked_about_where_it_can_run_the_folders_scripts(repo, monkeypatch, platform, asks):
    monkeypatch.setattr(claude_codex, "PLATFORM", platform)
    assert bool(refused(ClaudeCodeAgent.model_validate(CLAUDE), repo)) == asks


@pytest.mark.skipif(sys.platform == "win32", reason="Claude Code can't run commands there")
@pytest.mark.parametrize("how", ["run", "try"])
def test_claude_code_isnt_started_before_the_user_agrees(repo, small_eval, how):
    event = asked(how, repo, "claude")
    assert small_eval.runs == []
    small_eval.answer = lambda spec: "A"
    assert gg_eval(how, repo, "claude", f"--agree={event['agree']}").exit_code == 0
    assert small_eval.runs


@pytest.mark.parametrize("how", ["run", "try"])
def test_in_a_terminal_it_asks_and_only_a_yes_starts_it(repo, small_eval, monkeypatch, how):
    monkeypatch.setattr(cli, "_in_a_terminal", lambda: True)
    for no in ("n\n", "\n", ""):
        said = gg_eval(how, repo, "bot", says=no)
        assert said.exit_code == 1 and not started(repo)
    assert str(repo.resolve()) in said.stderr and "Do you agree? [y/N]" in said.stderr and "--agree" not in said.stderr
    # A program that reads the result can't answer.
    assert "--agree-folder" in gg_eval(how, repo, "bot", "--json", says="y\n").stderr and not started(repo)
    # Only the answer goes to standard output, which can lead to a file.
    assert said.stdout == ""
    agreed_to = gg_eval(how, repo, "bot", says="y\n")
    assert agreed_to.exit_code == 0 and not agreed_to.stdout[0].isspace()
    assert "Do you agree?" not in gg_eval(how, repo, "graph").stderr


def test_in_a_terminal_a_command_that_changed_meanwhile_is_asked_about_again(repo, monkeypatch):
    monkeypatch.setattr(cli, "_in_a_terminal", lambda: True)
    agrees, answers = cli._agrees, []

    def changes_it():
        if not answers:
            changed = {**COMMAND, "command": [*COMMAND["command"], "--more"]}
            (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [changed]}), encoding="utf-8")
        answers.append(agrees())
        return answers[-1]

    monkeypatch.setattr(cli, "_agrees", changes_it)
    said = gg_eval("try", repo, "command", says="y\nn\n")
    assert answers == [True, False] and said.exit_code == 1 and not started(repo)
    assert "script.py --more" in said.stderr


def test_agreeing_is_enough_where_it_cant_be_kept(repo, tmp_path, monkeypatch):
    (tmp_path / "a file").write_text("")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "a file"))
    said = refused(BOT_AGENT, repo)
    assert said and not refused(BOT_AGENT, repo, said.shown["agree"])
    assert not refused(BOT_AGENT, repo, None, agree_folder=True)


def test_a_folders_name_is_shown_with_what_doesnt_show_written_out(tmp_path):
    try:
        folder = project(tmp_path / "Zürich \u202e日本")
    except OSError:
        pytest.skip("This system won't make a folder with that name.")
    said = str(refused(BOT_AGENT, folder))
    assert "Zürich \\u202e日本" in said and "\u202e" not in said


@pytest.fixture
def replaced(monkeypatch) -> list[bool]:
    """Put something in it, and every folder is one that was made later."""
    made, later = agreed._made, []
    monkeypatch.setattr(agreed, "_made", lambda *folder: f"{made(*folder)}{' later' if later else ''}")
    return later


@pytest.fixture
def pythons(repo, monkeypatch) -> list[object]:
    """What is started there to find an agent's Python, or to ask it for its version."""
    run, seen = subprocess.run, []

    def recorded(command, **more):
        if more.get("cwd") and Path(more["cwd"]).resolve().is_relative_to(repo.resolve()):
            seen.append(command)
        return run(command, **more)

    monkeypatch.setattr(subprocess, "run", recorded)
    return seen


@pytest.mark.parametrize("agent", ["bot", "graph", "command"])
def test_a_run_stops_when_its_folder_is_replaced_while_it_goes_on(repo, small_eval, monkeypatch, replaced, agent):
    samples = [Sample(input=f"What is {n} plus 2?", target="4", id=n) for n in range(1, 7)]
    task = Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())
    runner = replace(run_module.TASKS["simpleqa_verified"], task=lambda _grader: task)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    monkeypatch.setattr(run_module, "TASKS_AT_ONCE", 1)

    def grade(spec: dict) -> str:
        replaced.append(True)
        return "A"

    small_eval.answer = grade
    event = asked("run", repo, agent)
    said = gg_eval("run", repo, agent, f"--agree={event['agree']}", "--full")
    assert said.exit_code == 1 and said.stdout == ""
    assert "my-project isn't the folder that you agreed to any more" in said.stderr
    assert str(repo.resolve()) in said.stderr and "Traceback" not in said.stderr
    assert (repo / "started").read_text() == "x" and len(small_eval.runs) == 1


@pytest.mark.parametrize("how", ["run", "try"])
@pytest.mark.parametrize("agent", ["bot", "graph", "command", "claude"])
@pytest.mark.parametrize("names_python", [True, False])
def test_nothing_starts_in_a_folder_that_was_replaced_since_the_yes(
    repo, small_eval, monkeypatch, replaced, pythons, how, agent, names_python
):
    if not names_python:
        # Its Python is then looked for in PATH, which a graph can bring.
        graph = {"graphs": {"graph": "graph.py:graph"}, "env": {"PATH": os.path.dirname(sys.executable)}}
        (repo / "langgraph.json").write_text(json.dumps(graph), encoding="utf-8")
        agents = [PYTHON | {"python": None}, LANGGRAPH | {"python": None, "graph": "graph"}, COMMAND, CLAUDE]
        (repo / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": agents}), encoding="utf-8")
    if agent == "claude" and sys.platform == "win32":
        pytest.skip("Claude Code can't run commands there")
    event = asked(how, repo, agent)
    check = agreed.check

    def then_replaced(*args, **more):
        try:
            return check(*args, **more)
        finally:
            replaced.append(True)

    monkeypatch.setattr(agreed, "check", then_replaced)
    said = gg_eval(how, repo, agent, f"--agree={event['agree']}")
    assert said.exit_code == 1 and "isn't the folder that you agreed to any more" in said.stderr
    assert not started(repo) and small_eval.runs == [] and pythons == []


def test_the_same_number_on_another_disk_is_another_folder(repo, monkeypatch):
    agreed.check(BOT_AGENT, repo, None, agree_folder=True)
    stat, here = Path.stat, repo.resolve()

    def on_another_disk(path, **more):
        found = stat(path, **more)
        if path != here:
            return found
        born = getattr(found, "st_birthtime", None)
        return SimpleNamespace(st_ino=found.st_ino, st_dev=found.st_dev + 1, st_mode=found.st_mode, st_birthtime=born)

    monkeypatch.setattr(Path, "stat", on_another_disk)
    assert refused(BOT_AGENT, repo)


def test_a_folder_that_doesnt_say_when_it_was_made_is_asked_about_each_time(repo, monkeypatch, own_cache):
    monkeypatch.setattr(agreed, "_made", lambda *folder: None)
    command = CommandAgent.model_validate(COMMAND)
    for agent in (BOT_AGENT, command):
        said = refused(agent, repo)
        assert said and "can't remember your answer" in str(said) and "asks once" not in str(said)
        assert said.shown["remembered"] is False
        agreed.check(agent, repo, said.shown["agree"])
        assert refused(agent, repo)
    agreed.check(BOT_AGENT, repo, None, agree_folder=True)
    agreed.keep(command, repo, command.runs_in(repo))
    assert refused(BOT_AGENT, repo) and refused(command, repo)
    assert not (own_cache / "gg-eval" / "agreed").exists()


def test_an_address_is_remembered_whatever_the_folder_says(repo, monkeypatch):
    monkeypatch.setattr(agreed, "_made", lambda *folder: None)
    address = HttpAgent.model_validate(HTTP)
    said = refused(address, repo)
    assert said and "remembered" not in said.shown
    agreed.check(address, repo, said.shown["agree"])
    assert not refused(address, repo)


def test_a_wrong_code_is_refused_even_where_nothing_would_be_asked(repo, monkeypatch):
    agreed.check(BOT_AGENT, repo, None, agree_folder=True)
    wrong = "0" * 32
    assert refused(BOT_AGENT, repo, wrong) and refused(BOT_AGENT, repo, wrong, agree_folder=True)
    monkeypatch.setattr(claude_codex, "PLATFORM", "win32")
    claude = ClaudeCodeAgent.model_validate(CLAUDE)
    assert not refused(claude, repo) and not refused(claude, repo, None, agree_folder=True)
    with pytest.raises(AgentError, match="claude needs no agreement here. Leave out --agree."):
        agreed.check(claude, repo, wrong)


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs a folder that can't be read")
def test_agreements_that_cant_be_read_are_none(repo, own_cache):
    command, address = CommandAgent.model_validate(COMMAND), HttpAgent.model_validate(HTTP)
    agreed.check(BOT_AGENT, repo, None, agree_folder=True)
    agreed.keep(command, repo, command.runs_in(repo))
    agreed.keep(address, repo, None)
    kept = own_cache / "gg-eval" / "agreed"
    kept.chmod(0)
    try:
        assert all(refused(agent, repo) for agent in (BOT_AGENT, command, address))
    finally:
        kept.chmod(0o700)
    assert not any(refused(agent, repo) for agent in (BOT_AGENT, command, address))


def link_to(folder: Path, link: Path) -> None:
    if link.is_symlink():
        link.unlink()
    try:
        link.symlink_to(folder, target_is_directory=True)
    except OSError:
        pytest.skip("This system won't make links.")


def test_a_folder_outside_that_an_agent_runs_in_is_named_and_agreed_to_as_well(repo, tmp_path):
    outside, other, link = project(tmp_path / "outside"), project(tmp_path / "other"), repo / "link"
    link_to(outside, link)
    agents = [PYTHON, PYTHON | {"name": "linked", "folder": "link"}]
    (repo / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": agents}), encoding="utf-8")
    said = gg_eval("try", repo, "linked").stderr
    assert "runs code from my-project and outside on this computer" in said
    assert str(repo.resolve()) in said and str(outside.resolve()) in said and "--agree-folder" not in said
    event = asked("try", repo, "linked")
    assert (event["code_from"], event["also_from"]) == (str(repo.resolve()), str(outside.resolve()))

    # The option names only --repo, and a yes to each folder alone isn't one to both.
    agreed.check(BOT_AGENT, outside, None, agree_folder=True)
    assert asked("try", repo, "linked", "--agree-folder") == event
    assert gg_eval("try", repo, "bot").exit_code == 0
    assert asked("try", repo, "linked") == event and not started(outside)
    assert gg_eval("try", repo, "linked", f"--agree={event['agree']}").stdout == "4\n"
    assert started(outside) and gg_eval("try", repo, "linked").exit_code == 0

    link_to(other, link)
    now = asked("try", repo, "linked")
    assert now["also_from"] == str(other.resolve())
    assert asked("try", repo, "linked", f"--agree={event['agree']}") == now and not started(other)


@pytest.mark.parametrize("how", ["run", "try"])
def test_a_folder_that_isnt_there_is_an_error_and_not_a_question(repo, tmp_path, small_eval, how):
    outside = tmp_path / "outside"
    link_to(outside, repo / "link")
    agents = [PYTHON | {"folder": "link"}, LANGGRAPH | {"folder": "gone"}]
    (repo / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": agents}), encoding="utf-8")
    for agent, folder in (("bot", "link"), ("graph", "gone")):
        for args in ([], ["--json", "--progress"], ["--agree-folder"]):
            said = gg_eval(how, repo, agent, *args)
            assert said.exit_code == 1 and said.stdout == ""
            assert said.stderr == f"{agent} is set to run in {folder}, which isn't a folder in {repo.resolve()}.\n"
    assert refused(BOT_AGENT, repo)
    project(outside)
    assert asked(how, repo, "bot", "--agree-folder")["also_from"] == str(outside.resolve())


def test_a_link_that_leads_elsewhere_since_the_yes_starts_nothing(repo, tmp_path, monkeypatch):
    outside, inside, link = project(tmp_path / "outside"), project(repo / "inside"), repo / "link"
    link_to(inside, link)
    agents = [PYTHON | {"folder": "link"}]
    (repo / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": agents}), encoding="utf-8")
    check = agreed.check

    def then_elsewhere(*args, **more):
        try:
            return check(*args, **more)
        finally:
            link_to(outside, link)

    monkeypatch.setattr(agreed, "check", then_elsewhere)
    said = gg_eval("try", repo, "bot", "--agree-folder")
    assert said.exit_code == 1 and "isn't the folder that you agreed to any more" in said.stderr
    assert not started(outside) and not started(inside)
