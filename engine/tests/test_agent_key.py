import json

import pytest
from typer.testing import CliRunner

from gg_eval import own_keys
from gg_eval.agent_key import missing_key
from gg_eval.agents import ClaudeCodeAgent, LangGraphAgent, PythonAgent
from gg_eval.cli import app

OPENAI = {"provider": "OpenAI", "variable": "OPENAI_API_KEY"}
AGENT = LangGraphAgent(name="a", type="langgraph", graph="agent.py:graph")
CODE = "from langchain.agents import create_agent\ngraph = create_agent('openai:gpt-4.1')\n"


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    import os

    for name in [*os.environ]:
        if name.startswith(("OPENAI", "ANTHROPIC", "GOOGLE", "GEMINI")):
            monkeypatch.delenv(name)


@pytest.mark.parametrize(
    ("code", "variable"),
    [
        (CODE, "OPENAI_API_KEY"),
        ("MODEL = 'anthropic:claude-made-up'\ngraph = create_agent(MODEL)", "ANTHROPIC_API_KEY"),
        ("graph = create_agent(model='gpt-4.1')", "OPENAI_API_KEY"),
        ("graph = create_agent(ChatOpenAI(model='gpt-4.1'))", "OPENAI_API_KEY"),
        ("graph = create_agent(ChatGoogleGenerativeAI(model='gemini-made-up'))", "GOOGLE_API_KEY"),
        ("from dotenv import load_dotenv\nload_dotenv()\n" + CODE, "OPENAI_API_KEY"),
        # Nothing says which, or that it needs a key.
        ("graph = create_agent(MODEL)", None),
        ("PROMPT = 'gpt-4.1 is a model'\ngraph = create_agent(MODEL)", None),
        ("graph = create_agent('openai:gpt-4.1' if x else 'anthropic:claude-made-up')", None),
        ("graph = create_agent('ollama:llama')", None),
        ("graph = create_agent('gpt-oss')", None),
        # It can come another way.
        ("graph = create_agent(ChatOpenAI(model='gpt-4.1', api_key=mine()))", None),
        ("graph = create_agent(ChatOpenAI(model='gpt-4.1', base_url='http://localhost'))", None),
        ("import os\nos.environ[NAME] = mine()\n" + CODE, None),
        ("load_dotenv('/elsewhere/keys')\n" + CODE, None),
        ("not Python (", None),
    ],
)
def test_only_warns_of_what_the_code_shows(tmp_path, code, variable):
    (tmp_path / "agent.py").write_text(code)
    missing = missing_key(tmp_path, AGENT)
    assert (missing and missing["variable"]) == variable


def test_code_that_the_agents_own_imports_counts_too(tmp_path):
    (tmp_path / "agent.py").write_text("from models import model\ngraph = create_agent(model)\n")
    (tmp_path / "models.py").write_text("model = ChatOpenAI(model='gpt-4.1')\n")
    assert missing_key(tmp_path, AGENT) == OPENAI
    (tmp_path / "models.py").write_text("model = ChatOpenAI(model='gpt-4.1', api_key=mine())\n")
    assert missing_key(tmp_path, AGENT) is None


@pytest.mark.parametrize(
    ("file", "text", "warns"),
    [
        (".env", "OPENAI_API_KEY=made-up", False),
        ("app/.env.local", "export OPENAI_API_KEY = 'made-up'", False),
        (".env", "OPENAI_API_KEY=\n# OPENAI_API_KEY=made-up\nANTHROPIC_API_KEY=made-up", True),
        (".env.example", "OPENAI_API_KEY=your-key", True),
    ],
)
def test_a_key_in_a_env_from_the_agents_folder_up_is_one(tmp_path, file, text, warns):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/agent.py").write_text(CODE)
    (tmp_path / file).write_text(text)
    agent = AGENT.model_copy(update={"folder": "app"})
    assert missing_key(tmp_path, agent) == (OPENAI if warns else None)


def test_a_key_that_the_agent_has_is_one_and_one_for_gg_eval_alone_isnt(tmp_path, monkeypatch):
    (tmp_path / "agent.py").write_text(CODE)
    own_keys.take({"OPENAI": {own_keys.KEY: "made-up"}})
    try:
        assert missing_key(tmp_path, AGENT) == OPENAI
    finally:
        own_keys.take()
    (tmp_path / "langgraph.json").write_text(
        json.dumps({"graphs": {"g": "agent.py:graph"}, "env": {"OPENAI_API_KEY": "made-up"}})
    )
    assert missing_key(tmp_path, AGENT.model_copy(update={"graph": "g"})) is None
    monkeypatch.setenv("OPENAI_API_KEY", "made-up")
    assert missing_key(tmp_path, AGENT) is None


def test_the_model_that_gg_eval_yaml_names_counts(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    return run(q)\n")
    bot = PythonAgent(name="b", type="python", entry="bot:answer")
    assert missing_key(tmp_path, bot) is None
    assert missing_key(tmp_path, bot.model_copy(update={"uses_model": "gpt-4.1"})) == OPENAI
    assert missing_key(tmp_path, ClaudeCodeAgent(name="c", type="claude-code", model="claude-made-up")) is None


def test_find_says_it_of_the_agents_in_gg_eval_yaml(tmp_path):
    (tmp_path / "agent.py").write_text(CODE)
    (tmp_path / "gg-eval.yaml").write_text("agents:\n  - {name: a, type: langgraph, graph: 'agent.py:graph'}\n")
    found = CliRunner().invoke(app, ["find", "--repo", str(tmp_path), "--json"])
    assert [agent["missing_key"] for agent in json.loads(found.stdout)["listed"]] == [OPENAI]
