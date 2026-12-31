import ast
import json
import os
import sys
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gg_eval import agent_key, own_keys
from gg_eval.agent_key import missing_key
from gg_eval.agents import ClaudeCodeAgent, CommandAgent, HttpAgent, LangGraphAgent, PythonAgent
from gg_eval.cli import app

OPENAI = {"provider": "OpenAI", "variable": "OPENAI_API_KEY", "model": "gpt-4.1"}
AGENT = LangGraphAgent(name="a", type="langgraph", graph="agent.py:graph")
CODE = "from langchain.agents import create_agent\ngraph = create_agent('openai:gpt-4.1')\n"


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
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
    (tmp_path / "models.py").write_text("model = ChatOpenAI(model='gpt-4.1')\nmodel = cheaper(model)\n")
    assert missing_key(tmp_path, AGENT) == OPENAI | {"model": None}
    (tmp_path / "models.py").write_text("NAME = 'gpt-4.1'\n")
    (tmp_path / "agent.py").write_text("from models import NAME as M\ngraph = create_agent(ChatOpenAI(model=M))\n")
    assert missing_key(tmp_path, AGENT) == OPENAI
    (tmp_path / "agent.py").write_text("from models import model\ngraph = create_agent(model)\n")
    (tmp_path / "models.py").write_text("model = ChatOpenAI(model='gpt-4.1', api_key=mine())\n")
    assert missing_key(tmp_path, AGENT) is None


@pytest.mark.parametrize(
    ("file", "text", "warns"),
    [
        (".env", "OPENAI_API_KEY=made-up", False),
        ("app/.env.local", "export OPENAI_API_KEY = 'made-up'", False),
        (".env", "OPENAI_API_KEY=\n# OPENAI_API_KEY=made-up\nANTHROPIC_API_KEY=made-up", True),
        (".env.example", "OPENAI_API_KEY=your-key", True),
        (".env", "OPENAI_API_KEY=\nOTHER=made-up", True),
        (".env", 'OPENAI_API_KEY=""\n', True),
        (".env", "OPENAI_API_KEY=' '\n", True),
        # It could be past what is read.
        (".env", "#" * (agent_key.MOST_SETTINGS_BYTES + 1), False),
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


def with_settings(repo: Path, env: str) -> LangGraphAgent:
    """An agent whose langgraph.json has its variables in this file."""
    (repo / "agent.py").write_text(CODE)
    (repo / "langgraph.json").write_text(json.dumps({"graphs": {"g": "agent.py:graph"}, "env": env}))
    return AGENT.model_copy(update={"graph": "g"})


@pytest.mark.parametrize(
    ("text", "warns"),
    [
        (None, True),
        ("OTHER=made-up", True),
        ("OPENAI_API_KEY=made-up", False),
        ("OPENAI_BASE_URL=http://localhost", False),
        ("#" * agent_key.MOST_SETTINGS_BYTES, True),
        ("#" * (agent_key.MOST_SETTINGS_BYTES + 1), False),
    ],
)
def test_the_file_that_langgraph_json_names_is_read_up_to_a_limit(tmp_path, text, warns):
    agent = with_settings(tmp_path, "settings")
    if text is not None:
        (tmp_path / "settings").write_text(text)
    assert missing_key(tmp_path, agent) == (OPENAI if warns else None)


def test_no_file_outside_the_repository_is_read(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "settings").write_text("OTHER=made-up")
    for env in ("../settings", str(tmp_path / "settings")):
        assert missing_key(repo, with_settings(repo, env)) is None


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_a_link_is_followed_only_inside_the_repository(tmp_path):
    repo = tmp_path / "repo"
    (repo / "in").mkdir(parents=True)
    for folder in (tmp_path, repo / "in"):
        (folder / "settings").write_text("OTHER=made-up")
    agent = with_settings(repo, "link")
    (repo / "link").symlink_to(repo / "in/settings")
    assert missing_key(repo, agent) == OPENAI
    (repo / "link").unlink()
    (repo / "link").symlink_to(tmp_path / "settings")
    assert missing_key(repo, agent) is None
    # langgraph.json itself too.
    (repo / "langgraph.json").rename(tmp_path / "langgraph.json")
    (repo / "langgraph.json").symlink_to(tmp_path / "langgraph.json")
    (repo / "link").unlink()
    assert missing_key(repo, agent) is None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no named pipes in folders")
@pytest.mark.parametrize("pipe", ["settings", ".env", "langgraph.json"])
def test_a_pipe_isnt_waited_for(tmp_path, pipe):
    agent = with_settings(tmp_path, "settings")
    (tmp_path / pipe).unlink(missing_ok=True)
    os.mkfifo(tmp_path / pipe)
    said = []
    asking = threading.Thread(target=lambda: said.append(missing_key(tmp_path, agent)), daemon=True)
    asking.start()
    asking.join(5)
    if waits := asking.is_alive():
        # Lets go of it.
        os.close(os.open(tmp_path / pipe, os.O_WRONLY | os.O_NONBLOCK))
        asking.join(5)
    assert not waits and said == [None]


def test_a_folder_called_env_is_no_settings(tmp_path):
    (tmp_path / "agent.py").write_text(CODE)
    (tmp_path / ".env").mkdir()
    assert missing_key(tmp_path, AGENT) == OPENAI


@pytest.mark.parametrize(
    ("code", "warns"),
    [
        (CODE, True),
        ("from agent import graph\ndef build(tools, prompt):\n    return graph\n", True),
        ("graph = create_agent('anthropic:claude-made-up')", False),
        ("graph = create_agent(ChatOllama(model='llama'))", False),
    ],
)
def test_what_evals_with_tools_start_has_to_need_the_same_key(tmp_path, code, warns):
    (tmp_path / "agent.py").write_text(CODE)
    (tmp_path / "tools.py").write_text(code)
    bot = PythonAgent(name="b", type="python", entry="agent:answer")
    for agent in (AGENT, bot):
        for with_tools in ("tools.py:build", "tools:build"):
            missing = missing_key(tmp_path, agent.model_copy(update={"with_tools": with_tools}))
            assert missing == (OPENAI if warns else None)


@pytest.mark.parametrize(
    ("code", "model"),
    [
        ("MODEL = 'gpt-4.1-mini'\ngraph = create_agent(ChatOpenAI(model=MODEL))", "gpt-4.1-mini"),
        ("graph = create_agent('openai:gpt-4.1')\nEXAMPLE = 'gpt-4.1-nano'", "gpt-4.1"),
        ("llm = ChatOpenAI(model='gpt-4.1')\ngraph = create_agent(llm, tools=[])", "gpt-4.1"),
        ("client = OpenAI()\ndef graph(q):\n    return client.responses.create(model='gpt-4.1', input=q)", "gpt-4.1"),
        # Which of them it runs on can't be told.
        ("graph = create_agent('openai:gpt-4.1')\nsmall = ChatOpenAI(model='gpt-4.1-nano')", None),
        ("graph = create_agent(ChatOpenAI(model=pick()))", None),
        ("graph = create_agent(ChatOpenAI(model=pick()))\nEXAMPLE = 'gpt-4.1'", None),
        ("graph = create_agent(ChatOpenAI(model=f'gpt-4.1{suffix}'))", None),
        ("llm = ChatOpenAI(model='gpt-4.1')\nOpenAI().responses.create(**params)", None),
        ("graph = create_agent(ChatOpenAI(model=pick()))\nCAR = {'model': 'sedan'}", None),
        ("client = OpenAI()\nclient.responses.create(**params)\nCAR = {'model': 'sedan'}", None),
        ("graph = create_agent(ChatOpenAI())\nEXAMPLE = 'gpt-4.1'", None),
        ("graph = create_agent(ChatOpenAI(**{'model': name}))\nEXAMPLE = 'gpt-4.1'", None),
        (
            "MODEL = 'gpt-4.1'\nif cheap:\n    MODEL = 'gpt-4.1-nano'\ngraph = create_agent(ChatOpenAI(model=MODEL))",
            None,
        ),
        ("def build(model='gpt-4.1'):\n    return ChatOpenAI(model=model)\ngraph = create_agent(build())", None),
        ("graph = create_agent('openai:gpt-4.1', subagents=[{'model': 'openai:gpt-4.1-nano'}])", None),
    ],
)
def test_it_says_which_model_the_code_names(tmp_path, code, model):
    (tmp_path / "agent.py").write_text(code)
    assert missing_key(tmp_path, AGENT) == OPENAI | {"model": model}


@pytest.mark.parametrize(
    ("line", "place", "model"),
    [
        ("from prod.config import MODEL", "prod/config.py", "gpt-4.1"),
        ("from .config import MODEL", "config.py", "gpt-4.1"),
        # Another file of that name isn't the one that is imported.
        ("from prod.config import MODEL", "dev/config.py", None),
        ("from config import MODEL", "dev/config.py", None),
    ],
)
def test_a_model_is_only_taken_from_the_file_that_the_import_names(line, place, model):
    code = {"agent.py": f"{line}\nllm = ChatOpenAI(model=MODEL)", place: "MODEL = 'gpt-4.1'"}
    trees = {path: ast.parse(text) for path, text in code.items()}
    assert list(agent_key._names("agent.py", trees, agent_key.PROVIDERS[0])) == [model]


def test_the_model_that_gg_eval_yaml_names_counts(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    return run(q)\n")
    bot = PythonAgent(name="b", type="python", entry="bot:answer")
    assert missing_key(tmp_path, bot) is None
    for said in ("gpt-4.1", "openai/gpt-4.1", "openai:gpt-4.1"):
        assert missing_key(tmp_path, bot.model_copy(update={"uses_model": said})) == OPENAI
    tuned = bot.model_copy(update={"uses_model": "openai/ft:gpt-4.1-mini-2025-04-14:org:custom:abc123"})
    assert missing_key(tmp_path, tuned) == OPENAI | {"model": None}
    assert missing_key(tmp_path, ClaudeCodeAgent(name="c", type="claude-code", model="claude-made-up")) is None


def test_find_says_it_of_the_agents_in_gg_eval_yaml(tmp_path):
    (tmp_path / "agent.py").write_text(CODE)
    (tmp_path / "gg-eval.yaml").write_text("agents:\n  - {name: a, type: langgraph, graph: 'agent.py:graph'}\n")
    found = CliRunner().invoke(app, ["find", "--repo", str(tmp_path), "--json"])
    assert [agent["missing_key"] for agent in json.loads(found.stdout)["listed"]] == [OPENAI]


def test_only_an_address_lacks_a_variable_that_it_is_sent(tmp_path, monkeypatch):
    (tmp_path / "bot.py").write_text(CODE)
    headers = {"Authorization": "Bearer {BOT_ENTRY}", "X-Version": "2"}
    agent = HttpAgent(name="a", type="http", url="https://a.example.com/v1", headers=headers)
    monkeypatch.delenv("BOT_ENTRY", raising=False)
    assert missing_key(tmp_path, agent) == {"provider": None, "variable": "BOT_ENTRY", "model": None}
    monkeypatch.setenv("BOT_ENTRY", "made-up-value")
    assert missing_key(tmp_path, agent) is None
    assert missing_key(tmp_path, agent.model_copy(update={"headers": {}})) is None
    assert missing_key(tmp_path, CommandAgent(name="c", type="command", command=["python", "bot.py"])) is None
