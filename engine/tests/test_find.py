import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gg_eval.agents import AgentError, ClaudeCodeAgent, LangGraphAgent, _interpreter, load_agents
from gg_eval.cli import app
from gg_eval.find import add_agents, find_agents


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def graphs(**entries) -> str:
    return json.dumps({"graphs": entries, "dependencies": ["."], "python_version": "3.12"})


def test_finds_every_graph_and_claude_code(tmp_path):
    write(
        tmp_path,
        {
            "langgraph.json": graphs(agent="./a.py:graph", research={"path": "pkg.research:graph", "description": "d"}),
            "apps/support/langgraph.json": graphs(agent="a.py:graph"),
            "CLAUDE.md": "Be brief.",
        },
    )
    found = find_agents(tmp_path)
    assert found.new == [
        LangGraphAgent(name="agent", type="langgraph", graph="agent"),
        LangGraphAgent(name="research", type="langgraph", graph="research"),
        LangGraphAgent(name="support-agent", type="langgraph", graph="agent", folder="apps/support"),
        ClaudeCodeAgent(name="claude-code", type="claude-code", model="claude-sonnet-5-5"),
    ]
    assert not found.listed and not found.problems


def test_skips_installed_code(tmp_path):
    folders = ["node_modules/x", ".cache", "env/lib", "lib/site-packages/x"]
    write(tmp_path, {f"{f}/langgraph.json": graphs(agent="a.py:graph") for f in folders} | {"env/pyvenv.cfg": ""})
    assert find_agents(tmp_path).new == []


def test_says_what_it_cannot_use_and_goes_on(tmp_path):
    files = {"a": "{", "b": '{"graphs": []}', "c": graphs(chat="./chat.ts:graph", agent="a.py:graph")}
    write(tmp_path, {f"{folder}/langgraph.json": text for folder, text in files.items()})
    found = find_agents(tmp_path)
    assert [a.name for a in found.new] == ["agent"]
    broken, wrong, javascript = found.problems
    assert "a/langgraph.json" in broken and "b/langgraph.json" in wrong and "chat in c/langgraph.json" in javascript


@pytest.mark.parametrize(
    ("settings", "model"),
    [
        ('{"model": "opus"}', "opus"),
        ('{"model": "opus[1m]"}', "opus"),
        ("{}", "claude-sonnet-5-5"),
        ("[]", "claude-sonnet-5-5"),
        ("{", "claude-sonnet-5-5"),
    ],
)
def test_claude_code_uses_the_model_the_repository_names(tmp_path, settings, model):
    write(tmp_path, {".claude/settings.json": settings, ".claude/skills/s/SKILL.md": "s"})
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, ClaudeCodeAgent) and agent.model == model


def test_claude_settings_alone_are_not_an_agent(tmp_path):
    write(tmp_path, {".claude/settings.local.json": "{}"})
    assert find_agents(tmp_path).new == []


def test_add_keeps_the_file_as_it_is(tmp_path):
    before = "# Ours\nagents:\n- name: agent # the old one\n  type: python\n  entry: bot:answer\n"
    write(tmp_path, {"gg-eval.yaml": before, "app/langgraph.json": graphs(agent="a.py:graph"), "CLAUDE.md": "x"})
    assert [a.name for a in find_agents(tmp_path).new] == ["app-agent", "claude-code"]
    add_agents(tmp_path, ["app-agent"])
    assert (tmp_path / "gg-eval.yaml").read_text() == (
        before + "- name: app-agent\n  folder: app\n  type: langgraph\n  graph: agent\n"
    )
    found = find_agents(tmp_path)
    assert [a.name for a in found.listed] == ["agent", "app-agent"]
    assert [a.name for a in found.new] == ["claude-code"]


def test_add_makes_the_file(tmp_path):
    write(tmp_path, {"langgraph.json": graphs(agent="a.py:graph"), "CLAUDE.md": "x"})
    add_agents(tmp_path, ["claude-code", "agent", "agent"])
    assert [a.name for a in load_agents(tmp_path)] == ["claude-code", "agent"]


def test_add_leaves_a_file_it_cannot_extend_alone(tmp_path):
    before = "agents: [{name: bot, type: python, entry: 'bot:answer'}]\n"
    write(tmp_path, {"gg-eval.yaml": before, "CLAUDE.md": "x"})
    with pytest.raises(AgentError, match="- name: claude-code"):
        add_agents(tmp_path, ["claude-code"])
    assert (tmp_path / "gg-eval.yaml").read_text() == before


def test_add_refuses_names_it_did_not_find(tmp_path):
    write(tmp_path, {"CLAUDE.md": "x"})
    with pytest.raises(AgentError, match="Found: claude-code"):
        add_agents(tmp_path, ["claude-code", "other"])
    assert not (tmp_path / "gg-eval.yaml").exists()


def test_the_nearest_environment_runs_the_agent(tmp_path):
    agent = LangGraphAgent(name="a", type="langgraph", graph="agent", folder="apps/support")
    write(tmp_path, {".venv/bin/python": "", "apps/support/langgraph.json": "{}"})
    assert _interpreter(agent, tmp_path) == str(tmp_path / ".venv/bin/python")
    write(tmp_path, {"apps/support/.venv/bin/python": ""})
    assert _interpreter(agent, tmp_path) == str(tmp_path / "apps/support/.venv/bin/python")


def test_commands(tmp_path):
    write(tmp_path, {"app/langgraph.json": graphs(agent="a.py:graph"), "CLAUDE.md": "x"})
    repo = ["--repo", str(tmp_path)]
    result = CliRunner().invoke(app, ["find", *repo])
    assert result.exit_code == 0
    assert "LangGraph, agent in app/langgraph.json" in result.output and "gg-eval add agent" in result.output
    assert CliRunner().invoke(app, ["add", "agent", *repo]).exit_code == 0
    assert "already in gg-eval.yaml" in CliRunner().invoke(app, ["find", *repo]).output
    assert CliRunner().invoke(app, ["add", "agent", *repo]).exit_code == 1
