import contextlib
import json
import os
import sys
import weakref
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from gg_eval import find, find_python
from gg_eval.agents import AgentError, ClaudeCodeAgent, LangGraphAgent, Launch, _interpreter, load_agents
from gg_eval.cli import app
from gg_eval.find import OutOfReach, Place, _target, add_agents, by_hand, find_agents, identity, remove_agents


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
        ClaudeCodeAgent(name="claude-code", type="claude-code"),
    ]
    assert not found.listed and not found.problems


def test_skips_installed_code(tmp_path):
    folders = ["node_modules/x", ".cache", "env/lib", "lib/site-packages/x"]
    write(tmp_path, {f"{f}/langgraph.json": graphs(agent="a.py:graph") for f in folders} | {"env/pyvenv.cfg": ""})
    assert find_agents(tmp_path).new == []


def test_says_what_it_cannot_use_and_goes_on(tmp_path):
    odd = {"chat": "./chat.ts:graph", "old": "./chat.cjs", "bare": "a.py", "team:faq": "a.py:graph"}
    files = {"a": "{", "b": '{"graphs": []}', "c": graphs(**odd, agent="a.py:graph")}
    write(tmp_path, {f"{folder}/langgraph.json": text for folder, text in files.items()})
    found = find_agents(tmp_path)
    assert [a.name for a in found.new] == ["agent"]
    said = ["a/langgraph.json", "b/langgraph.json", "chat in c", "old in c", "bare in c", "team:faq in c"]
    assert len(found.problems) == len(said)
    assert all(words in problem for words, problem in zip(said, found.problems, strict=True))
    assert "JavaScript" in found.problems[2] and "JavaScript" in found.problems[3]


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_links(tmp_path):
    write(tmp_path, {"repo/CLAUDE.md": "x"})
    repo = tmp_path / "repo"
    (repo / "langgraph.json").symlink_to(tmp_path / "gone")
    (repo / "gg-eval.yaml").symlink_to(tmp_path / "elsewhere.yaml")
    found = find_agents(repo)
    assert [a.name for a in found.new] == ["claude-code"] and "langgraph.json" in found.problems[0]
    with pytest.raises(AgentError, match="is a link"):
        add_agents(repo, ["claude-code"])
    assert not (tmp_path / "elsewhere.yaml").exists()


def test_add_only_appends(tmp_path):
    before = b"agents:\r\n- {name: a, type: claude-code, model: m}\r\n\r\n"
    (tmp_path / "gg-eval.yaml").write_bytes(before)
    write(tmp_path, {"langgraph.json": graphs(agent="a.py:graph")})
    add_agents(tmp_path, ["agent"])
    after = (tmp_path / "gg-eval.yaml").read_bytes()
    assert after.startswith(before) and after.count(b"\n") == after.count(b"\r\n")
    assert [a.name for a in load_agents(tmp_path)] == ["a", "agent"]


OURS = """\
# Ours
agents:
  # For customers
  - name: support # the old one
    type: python
    about: |
      Answers customers.

      - name: not an agent

  # For us
  - {name: triage, type: claude-code, model: m} # quick
  -   type: python
      name: last
      entry: "bot:answer" # one line

# The end
"""


@pytest.mark.parametrize(
    ("name", "gone"),
    [
        ("support", OURS[OURS.index("  - name: support") : OURS.index("\n  # For us")]),
        ("triage", "  - {name: triage, type: claude-code, model: m} # quick\n"),
        ("last", OURS[OURS.index("  -   type") : OURS.index("\n# The end")]),
    ],
)
@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
def test_remove_keeps_every_other_line(tmp_path, name, gone, line_end):
    ours = OURS.replace("    about: |", "    entry: bot:answer\n    about: |")
    gone = gone.replace("    about: |", "    entry: bot:answer\n    about: |")
    file = tmp_path / "gg-eval.yaml"
    file.write_bytes(ours.replace("\n", line_end).encode())
    remove_agents(tmp_path, [name])
    assert gone in ours
    assert file.read_bytes() == ours.replace(gone, "").replace("\n", line_end).encode()
    assert [a.name for a in load_agents(tmp_path)] == [n for n in ("support", "triage", "last") if n != name]
    assert [f.name for f in tmp_path.iterdir()] == ["gg-eval.yaml"]


def test_one_can_be_picked_again_once_all_are_removed(tmp_path):
    before = "agents: # ours\n  - name: agent\n    type: langgraph\n    graph: agent"
    write(tmp_path, {"gg-eval.yaml": before, "langgraph.json": graphs(agent="a.py:graph"), "CLAUDE.md": "x"})
    repo = ["--repo", str(tmp_path)]
    assert CliRunner().invoke(app, ["remove", "agent", *repo]).exit_code == 0
    assert (tmp_path / "gg-eval.yaml").read_text() == "agents: # ours\n"
    found = find_agents(tmp_path)
    assert found.listed == [] and [a.name for a in found.new] == ["agent", "claude-code"]
    add_agents(tmp_path, ["claude-code"])
    assert [a.name for a in load_agents(tmp_path)] == ["claude-code"]


@pytest.mark.parametrize(
    "before",
    [
        "agents: [{name: bot, type: python, entry: 'bot:answer'}, {name: b, type: python, entry: 'b:b'}]\n",
        # The other one is made from it.
        "agents:\n  - &bot\n    name: bot\n    type: python\n    entry: b:b\n  - <<: *bot\n    name: b\n",
        "agents:\n  - name: bot\n    type: python\n    entry: &e b:b\n  - name: b\n    type: python\n    entry: *e\n",
        "agents:\n  - # ours\n    name: bot\n    type: python\n    entry: b:b\n",
    ],
)
def test_remove_leaves_a_file_it_cannot_take_one_out_of_alone(tmp_path, before):
    write(tmp_path, {"gg-eval.yaml": before})
    result = CliRunner().invoke(app, ["remove", "bot", "--repo", str(tmp_path)])
    assert result.exit_code == 1 and "unchanged" in result.output
    assert (tmp_path / "gg-eval.yaml").read_text() == before


def test_remove_from_a_list_in_brackets(tmp_path):
    before = "agents: [\n  {name: bot, type: python, entry: 'b:b'},\n  {name: b, type: python, entry: 'b:b'},\n]\n"
    write(tmp_path, {"gg-eval.yaml": before})
    remove_agents(tmp_path, ["bot"])
    assert (tmp_path / "gg-eval.yaml").read_text() == before.replace("  {name: bot, type: python, entry: 'b:b'},\n", "")


def test_remove_says_why_it_did_not(tmp_path, monkeypatch):
    before = "agents:\n  - name: bot\n    type: python\n    entry: bot:answer\n"
    write(tmp_path, {"gg-eval.yaml": before})
    file = tmp_path / "gg-eval.yaml"
    with pytest.raises(AgentError, match="No agent called other"):
        remove_agents(tmp_path, ["bot", "other"])
    with monkeypatch.context() as m, pytest.raises(AgentError, match="changed just now"):
        # Someone saves the file while the agent is taken out of it.
        m.setattr("shutil.copymode", lambda *_: file.write_text(before + "# mine\n"))
        remove_agents(tmp_path, ["bot"])
    assert file.read_text() == before + "# mine\n" and [f.name for f in tmp_path.iterdir()] == ["gg-eval.yaml"]


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can write a read-only file")
def test_remove_leaves_a_read_only_file_alone(tmp_path):
    before = "agents:\n  - name: bot\n    type: python\n    entry: bot:answer\n"
    write(tmp_path, {"gg-eval.yaml": before})
    (tmp_path / "gg-eval.yaml").chmod(0o444)
    with pytest.raises(AgentError, match="Can't write .*read-only"):
        remove_agents(tmp_path, ["bot"])
    assert (tmp_path / "gg-eval.yaml").read_text() == before


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_remove_does_not_write_through_a_link(tmp_path):
    before = "agents:\n  - name: bot\n    type: python\n    entry: bot:answer\n"
    write(tmp_path, {"ours.yaml": before})
    (tmp_path / "gg-eval.yaml").symlink_to("ours.yaml")
    with pytest.raises(AgentError, match="is a link"):
        remove_agents(tmp_path, ["bot"])
    assert (tmp_path / "ours.yaml").read_text() == before


def test_says_where_each_agent_is(tmp_path):
    agents = "agents:\n  - name: bot\n    type: python\n    entry: support.bot:answer\n"
    agents += "  - name: gone\n    type: python\n    entry: gone:answer\n"
    write(
        tmp_path,
        {
            "gg-eval.yaml": agents,
            "src/support/bot.py": "def answer(question): ...\n",
            "apps/langgraph.json": graphs(chat="./chat/graph.py:graph", elsewhere="installed.graph:graph"),
            "apps/chat/graph.py": "graph = None\n",
            ".claude/skills/s/SKILL.md": "s",
        },
    )
    assert {name: place.file for name, place in find_agents(tmp_path).places.items()} == {
        "bot": "src/support/bot.py",
        "chat": "apps/chat/graph.py",
        "elsewhere": "apps/langgraph.json",
        "claude-code": ".claude/skills/s/SKILL.md",
    }


def test_tells_examples_from_the_agents_that_people_use(tmp_path):
    examples = [
        "examples/a.py",
        "langgraph-examples/b/agent.py",
        "Playground/c.py",
        "lib/__fixtures__/d.py",
        "e_example.py",
        "demo_f.py",
        "legacy/g.py",
        "old_docs/h.py",
        "bot/evals/i.py",
        "legacy_j.py",
    ]
    real = ["support/agent.py", "test-writer/agent.py", "sample-tracker/agent.py", "latest/g.py", "docs_agent.py"]
    write(tmp_path, dict.fromkeys(examples + real, DEEP_AGENT))
    found = find_agents(tmp_path)
    assert {p.file for p in found.places.values() if p.example} == set(examples)
    assert {found.places[a.name].file for a in found.new if found.sure(a.name)} == set(real)
    assert found.unsure == {}


def test_tells_a_worktree_from_its_repository(tmp_path):
    write(
        tmp_path,
        {
            "shop/agent.py": DEEP_AGENT,
            "shop-fix/.git": f"gitdir: {tmp_path / 'shop/.git/worktrees/shop-fix'}\n",
            "shop-fix/bots/agent.py": DEEP_AGENT,
            "shop/trees/new/.git": "gitdir: ../../.git/worktrees/new\n",
            "shop/trees/new/agent.py": DEEP_AGENT,
            "bare/.git": "gitdir: /srv/tools.git/worktrees/bare\n",
            "bare/agent.py": DEEP_AGENT,
            "module/.git": "gitdir: ../.git/modules/module\n",
            "module/agent.py": DEEP_AGENT,
        },
    )
    found = find_agents(tmp_path)
    places = found.places.values()
    assert {found.places[a.name].worktree for a in found.new if found.sure(a.name)} == {None}
    assert {p.file: p.worktree for p in places} == {
        "shop/agent.py": None,
        "shop-fix/bots/agent.py": ("shop-fix", "shop"),
        "shop/trees/new/agent.py": ("shop/trees/new", "shop"),
        "bare/agent.py": ("bare", "tools"),
        "module/agent.py": None,
    }
    assert Place("module/agent.py") in places


def test_folder_stays_inside_the_repository():
    def folder(value: str) -> str:
        return LangGraphAgent(name="a", type="langgraph", graph="g", folder=value).folder

    assert folder("apps/old/../support/") == "apps/support"
    for outside in ("../other", "apps/../../other", "/etc"):
        with pytest.raises(ValidationError, match="inside the repository"):
            folder(outside)


@pytest.mark.parametrize(
    ("settings", "model"),
    [
        ('{"model": "opus"}', "opus"),
        ('{"model": "opus[1m]"}', "opus"),
        ("{}", None),
        ("[]", None),
        ("{", None),
    ],
)
def test_claude_code_uses_the_model_the_repository_names(tmp_path, settings, model):
    write(tmp_path, {".claude/settings.json": settings, ".claude/skills/s/SKILL.md": "s"})
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, ClaudeCodeAgent) and agent.model == model


def test_an_agent_is_saved_with_no_model_when_its_repository_names_none(tmp_path):
    write(tmp_path, {"CLAUDE.md": "Be brief."})
    add_agents(tmp_path, ["claude-code"])
    assert "model" not in (tmp_path / "gg-eval.yaml").read_text()
    [agent] = find_agents(tmp_path).listed
    assert isinstance(agent, ClaudeCodeAgent) and agent.model is None


def test_claude_settings_alone_are_not_an_agent(tmp_path):
    write(tmp_path, {".claude/settings.local.json": "{}", ".claude/settings.json": '{"model": "opus"}'})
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


def test_add_says_when_the_file_cannot_be_written(tmp_path):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root can write a read-only file")
    before = "agents:\n  - name: bot\n    type: python\n    entry: bot:answer\n"
    write(tmp_path, {"CLAUDE.md": "Be brief.", "gg-eval.yaml": before})
    (tmp_path / "gg-eval.yaml").chmod(0o444)
    result = CliRunner().invoke(app, ["add", "claude-code", "--repo", str(tmp_path)])
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert "Can't write" in result.output and "- name: claude-code" in result.output
    assert (tmp_path / "gg-eval.yaml").read_text() == before


def test_add_refuses_names_it_did_not_find(tmp_path):
    write(tmp_path, {"CLAUDE.md": "x"})
    with pytest.raises(AgentError, match="Found: claude-code"):
        add_agents(tmp_path, ["claude-code", "other"])
    assert not (tmp_path / "gg-eval.yaml").exists()


def test_add_refuses_a_name_that_has_passed_to_another_agent(tmp_path):
    ours = "agents:\n  - {name: agent, type: python, entry: 'bot:answer'}\n"
    write(tmp_path, {"gg-eval.yaml": ours, "a/bots/agent.py": DEEP_AGENT, "b/bots/agent.py": DEEP_AGENT})
    repo = ["--repo", str(tmp_path)]

    def listed(kind: str) -> dict[str, dict]:
        said = CliRunner().invoke(app, ["find", "--json", *repo]).stdout
        return {a["name"]: a for a in json.loads(said)[kind]}

    meant = listed("new")["bots-agent"]
    assert meant["file"] == "a/bots/agent.py"
    remove_agents(tmp_path, ["agent"])
    assert listed("new")["bots-agent"]["file"] == "b/bots/agent.py"
    before = (tmp_path / "gg-eval.yaml").read_text()
    said = CliRunner().invoke(app, ["add", f"--id={meant['id']}", *repo, "--", "bots-agent"])
    assert said.exit_code == 1 and "bots-agent isn't the agent it was when you chose it" in said.output
    # Neither is saved when one of them is refused.
    now = listed("new")
    assert set(now) == {"agent", "bots-agent"}
    with pytest.raises(AgentError, match="nothing was saved"):
        add_agents(tmp_path, ["agent", "bots-agent"], [now["agent"]["id"], meant["id"]])
    with pytest.raises(AgentError, match="once for each agent"):
        add_agents(tmp_path, ["agent", "bots-agent"], [now["agent"]["id"]])
    assert (tmp_path / "gg-eval.yaml").read_text() == before
    ids = [f"--id={now[name]['id']}" for name in ("agent", "bots-agent")]
    assert CliRunner().invoke(app, ["add", *ids, *repo, "--", "agent", "bots-agent"]).exit_code == 0
    # Saving an agent doesn't make another of it.
    assert {name: a["id"] for name, a in listed("listed").items()} == {name: a["id"] for name, a in now.items()}


def test_an_agent_is_another_when_its_name_leads_elsewhere(tmp_path):
    agent = LangGraphAgent(name="agent", type="langgraph", graph="agent")
    seen = set()
    for leads_to in ("a.py:one", "a.py:two", "b.py:one", "installed.graph:one"):
        write(tmp_path, {"a.py": "one = two = 1\n", "b.py": "one = 1\n", "langgraph.json": graphs(agent=leads_to)})
        seen.add(identity(tmp_path, agent))
    seen.add(identity(tmp_path, agent.model_copy(update={"with_tools": "a.py:build"})))
    assert len(seen) == 5 and identity(tmp_path, agent) in seen


def test_says_what_would_not_come_back_with_a_removed_agent(tmp_path):
    ours = """\
agents:
  - {name: agent, type: langgraph, graph: agent}
  - {name: mine, type: langgraph, graph: 'bot.py:agent', about: Helps., with_tools: 'bot.py:build'}
  - {name: relative, type: langgraph, graph: 'pkg.sub.agent:agent', python_path: [src]}
  - {name: code, type: python, entry: 'bot:answer'}
  - {name: theirs, type: langgraph, graph: 'installed.bot:agent'}
  - {name: one, type: langgraph, graph: 'two.py:agent'}
  - {name: other, type: langgraph, graph: 'two.py:agent', about: The same one.}
  - {name: claude-code, type: claude-code, model: m, web: true}
"""
    files = {
        "gg-eval.yaml": ours,
        "langgraph.json": graphs(agent="graph.py:graph"),
        **{name: DEEP_AGENT for name in ("bot.py", "two.py")},
        "src/pkg/sub/agent.py": f"from ..tools import x\n{DEEP_AGENT}",
        "src/pkg/__init__.py": "",
        "src/pkg/sub/__init__.py": "",
        "CLAUDE.md": "Be brief.",
    }
    found = find_agents(write(tmp_path, files))
    assert found.new == []
    assert {a.name: by_hand(found, a) for a in found.listed} == {
        "agent": [],
        "mine": ["name", "about", "with_tools"],
        "relative": ["name"],
        "code": None,
        "theirs": None,
        # The other one is still listed, so neither would be found.
        "one": None,
        "other": None,
        "claude-code": ["model", "web"],
    }


def test_the_nearest_environment_runs_the_agent(tmp_path):
    agent = LangGraphAgent(name="a", type="langgraph", graph="agent", folder="apps/support")
    write(tmp_path, {".venv/bin/python": "", "apps/support/langgraph.json": "{}"})
    assert _interpreter(agent, tmp_path, Launch([], tmp_path, {})) == str(tmp_path / ".venv/bin/python")
    write(tmp_path, {"apps/support/.venv/bin/python": ""})
    assert _interpreter(agent, tmp_path, Launch([], tmp_path, {})) == str(tmp_path / "apps/support/.venv/bin/python")


def test_commands(tmp_path):
    write(tmp_path, {"app/langgraph.json": graphs(agent="a.py:graph"), "CLAUDE.md": "x"})
    repo = ["--repo", str(tmp_path)]
    result = CliRunner().invoke(app, ["find", *repo])
    assert result.exit_code == 0
    assert "LangGraph, agent in app/langgraph.json" in result.output and "gg-eval add NAME" in result.output
    assert CliRunner().invoke(app, ["add", "agent", *repo]).exit_code == 0
    assert "already in gg-eval.yaml" in CliRunner().invoke(app, ["find", *repo]).output
    assert CliRunner().invoke(app, ["add", "agent", *repo]).exit_code == 1


DEEP_AGENT = "from deepagents import create_deep_agent\nagent = create_deep_agent()\n"


def test_finds_agents_in_python_code(tmp_path):
    write(
        tmp_path,
        {
            "agent.py": DEEP_AGENT,
            "apps/research/pyproject.toml": "",
            "apps/research/src/research/agent.py": DEEP_AGENT.replace("()", "(name='Research Lead')"),
            "apps/research/src/research/graph.py": DEEP_AGENT,
            "apps/research/tests/helpers.py": DEEP_AGENT,
            "apps/research/src/research/test_agent.py": DEEP_AGENT,
            "notes.py": "# create_deep_agent is covered in the docs\n",
        },
    )
    found = find_agents(tmp_path)
    assert found.new == [
        LangGraphAgent(name="agent", type="langgraph", graph="agent.py:agent"),
        LangGraphAgent(
            name="Research-Lead", type="langgraph", graph="src/research/agent.py:agent", folder="apps/research"
        ),
        LangGraphAgent(
            name="graph-agent", type="langgraph", graph="src/research/graph.py:agent", folder="apps/research"
        ),
    ]
    assert found.about["Research-Lead"] == "Deep Agents, agent in apps/research/src/research/agent.py"
    assert not found.problems and not found.out_of_reach

    add_agents(tmp_path, ["agent", "graph-agent"])
    found = find_agents(tmp_path)
    assert [a.name for a in found.listed] == ["agent", "graph-agent"] and [a.name for a in found.new] == [
        "Research-Lead"
    ]


def test_a_graph_named_in_langgraph_json_is_not_found_again_in_its_file(tmp_path):
    # Each file has two graphs: `agent`, which `get` also returns, and the one that `make` returns.
    code = DEEP_AGENT + "def get():\n    return agent\ndef make():\n    return create_deep_agent()\n"
    listed = {"graphs": {"one": "./a.py:make", "two": "pkg.b:get", "three": "c:agent"}, "dependencies": ["lib"]}
    write(
        tmp_path,
        {
            "langgraph.json": json.dumps(listed),
            "a.py": code,
            "src/pkg/b.py": code,
            "lib/c/__init__.py": code,
            "d.py": code,
        },
    )
    found = find_agents(tmp_path)
    graphs = [a.graph for a in found.new if isinstance(a, LangGraphAgent)]
    assert graphs == ["one", "two", "three", "d.py:agent", "d.py:make"]

    # Once saved, an agent isn't found again under any of its names, and the file's other one still is.
    write(tmp_path, {"gg-eval.yaml": "agents:\n- {name: mine, type: langgraph, graph: 'd.py:get'}\n"})
    found = find_agents(tmp_path)
    assert [a.graph for a in found.new if isinstance(a, LangGraphAgent)] == ["one", "two", "three", "d.py:make"]


def test_says_what_python_code_it_cannot_use(tmp_path):
    write(
        tmp_path,
        {
            "cli.py": "from deepagents import create_deep_agent\ndef main():\n    create_deep_agent().invoke(q)\n",
            "template.py": "from deepagents import create_deep_agent\nagent = {% name %}\n",
        },
    )
    found = find_agents(tmp_path)
    assert found.new == [] and found.out_of_reach == [OutOfReach("cli.py", 3, "inside main()", True)]
    assert "template.py" in found.problems[0]

    # The results go to one place, and the problems and advice to another.
    result = CliRunner().invoke(app, ["find", "--repo", str(tmp_path)])
    assert result.stdout.splitlines() == [
        "No agents found that gg-eval can run.",
        "",
        "Code that builds an agent, but not one gg-eval can run as it is:",
        "  cli.py:3  inside main()",
    ]
    assert "template.py" in result.stderr and "write a function" in result.stderr


def test_advice_fits_what_was_found(tmp_path):
    state = "from langgraph.graph import StateGraph\nclass State(TypedDict):\n    n: int\n"
    write(tmp_path, {"flow.py": state + "flow = StateGraph(State).compile()"})
    [where] = find_agents(tmp_path).out_of_reach
    assert (where.file, where.line, where.needs_a_function) == ("flow.py", 4, False) and "`messages`" in where.why
    # A function wouldn't help with this one.
    assert "write a function" not in CliRunner().invoke(app, ["find", "--repo", str(tmp_path)]).stderr

    # The function that the advice asks for is found, so nothing has to be written by hand.
    write(
        tmp_path,
        {"bot.py": "from deepagents import create_deep_agent\ndef build(model):\n    return create_deep_agent()\n"},
    )
    assert "write a function" in CliRunner().invoke(app, ["find", "--repo", str(tmp_path)]).stderr
    with (tmp_path / "bot.py").open("a") as f:
        f.write("def research():\n    return build('a model')\n")
    assert [a.name for a in find_agents(tmp_path).new] == ["research"]


def test_links_and_paths_that_lead_nowhere_are_passed_over(tmp_path):
    repo = write(
        tmp_path / "repo", {"agent.py": DEEP_AGENT, "langgraph.json": '{"graphs": {"a": "bad\\u0000.py:agent"}}'}
    )
    (repo / "loop.py").symlink_to(repo / "loop.py")
    (repo / ".claude").mkdir()
    (repo / ".claude/agents").symlink_to(repo / ".claude/agents")
    found = find_agents(repo)
    assert [a.name for a in found.new] == ["agent"]
    assert found.problems == ["a in langgraph.json doesn't point to a file that gg-eval can load."]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Windows has no named pipes in folders")
def test_a_pipe_in_place_of_a_file_is_not_waited_on(tmp_path):
    write(tmp_path, {"CLAUDE.md": "Be brief.", "app/agent.py": DEEP_AGENT, ".claude/skills/s/SKILL.md": "s"})
    for name in ("langgraph.json", ".claude/settings.json", "app/pipe.py"):
        os.mkfifo(tmp_path / name)
    found = find_agents(tmp_path)
    assert [a.name for a in found.new] == ["agent", "claude-code"]
    assert found.problems == ["Can't read langgraph.json: it isn't a file."]
    saved = "agents:\n  - {name: a, type: langgraph, graph: a}\n"
    found = find_agents(write(tmp_path, {"gg-eval.yaml": saved}))
    assert [a.name for a in found.listed] == ["a"] and "a" not in found.places
    (tmp_path / "gg-eval.yaml").unlink()
    os.mkfifo(tmp_path / "gg-eval.yaml")
    with pytest.raises(AgentError, match="isn't a file"):
        find_agents(tmp_path)


@pytest.mark.parametrize("text", ["agents: 2026-02-31", "agents: " + "[" * 3000])
def test_agents_file_that_yaml_cannot_take(tmp_path, text):
    write(tmp_path, {"gg-eval.yaml": text})
    with pytest.raises(AgentError, match="isn't valid YAML"):
        find_agents(tmp_path)


@pytest.mark.parametrize("settings", ['{"model": "\\ud800"}', '{"model": ' + "[" * 100_000 + "}"])
def test_claude_settings_that_cannot_be_used(tmp_path, settings):
    write(tmp_path, {"CLAUDE.md": "Be brief.", ".claude/settings.json": settings})
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, ClaudeCodeAgent) and agent.model is None


def test_a_graph_that_its_file_does_not_have_is_said_and_does_not_hide_the_rest(tmp_path):
    write(tmp_path, {"langgraph.json": graphs(prod="agent.py:stale", late="lazy.py:agent"), "agent.py": DEEP_AGENT})
    write(tmp_path, {"lazy.py": "def __getattr__(name): ..."})
    found = find_agents(tmp_path)
    assert [(a.name, a.graph) for a in found.new if isinstance(a, LangGraphAgent)] == [
        ("late", "late"),
        ("agent", "agent.py:agent"),
    ]
    assert found.problems == ["prod in langgraph.json points to agent.py:stale, but agent.py has no `stale`."]


@pytest.mark.parametrize("entry", ["../outside/bot:agent", "{outside}/bot:agent", "app/../../outside/bot.py:agent"])
def test_a_graph_is_not_looked_for_outside_the_repository(tmp_path, entry):
    outside = write(tmp_path / "outside", {"bot.py": DEEP_AGENT})
    repo = write(tmp_path / "repo", {"app/x.py": ""})
    assert _target(repo, repo, entry.format(outside=outside.as_posix())) is None
    # The file is found from a repository that it's inside of, so it was where it is that ruled it out.
    assert _target(tmp_path, repo, "app/../../outside/bot.py:agent") == ((outside / "bot.py").resolve(), "agent")


RELATIVE = (
    "from deepagents import create_deep_agent\nfrom {dots}models import model\nagent = create_deep_agent(model)\n"
)
NEAR, FAR = RELATIVE.format(dots="."), RELATIVE.format(dots="..")
LATE = "from deepagents import create_deep_agent\ndef make():\n    from .models import model\n"
LATE += "    return create_deep_agent(model)\n"
EARLY = "from deepagents import create_deep_agent\nimport os\ndef make():\n    if os.environ.get('OFFLINE'):\n"
EARLY += (
    "        return create_deep_agent('offline')\n    from .models import model\n    return create_deep_agent(model)\n"
)


@pytest.mark.parametrize(
    ("files", "graph", "python_path"),
    [
        # A file that Python can load by itself is saved by its path, in a package or not.
        (
            {"pkg/__init__.py": "", "pkg/bots/__init__.py": "", "pkg/bots/bot.py": DEEP_AGENT},
            "pkg/bots/bot.py:agent",
            [],
        ),
        # One with relative imports is a module of its package, as far up as there is an __init__.py.
        ({"pkg/__init__.py": "", "pkg/bots/__init__.py": "", "pkg/bots/bot.py": NEAR}, "pkg.bots.bot:agent", []),
        # Python makes a package of an __init__.py that it loads by its path, so that one stays as it was.
        ({"src/yaml/__init__.py": NEAR}, "src/yaml/__init__.py:agent", []),
        ({"src/pkg/__init__.py": "", "src/pkg/bot.py": NEAR}, "pkg.bot:agent", ["src"]),
        # With no __init__.py, the package is taken to start where the project does, or below `src`.
        ({"loose/bot.py": NEAR}, "loose.bot:agent", []),
        ({"a/loose/bots/bot.py": FAR}, "a.loose.bots.bot:agent", []),
        ({"src/org/bots/bot.py": NEAR}, "org.bots.bot:agent", ["src"]),
        # Everything below `src` is a package, though the __init__.py files stop sooner.
        ({"src/org/bots/__init__.py": "", "src/org/bots/bot.py": NEAR}, "org.bots.bot:agent", ["src"]),
        # Or where the file says it does, by importing its own package by name.
        (
            {"lib/my/team/__init__.py": "", "lib/my/team/bot.py": "import my.team.models\n" + NEAR},
            "my.team.bot:agent",
            ["lib"],
        ),
        (
            {
                "apps/shop/pyproject.toml": "",
                "apps/shop/src/shop/__init__.py": "",
                "apps/shop/src/shop/bot.py": "import shop.models\n" + NEAR,
            },
            "shop.bot:agent",
            ["src"],
        ),
        # Another module would be found by that name first, so one folder more is part of the name.
        ({"org/team/bot.py": "", "src/org/team/bot.py": NEAR}, "src.org.team.bot:agent", []),
        ({"src/pkg/__init__.py": "", "src/pkg/bot.py": NEAR, "pkg.py": ""}, "src.pkg.bot:agent", []),
        ({"src/pkg/__init__.py": "", "src/pkg/bot.py": NEAR, "pkg/data.txt": ""}, "pkg.bot:agent", ["src"]),
        ({"a/json/__init__.py": "", "a/json/bot.py": NEAR}, "a.json.bot:agent", []),
        # No name by which Python would import this file, so it's left as it was.
        ({"json/__init__.py": "", "json/bot.py": NEAR}, "json/bot.py:agent", []),
        ({"my-pkg/__init__.py": "", "my-pkg/bot.py": NEAR}, "my-pkg/bot.py:agent", []),
        ({"pkg/__init__.py": "", "pkg/py.py": NEAR}, "pkg/py.py:agent", []),
        ({"pkg/__init__.py": "", "pkg/bot.py": NEAR, "pkg/bot/__init__.py": ""}, "pkg/bot.py:agent", []),
        ({"bot.py": NEAR}, "bot.py:agent", []),
        # Imports that may not run, or that the file has its own way around, change nothing: it loaded before.
        (
            {
                "pkg/__init__.py": "",
                "pkg/models.py": "",
                "pkg/bot.py": "try:\n    from . import models\nexcept ImportError:\n    import models\n" + DEEP_AGENT,
            },
            "pkg/bot.py:agent",
            [],
        ),
        (
            {"pkg/__init__.py": "", "pkg/bot.py": "if __package__:\n    from .models import model\n" + DEEP_AGENT},
            "pkg/bot.py:agent",
            [],
        ),
        (
            {"pkg/__init__.py": "", "pkg/bot.py": DEEP_AGENT + "def helper():\n    from .models import model\n"},
            "pkg/bot.py:agent",
            [],
        ),
        (
            {
                "scripts/settings.py": "",
                "scripts/bot.py": "try:\n    import settings\nexcept ImportError:\n    settings = None\n" + DEEP_AGENT,
            },
            "scripts/bot.py:agent",
            [],
        ),
        # A function that is the agent makes its own imports before gg-eval has the agent.
        (
            {
                "pkg/__init__.py": "",
                "pkg/bot.py": LATE,
            },
            "pkg.bot:make",
            [],
        ),
        # A file of the package's name next to it is what Python would take.
        ({"agents.py": "", "agents/bot.py": NEAR}, "agents/bot.py:agent", []),
        ({"pkg/__init__.py": "", "pkg/agents.py": "", "pkg/agents/bot.py": NEAR}, "pkg/agents/bot.py:agent", []),
        # Nothing is added for what a file imports by name: what Python finds for a name can't be told from here.
        (
            {"src/org/team/bot.py": "import org.team.models\n" + DEEP_AGENT, "src/org/team/models.py": ""},
            "src/org/team/bot.py:agent",
            [],
        ),
        ({"scripts/bot.py": "import tools\n" + DEEP_AGENT, "scripts/tools.py": ""}, "scripts/bot.py:agent", []),
        (
            {"src/pkg/__init__.py": "", "src/pkg/bot.py": "import t\n" + NEAR, "src/pkg/t.py": ""},
            "pkg.bot:agent",
            ["src"],
        ),
        # A file named like a package that is installed, which its folder would put first.
        (
            {"examples/langgraph.py": "import langgraph.graph\nimport nearby\n" + DEEP_AGENT, "examples/nearby.py": ""},
            "examples/langgraph.py:agent",
            [],
        ),
        # A file that sees to its own package, or to where Python looks, may have loaded before.
        (
            {
                "app/bots/__init__.py": "",
                "app/bots/bot.py": "if not __package__:\n    __package__ = 'app.bots'\n" + NEAR,
            },
            "app/bots/bot.py:agent",
            [],
        ),
        (
            {"pkg/__init__.py": "", "pkg/bot.py": "import sys\nsys.path.append('src')\n" + NEAR},
            "pkg/bot.py:agent",
            [],
        ),
        # One that the agent comes out of does too, in a class or not.
        (
            {
                "pkg/__init__.py": "",
                "pkg/bot.py": "from deepagents import create_deep_agent\nclass Bot:\n    def __init__(self):\n"
                "        self.graph = self.make()\n    def make(self):\n        from .models import model\n"
                "        return create_deep_agent(model)\n",
            },
            "pkg.bot:Bot.graph",
            [],
        ),
        ({"pkg/__init__.py": "", "pkg/bot.py": LATE + "agent = make()\n"}, "pkg.bot:agent", []),
        ({"pkg/__init__.py": "", "pkg/bot.py": LATE + "def main():\n    return make()\n"}, "pkg.bot:main", []),
        # Unless something else may be the agent.
        (
            {"pkg/__init__.py": "", "pkg/bot.py": LATE + "agent = make() if __package__ else None\n"},
            "pkg/bot.py:agent",
            [],
        ),
        ({"pkg/__init__.py": "", "pkg/bot.py": EARLY + "agent = make()\n"}, "pkg/bot.py:agent", []),
        # A function that may hand back an agent before it gets to its import.
        ({"pkg/__init__.py": "", "pkg/bot.py": EARLY}, "pkg/bot.py:make", []),
        # A package of the same name in `src` isn't this one, which Python finds first.
        ({"sales/bot.py": NEAR, "src/sales/__init__.py": ""}, "sales.bot:agent", []),
        # The file's folder would put a file of the package's name before the package.
        ({"src/chat/chat.py": "import utils\n" + NEAR, "src/chat/utils.py": ""}, "chat.chat:agent", ["src"]),
        # A name too long to look for.
        ({"scripts/bot.py": f"import {'x' * 2048}\n" + DEEP_AGENT}, "scripts/bot.py:agent", []),
    ],
)
def test_how_an_agent_is_saved_follows_from_what_it_imports(tmp_path, files, graph, python_path):
    write(tmp_path, files)
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, LangGraphAgent) and (agent.graph, agent.python_path) == (graph, python_path)
    # Once it's saved, it isn't found again.
    add_agents(tmp_path, [agent.name])
    assert find_agents(tmp_path).new == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows doesn't close a folder this way")
def test_a_folder_that_cannot_be_looked_into_does_not_stop_the_search(tmp_path):
    write(tmp_path, {"pkg/__init__.py": "", "pkg/bot.py": NEAR, "pkg/bot/x.txt": ""})
    (tmp_path / "pkg/bot").chmod(0)
    try:
        [agent] = find_agents(tmp_path).new
    finally:
        (tmp_path / "pkg/bot").chmod(0o755)
    # Which of the two depends on whether the Python that gg-eval runs on says the folder can't be read.
    assert isinstance(agent, LangGraphAgent) and agent.graph in ("pkg/bot.py:agent", "pkg.bot:agent")


def test_a_package_that_langgraph_json_names_is_the_installed_one_in_src(tmp_path):
    # Python takes the package in `src`, which is installed, before the folder of the same name beside it.
    files = {"support/bot.py": "from src.support.bot import agent\n", "src/support/__init__.py": ""}
    write(tmp_path, files | {"src/support/bot.py": DEEP_AGENT, "langgraph.json": graphs(prod="support.bot:agent")})
    assert [a.name for a in find_agents(tmp_path).new] == ["prod"]


def test_a_link_out_of_the_repository_is_not_looked_into_for_a_module(tmp_path):
    outside = write(tmp_path / "outside", {"notes.txt": ""})
    repo = write(tmp_path / "repo", {"scripts/bot.py": "import tools\n" + DEEP_AGENT, "scripts/tools.py": ""})
    (repo / "tools").symlink_to(outside, target_is_directory=True)
    [before] = find_agents(repo).new
    write(outside, {"code.py": ""})
    [after] = find_agents(repo).new
    # Python would follow the link, so it's taken to find `tools` there, whatever is in it.
    assert isinstance(before, LangGraphAgent) and before == after and before.python_path == []


def test_a_package_starts_below_the_folder_with_the_project(tmp_path):
    files = {"apps/api/pyproject.toml": "", "apps/api/__init__.py": "", "apps/__init__.py": ""}
    write(tmp_path, files | {"apps/api/pkg/__init__.py": "", "apps/api/pkg/bot.py": NEAR})
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, LangGraphAgent)
    assert (agent.folder, agent.graph, agent.python_path) == ("apps/api", "pkg.bot:agent", [])
    # Unless the file is right where the project starts, which is then its package.
    write(tmp_path, {"apps/api/pkg/bot.py": "", "apps/api/bot.py": NEAR})
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, LangGraphAgent)
    assert (agent.folder, agent.graph, agent.python_path) == ("apps/api", "api.bot:agent", [".."])


def test_python_path_stays_inside_the_repository():
    def agent(folder: str, python_path: list[str]) -> LangGraphAgent:
        return LangGraphAgent(name="a", type="langgraph", graph="g", folder=folder, python_path=python_path)

    assert agent("apps/api", ["src", "../shared"]).python_path == ["src", "../shared"]
    for outside in (["../../.."], ["/etc"], ["src", "../../../other"]):
        with pytest.raises(ValidationError, match="inside the repository"):
            agent("apps/api", outside)


def test_python_path_does_not_follow_a_link_out_of_the_repository(tmp_path):
    outside = write(tmp_path / "outside", {"bot.py": ""})
    repo = write(tmp_path / "repo", {"apps/api/x.py": ""})
    (repo / "apps/api/link").symlink_to(outside, target_is_directory=True)
    agent = LangGraphAgent(name="a", type="langgraph", graph="bot:agent", folder="apps/api", python_path=["link"])
    with pytest.raises(AgentError, match="doesn't lead into the repository"):
        agent.connect(repo)
    # A link that leads to itself is refused, or leads nowhere, depending on the Python. Neither is a crash.
    (repo / "apps/api/loop").symlink_to(repo / "apps/api/loop")
    with contextlib.suppress(AgentError):
        agent.model_copy(update={"python_path": ["loop"]}).connect(repo)


def test_a_package_that_hides_another_of_its_name_is_not_taken_for_it(tmp_path):
    # Python stops at the first `pkg`, which has no `agent`, so the graph by that name can't be this file's.
    listed = {"graphs": {"prod": "pkg.agent:agent"}, "dependencies": ["lib"]}
    files = {"pkg/__init__.py": "", "lib/pkg/__init__.py": "", "lib/pkg/agent.py": DEEP_AGENT}
    write(tmp_path, files | {"langgraph.json": json.dumps(listed)})
    graphs = [a.graph for a in find_agents(tmp_path).new if isinstance(a, LangGraphAgent)]
    assert graphs == ["prod", "lib/pkg/agent.py:agent"]


def test_files_outside_the_repository_are_not_read(tmp_path, monkeypatch):
    real_read, real_open = Path.read_bytes, Path.open
    outside = write(tmp_path / "outside", {"langgraph.json": graphs(secret="a.py:graph"), "gg-eval.yaml": "agents: []"})
    write(outside, {"settings.json": '{"model": "theirs"}'})
    repo = write(tmp_path / "repo", {"app/CLAUDE.md": "", "CLAUDE.md": "Be brief."})
    (repo / "app/langgraph.json").symlink_to(outside / "langgraph.json")
    # The folder is the link, and the file in it is an ordinary one.
    (repo / ".claude").symlink_to(outside)
    found = find_agents(repo)
    assert [a.name for a in found.new] == ["claude-code"] and found.about["claude-code"] == "Claude Code"
    assert found.problems == ["Didn't read app/langgraph.json: it's a link to a file outside the repository."]

    # Nor is anything outside looked at for a graph that says it is there.
    write(outside, {"bot.py": "agent = None"})
    (repo / "app/langgraph.json").unlink()
    write(repo, {"app/langgraph.json": graphs(out="../../outside/bot.py:missing")})
    looked_at = []
    monkeypatch.setattr(Path, "read_bytes", lambda path: looked_at.append(path) or real_read(path))
    monkeypatch.setattr(
        Path, "open", lambda path, *how, **more: looked_at.append(path) or real_open(path, *how, **more)
    )
    assert [a.name for a in find_agents(repo).new] == ["out", "claude-code"]
    assert looked_at and not [path for path in looked_at if outside in path.resolve().parents]
    monkeypatch.undo()
    (repo / "app/langgraph.json").unlink()
    (repo / "app/langgraph.json").symlink_to(outside / "langgraph.json")

    (repo / "gg-eval.yaml").symlink_to(outside / "gg-eval.yaml")
    with pytest.raises(AgentError, match="outside the repository"):
        find_agents(repo)

    # A link that stays inside is the repository's own file.
    (repo / "app/langgraph.json").unlink()
    (repo / "gg-eval.yaml").unlink()
    write(repo, {"shared/langgraph.json": graphs(agent="a.py:graph")})
    (repo / "app/langgraph.json").symlink_to(repo / "shared/langgraph.json")
    assert [a.name for a in find_agents(repo).new] == ["agent", "shared-agent", "claude-code"]


def test_an_agent_runs_from_the_folder_with_its_own_environment(tmp_path):
    write(tmp_path, {"apps/research/agent.py": DEEP_AGENT, "apps/research/.venv/pyvenv.cfg": ""})
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, LangGraphAgent) and (agent.folder, agent.graph) == ("apps/research", "agent.py:agent")


def test_names_can_be_given_to_add(tmp_path):
    write(
        tmp_path,
        {
            "x/agent.py": DEEP_AGENT,
            "-demo/agent.py": DEEP_AGENT,
            "langgraph.json": graphs(**{"-a": "a.py:g", "agent": "a.py:h"}),
        },
    )
    names = [a.name for a in find_agents(tmp_path).new]
    assert names == ["a", "agent", "demo-agent", "x-agent"]
    assert CliRunner().invoke(app, ["add", *names, "--repo", str(tmp_path)]).exit_code == 0


def test_a_graph_that_cannot_be_used_does_not_hide_the_rest_of_its_file(tmp_path):
    write(tmp_path, {"langgraph.json": graphs(**{"chat:bad": "./a.py:agent"}), "a.py": DEEP_AGENT})
    assert [a.graph for a in find_agents(tmp_path).new if isinstance(a, LangGraphAgent)] == ["a.py:agent"]


def test_a_module_is_looked_for_where_python_would_find_it(tmp_path):
    listed = {"graphs": {"bot": "bot:agent", "tool": "tool:agent"}, "dependencies": ["lib"]}
    files = {"src/bot.py": DEEP_AGENT, "lib/bot.py": DEEP_AGENT, "tool.py": DEEP_AGENT, "tool/__init__.py": DEEP_AGENT}
    write(tmp_path, files | {"langgraph.json": json.dumps(listed)})
    graphs = [a.graph for a in find_agents(tmp_path).new if isinstance(a, LangGraphAgent)]
    # In a folder that langgraph.json adds before one that only an installed project has, and a package before a file.
    assert graphs == ["bot", "tool", "tool.py:agent", "src/bot.py:agent"]


def test_a_graph_saved_by_its_file_is_not_offered_again_by_its_name(tmp_path):
    saved = "agents:\n- {name: mine, type: langgraph, graph: 'bot.py:agent'}\n"
    write(
        tmp_path,
        {"langgraph.json": graphs(prod="bot.py:agent", bad="bot.py:"), "bot.py": DEEP_AGENT, "gg-eval.yaml": saved},
    )
    found = find_agents(tmp_path)
    assert found.new == [] and "bad in langgraph.json doesn't name a variable" in found.problems[0]


def test_agents_file_that_is_not_text(tmp_path):
    (tmp_path / "gg-eval.yaml").write_bytes(b"agents: \xff")
    with pytest.raises(AgentError, match="UTF-8"):
        find_agents(tmp_path)
    (tmp_path / "gg-eval.yaml").unlink()
    (tmp_path / "gg-eval.yaml").mkdir()
    with pytest.raises(AgentError, match="gg-eval.yaml isn't a file"):
        find_agents(tmp_path)


def test_graphs_gg_eval_cannot_place_are_each_their_own(tmp_path):
    # Both are in packages that are installed somewhere else, so neither is known to be the other.
    saved = "agents:\n- {name: mine, type: langgraph, graph: 'theirs.a:agent'}\n"
    write(tmp_path, {"langgraph.json": graphs(other="theirs.b:agent"), "gg-eval.yaml": saved})
    assert [a.name for a in find_agents(tmp_path).new] == ["other"]


def test_a_package_is_found_before_a_folder_of_the_same_name(tmp_path):
    listed = {"graphs": {"bot": "pkg.bot:agent"}, "dependencies": ["lib"]}
    files = {"pkg/bot.py": DEEP_AGENT, "lib/pkg/__init__.py": "", "lib/pkg/bot.py": DEEP_AGENT}
    write(tmp_path, files | {"langgraph.json": json.dumps(listed)})
    graphs = [a.graph for a in find_agents(tmp_path).new if isinstance(a, LangGraphAgent)]
    assert graphs == ["bot", "pkg/bot.py:agent"]


def test_skips_a_folder_that_fails_while_it_is_listed(tmp_path, monkeypatch):
    import errno

    write(tmp_path, {"good/agent.py": "x = 1\n", "icloud/a.py": "x = 1\n"})
    real = os.scandir

    class Failing:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def __iter__(self):
            return self

        def __next__(self):
            raise OSError(errno.EDEADLK, "Resource deadlock avoided")

    def scandir(path):
        return Failing() if Path(path).name == "icloud" else real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    found = find_agents(tmp_path)
    assert found.skipped == ["icloud"]


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs permissions"
)
def test_skips_a_folder_it_may_not_read(tmp_path):
    write(tmp_path, {"locked/a.py": "x = 1\n", "open/b.py": "x = 1\n"})
    (tmp_path / "locked").chmod(0)
    try:
        found = find_agents(tmp_path)
    finally:
        (tmp_path / "locked").chmod(0o700)
    assert found.skipped == ["locked"]


def test_says_what_it_skipped(tmp_path, monkeypatch):
    import errno

    write(tmp_path, {"a/a.py": "x = 1\n"})
    real = os.scandir

    def scandir(path):
        if Path(path).name == "a":
            raise OSError(errno.EDEADLK, "Resource deadlock avoided")
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    text = CliRunner().invoke(app, ["find", "--repo", str(tmp_path)])
    assert text.exit_code == 0 and "Skipped 1 folder or file it couldn't read, e.g. a." in text.output
    as_json = CliRunner().invoke(app, ["find", "--repo", str(tmp_path), "--json"])
    assert json.loads(as_json.stdout)["skipped"] == ["a"]


def test_refuses_the_home_folder_and_what_holds_it(tmp_path, monkeypatch):
    home = tmp_path / "people" / "me"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for folder in (home, home.parent, Path(home.anchor)):
        result = CliRunner().invoke(app, ["find", "--repo", str(folder)])
        assert result.exit_code == 1
        assert "Choose the folder of the project your agents are in." in result.output
        assert "Traceback" not in result.output
    (home / "project").mkdir()
    assert CliRunner().invoke(app, ["find", "--repo", str(home / "project")]).exit_code == 0


def test_home_is_found_through_a_link_or_another_case(tmp_path, monkeypatch):
    home = tmp_path / "Real" / "me"
    home.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    result = CliRunner().invoke(app, ["find", "--repo", str(link)])
    assert result.exit_code == 1 and "home folder" in result.output
    if (tmp_path / "REAL").exists():  # a case-insensitive filesystem
        result = CliRunner().invoke(app, ["find", "--repo", str(tmp_path / "REAL" / "ME")])
        assert result.exit_code == 1 and "home folder" in result.output


def test_a_missing_home_does_not_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: (_ for _ in ()).throw(RuntimeError("no home"))))
    write(tmp_path, {"a.py": "x = 1\n"})
    assert find_agents(tmp_path).skipped == []


def test_an_unreadable_langgraph_json_is_skipped(tmp_path, monkeypatch):
    write(tmp_path, {"langgraph.json": "{}"})
    real = Path.open

    def opened(self, *args, **more):
        if self.name == "langgraph.json":
            raise OSError(11, None)
        return real(self, *args, **more)

    monkeypatch.setattr(Path, "open", opened)
    found = find_agents(tmp_path)
    assert found.skipped == ["langgraph.json"] and found.problems == []


LACKS = "It has no `messages` in its state, which is where the question goes."
ASKS = "It may stop to ask a person, and nobody is there to answer during an eval."
FLOW = "from langgraph.graph import StateGraph\n{}\ngraph = StateGraph(State).add_node('a', a).compile()\n"
STATE = "class State(TypedDict):\n    topic: str\n"


@pytest.mark.parametrize(
    ("files", "unsure"),
    [
        ({"agent.py": DEEP_AGENT}, {}),
        # Followed through the project's own imports, by name, with a dot, and from a folder next to the project's.
        (
            {
                "langgraph.json": graphs(agent="src/flow/graph.py:graph"),
                "src/flow/graph.py": FLOW.format("from flow.state import State"),
                "src/flow/state.py": STATE,
            },
            {"agent": LACKS},
        ),
        (
            {
                "langgraph.json": graphs(agent="flow/graph.py:graph"),
                "flow/graph.py": FLOW.format("from .state import State"),
                "flow/state/__init__.py": "from .own import State\n",
                "flow/state/own.py": STATE,
            },
            {"agent": LACKS},
        ),
        (
            {
                "langgraph.json": graphs(agent="flow.py:graph"),
                "flow.py": FLOW.format("from langgraph.graph import MessagesState as State\nfrom steps import ask"),
                "steps.py": "from langgraph.types import interrupt\ndef ask(state):\n    interrupt('OK?')\n",
            },
            {"agent": ASKS},
        ),
        # A folder that langgraph.json says to import from as well.
        (
            {
                "langgraph.json": json.dumps({"graphs": {"agent": "flow.py:graph"}, "dependencies": [".", "./shared"]}),
                "flow.py": FLOW.format("from state import State"),
                "shared/state.py": STATE.replace("TypedDict", "Base") + "from base import Base\n",
                "shared/base.py": STATE.replace("State", "Base"),
            },
            {"agent": LACKS},
        ),
    ],
)
def test_says_which_finds_it_is_not_sure_of(tmp_path, files, unsure):
    found = find_agents(write(tmp_path, files))
    assert (len(found.new), found.unsure) == (1, unsure)


def test_only_the_graphs_of_langgraph_json_import_from_its_folders(tmp_path):
    config = json.dumps({"graphs": {"one": "one.py:graph"}, "dependencies": ["./shared"]})
    flow = FLOW.format("from parts import State")
    write(tmp_path, {"langgraph.json": config, "one.py": flow, "two.py": flow, "shared/state.py": STATE})
    write(tmp_path, {"parts.py": "from state import State\n"})
    found = find_agents(tmp_path)
    assert [a.name for a in found.new] == ["one", "graph"] and found.unsure == {"one": LACKS}


def readings(monkeypatch) -> list[int]:
    """How much is held of what was read, in files, each time that another file is."""
    held, there, was = [], weakref.WeakSet(), find_python._Reader

    def reader(*args, **more):
        made = was(*args, **more)
        there.add(made)
        held.append(len(there))
        return made

    monkeypatch.setattr(find_python, "_Reader", reader)
    return held


def test_only_so_much_of_what_is_imported_is_kept_at_once(tmp_path, monkeypatch):
    steps = "".join(f"def step_{n}(state):\n    return state\n" for n in range(50))
    files = {f"steps_{n}.py": steps for n in range(12)}
    imports = "".join(f"from steps_{n} import step_1 as step_{n}\n" for n in range(12))
    write(tmp_path, files | {f"flow_{n}.py": f"{imports}{DEEP_AGENT}" for n in range(3)})
    monkeypatch.setattr(find, "MOST_KEPT", 3 * len(steps))
    held = readings(monkeypatch)
    assert len(find_agents(tmp_path).new) == 3
    # The file of the agent, the 3 kept and the one that is read next. Each is read once, not again for each agent.
    assert max(held) <= 5 and len(held) == 12 + 3


def test_a_class_made_from_itself_across_files_that_are_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(find, "MOST_KEPT", 0)
    write(
        tmp_path, {"flow.py": FLOW.format("from a import State"), "a.py": "from b import Base\nclass State(Base): ..."}
    )
    write(tmp_path, {"b.py": "from a import State\nclass Base(State): ..."})
    held = readings(monkeypatch)
    assert [a.name for a in find_agents(tmp_path).new] == ["graph"]
    assert len(held) < 50


def test_tells_why_an_agent_may_not_be_the_one(tmp_path):
    write(tmp_path, {"examples/one.py": DEEP_AGENT, "fix/.git": "gitdir: /srv/tools.git/worktrees/fix\n"})
    write(tmp_path, {"fix/two.py": DEEP_AGENT.replace("agent =", "other =")})
    told = CliRunner().invoke(app, ["find", "--repo", str(tmp_path)])
    assert "looking for:\n  agent  It's in examples/one.py, which looks like a test, an example or old" in told.stdout
    assert "\n  other  It's in fix, a git worktree of tools.\n" in told.stdout
    assert "`gg-eval propose`, with the same --repo has your Claude Code look for it" in told.stderr


def test_a_state_in_another_file_puts_a_graph_in_code_out_of_reach(tmp_path):
    write(tmp_path, {"flow/graph.py": FLOW.format("from .state import State"), "flow/state.py": STATE})
    found = find_agents(tmp_path)
    assert found.new == [] and [o.why for o in found.out_of_reach] == [f"graph {LACKS[3:-1]}"]


def test_claude_code_is_sure_only_where_there_is_no_code(tmp_path):
    write(tmp_path, {"CLAUDE.md": "Answer in verse.", "notes.txt": "x", "tests/test_a.py": ""})
    assert find_agents(tmp_path).unsure == {}
    # Nor do an ignored file and a test make it a project.
    (tmp_path / ".git").mkdir()
    write(tmp_path, {".gitignore": "made/\nrun.sh.py\n", "made/a.js": "", "run.sh.py": "", "test_bot.py": ""})
    assert find_agents(tmp_path).unsure == {}
    write(tmp_path, {"app/Main.swift": ""})
    found = find_agents(tmp_path)
    assert [a.name for a in found.new] == ["claude-code"] and "working on the code" in found.unsure["claude-code"]
    told = CliRunner().invoke(app, ["find", "--repo", str(tmp_path)])
    assert "\nThese may not be what you're looking for:\n  claude-code  It's Claude Code with" in told.stdout
    assert "`gg-eval propose`, with the same --repo has your Claude Code look for it" in told.stderr
    # Not once there is one to be sure of.
    write(tmp_path, {"agent.py": DEEP_AGENT})
    assert "gg-eval propose" not in CliRunner().invoke(app, ["find", "--repo", str(tmp_path)]).stderr


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_a_state_is_not_followed_out_of_the_repository(tmp_path):
    outside = write(tmp_path / "outside", {"state.py": STATE})
    repo = write(tmp_path / "repo", {"flow/graph.py": FLOW.format("from .state import State")})
    (repo / "flow/state.py").symlink_to(outside / "state.py")
    assert [a.name for a in find_agents(repo).new] == ["graph"]
    write(repo, {"flow/graph.py": FLOW.format("from .....outside.state import State")})
    assert [a.name for a in find_agents(repo).new] == ["graph"]


def test_an_agent_in_a_class_is_called_after_the_class(tmp_path):
    code = "from deepagents import create_deep_agent\nclass Support:\n    def build(self):\n"
    write(tmp_path, {"bot.py": code + "        return create_deep_agent()\n"})
    found = find_agents(tmp_path)
    assert found.new == [LangGraphAgent(name="Support", type="langgraph", graph="bot.py:Support.build")]
    assert found.about == {"Support": "Deep Agents, Support.build in bot.py"}
    id_ = identity(tmp_path, found.new[0])
    assert id_ != identity(tmp_path, found.new[0].model_copy(update={"graph": "bot.py:Support.other"}))
    result = CliRunner().invoke(app, ["add", "Support", "--id", id_, "--repo", str(tmp_path)])
    assert result.exit_code == 0
    found = find_agents(tmp_path)
    assert found.new == [] and [identity(tmp_path, a) for a in found.listed] == [id_]
    assert found.places == {"Support": Place("bot.py")} and by_hand(found, found.listed[0]) == []
    remove_agents(tmp_path, ["Support"])
    assert [identity(tmp_path, a) for a in find_agents(tmp_path).new] == [id_]


@pytest.mark.parametrize(
    "state", ["made/state.py", "tests/state.py", "env/state.py", "flow/test_state.py", "flow/conftest.py"]
)
def test_what_is_not_looked_through_is_not_followed_either(tmp_path, state):
    module = state.removesuffix(".py").replace("/", ".")
    flow = FLOW.format(f"from {module} import State")
    (tmp_path / ".git").mkdir()
    write(tmp_path, {".gitignore": "made/\n", "env/pyvenv.cfg": "", "flow/graph.py": flow, state: STATE})
    # So its state isn't known, which is nothing against it.
    found = find_agents(tmp_path)
    assert [a.name for a in found.new] == ["graph"] and found.unsure == {}
    write(tmp_path, {"langgraph.json": graphs(agent="flow/graph.py:graph")})
    found = find_agents(tmp_path)
    assert [a.name for a in found.new] == ["agent"] and found.unsure == {}
    write(tmp_path, {"flow/graph.py": FLOW.format("from flow.state import State"), "flow/state.py": STATE})
    assert find_agents(tmp_path).unsure == {"agent": LACKS}
