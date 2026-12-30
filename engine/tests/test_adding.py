import json
import re
import sys

import anyio
import pytest
from typer.testing import CliRunner

from gg_eval import adding
from gg_eval.agents import CommandAgent, HttpAgent, LangGraphAgent, PythonAgent, load_agents, parse_agents
from gg_eval.cli import app

PROMPT = adding.prompt()


def blocks(language: str) -> list[str]:
    return re.findall(rf"```{language}\n(.*?)```", PROMPT, re.DOTALL)


def test_the_command_prints_the_prompt():
    result = CliRunner().invoke(app, ["prompt"])
    assert result.exit_code == 0 and result.stdout == PROMPT
    # The app copies no more than this.
    assert len(PROMPT) < 10_000


def test_the_example_in_the_prompt_is_a_file_that_gg_eval_reads():
    example, others = blocks("yaml")
    assert [type(a) for a in parse_agents(example)] == [PythonAgent, LangGraphAgent]
    assert [type(a) for a in parse_agents(others)] == [CommandAgent, HttpAgent]
    assert [type(a) for a in parse_agents(adding.EXAMPLE)] == [PythonAgent]


@pytest.mark.parametrize("model", [PythonAgent, LangGraphAgent, CommandAgent, HttpAgent])
def test_the_prompt_says_every_field_that_an_agent_can_have(model):
    for name, field in model.model_fields.items():
        assert f"`{name}`" in PROMPT or name in ("name", "type")
        assert field.description is None or field.description in PROMPT


def test_what_the_prompt_says_to_write_runs(tmp_path):
    """Its own example, with an agent built inside a class, asked as an eval asks."""
    [function] = blocks("python")
    example, _ = blocks("yaml")
    (tmp_path / "support").mkdir()
    (tmp_path / "support" / "bot.py").write_text(
        "class SupportBot:\n    def reply(self, question):\n        return 'You asked: ' + question\n"
    )
    (tmp_path / adding.NEW_FILE).write_text(function)
    (tmp_path / "gg-eval.yaml").write_text(
        example.replace("type: python\n", f"type: python\n    python: '{sys.executable}'\n")
    )
    agent = load_agents(tmp_path)[0]
    assert isinstance(agent, PythonAgent)
    assert anyio.run(agent.connect(tmp_path), "Where is it?").text == "You asked: Where is it?"


def test_the_commands_that_the_prompt_names_are_there():
    named = set(re.findall(r"`gg-eval (\w+)", PROMPT))
    assert named == {"find"}
    assert all(CliRunner().invoke(app, [name, "--help"]).exit_code == 0 for name in named)


def test_find_says_how_to_add_an_agent_that_it_did_not_find(tmp_path):
    result = CliRunner().invoke(app, ["find", "--repo", str(tmp_path)])
    assert "`gg-eval propose`, with the same --repo has your Claude Code look" in result.stderr
    assert "`gg-eval prompt`" in result.stderr
    said = json.loads(CliRunner().invoke(app, ["find", "--repo", str(tmp_path), "--json"]).stdout)
    assert said["help"] == {"prompt": PROMPT, "example": adding.EXAMPLE}
