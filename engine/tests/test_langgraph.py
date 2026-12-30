import asyncio
import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from gg_eval.agents import Agent, AgentError, LangGraphAgent
from gg_eval.claude_codex import Answer
from gg_eval.find import find_agents

# Shouts the last message back. Each call reports 12 tokens, 4 of them cached.
MODEL = """
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

class Shout(BaseChatModel):
    reports: bool = True
    called: str = "shout-1"

    @property
    def _llm_type(self):
        return "shout"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        usage = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12, "input_token_details": {"cache_read": 4}}
        text = [{"type": "text", "text": messages[-1].text.upper()}]
        said = {"model_name": self.called} if self.called else {}
        message = AIMessage(content=text, usage_metadata=usage if self.reports else None, response_metadata=said)
        return ChatResult(generations=[ChatGeneration(message=message)])
"""

GRAPH = """
from langgraph.graph import START, MessagesState, StateGraph
from shout import Shout

def reply(state):
    return {"messages": [Shout().invoke(state["messages"])]}

builder = StateGraph(MessagesState)
builder.add_node("reply", reply)
builder.add_edge(START, "reply")
graph = builder.compile()
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "shout.py").write_text(MODEL)
    (tmp_path / "app").mkdir()
    (tmp_path / "app/agent.py").write_text(GRAPH)
    return tmp_path


async def once(agent: Agent, repo: Path) -> Answer:
    return await agent.connect(repo)("hello")


def ask(repo: Path, code: str = "", graph: str = "app/agent.py:graph") -> Answer:
    with (repo / "app/agent.py").open("a") as f:
        f.write(code)
    return asyncio.run(once(LangGraphAgent(name="a", type="langgraph", graph=graph, python=sys.executable), repo))


def test_graph_answers_and_reports_its_tokens(repo):
    answer = ask(repo)
    assert answer.text == "HELLO"
    assert answer.usage
    assert (answer.usage.input_tokens, answer.usage.input_tokens_cache_read, answer.usage.total_tokens) == (6, 4, 12)


@pytest.mark.parametrize(
    ("called", "models"),
    [
        (["shout-1", "shout-1"], ["shout-1"]),
        (["shout-2", "shout-1"], ["shout-2", "shout-1"]),
        # A part would look like all of them.
        (["shout-1", ""], None),
        ([], None),
    ],
)
def test_graph_reports_the_models_it_called(repo, called, models):
    code = f"""
def each(state):
    texts = [Shout(called=name).invoke(state["messages"]).text for name in {called!r}]
    return {{"messages": [("ai", "".join(texts) or "none")]}}
many = StateGraph(MessagesState).add_node("each", each).add_edge(START, "each").compile()
"""
    assert ask(repo, code, graph="app/agent.py:many").models == models


def test_found_graph_in_a_subfolder_runs(repo):
    (repo / "app/langgraph.json").write_text(
        json.dumps({"graphs": {"agent": "./agent.py:make"}, "dependencies": [".."], "env": ".env"})
    )
    (repo / "app/.env").write_text("GREETING=HI")
    (repo / "app/agent.py").write_text(
        GRAPH + "import os\ndef make():\n    assert os.environ['GREETING'] == 'HI'\n    return graph\n"
    )
    [agent] = find_agents(repo).new
    agent = agent.model_copy(update={"python": sys.executable})
    assert asyncio.run(once(agent, repo)).text == "HELLO"


def test_found_python_agent_runs(repo):
    [agent] = find_agents(repo).new
    assert isinstance(agent, LangGraphAgent) and agent.graph == "app/agent.py:graph"
    agent = agent.model_copy(update={"python": sys.executable})
    assert asyncio.run(once(agent, repo)).text == "HELLO"


@pytest.mark.parametrize(
    ("code", "graph"),
    [
        ("class Bot:\n    def __init__(self, loud=True):\n        self.app = builder.compile()\n", "Bot.app"),
        ("class Bot:\n    async def build(self):\n        return builder.compile()\n", "Bot.build"),
        ("class Bot:\n    def build(self, config):\n        return builder.compile()\n", "Bot.build"),
        ("class Bot:\n    @property\n    def app(self):\n        return builder.compile()\n", "Bot.app"),
        ("class Bots:\n    lead = builder.compile()\n", "Bots.lead"),
        ("class Bot:\n    def __init__(self):\n        self.__app = builder.compile()\n", "Bot._Bot__app"),
        ("class Bot:\n    def __build(self):\n        return builder.compile()\n", "Bot._Bot__build"),
    ],
)
def test_a_found_agent_in_a_class_runs(repo, code, graph):
    (repo / "app/agent.py").write_text(GRAPH.replace("graph = builder.compile()\n", code))
    [agent] = find_agents(repo).new
    assert isinstance(agent, LangGraphAgent) and agent.graph == f"app/agent.py:{graph}"
    agent = agent.model_copy(update={"python": sys.executable})
    assert asyncio.run(once(agent, repo)).text == "HELLO"


DEEP = "from deepagents import create_deep_agent\n{imports}\nagent = create_deep_agent(model=Shout())\n"
NEAR, FAR = DEEP.format(imports="from .models import Shout"), DEEP.format(imports="from ..models import Shout")
LATE = "from deepagents import create_deep_agent\ndef agent():\n    from .models import Shout\n"
LATE += "    return create_deep_agent(model=Shout())\n"


@pytest.mark.parametrize(
    ("files", "folder", "graph", "python_path"),
    [
        # In a package, reaching into the one above.
        (
            {"pkg/__init__.py": "", "pkg/models.py": MODEL, "pkg/bots/__init__.py": "", "pkg/bots/deep.py": FAR},
            ".",
            "pkg.bots.deep:agent",
            [],
        ),
        # In a package that isn't where the project starts.
        (
            {"src/inner/__init__.py": "", "src/inner/models.py": MODEL, "src/inner/deep.py": NEAR},
            ".",
            "inner.deep:agent",
            ["src"],
        ),
        # In a folder that is only a package by where it is, with an import that only runs when the agent is made.
        ({"loose/models.py": MODEL, "loose/deep.py": LATE}, ".", "loose.deep:agent", []),
        # Where the project starts is itself the package.
        (
            {"api/pyproject.toml": "", "api/__init__.py": "", "api/models.py": MODEL, "api/bot.py": NEAR},
            "api",
            "api.bot:agent",
            [".."],
        ),
        # Another file of the package reaches further up than this one does.
        (
            {
                "src/org/common.py": MODEL,
                "src/org/bots/models.py": "from ..common import Shout\n",
                "src/org/bots/bot.py": NEAR,
            },
            ".",
            "org.bots.bot:agent",
            ["src"],
        ),
        # The file imports its own package by name, above where the __init__.py files stop.
        (
            {
                "src/my/team/__init__.py": "",
                "src/my/team/models.py": MODEL,
                "src/my/team/bot.py": "import my.team.models\n" + NEAR,
            },
            ".",
            "my.team.bot:agent",
            ["src"],
        ),
        # A module where the project starts has the package's name.
        (
            {"news.py": "", "src/news/__init__.py": "", "src/news/models.py": MODEL, "src/news/bot.py": NEAR},
            ".",
            "src.news.bot:agent",
            [],
        ),
        # A file that says which package it's in loaded by its path before, and its package's parts need that name.
        (
            {
                "app/shared.py": MODEL,
                "app/bots/__init__.py": "",
                "app/bots/models.py": "from ..shared import Shout\n",
                "app/bots/bot.py": "if not __package__:\n    __package__ = 'app.bots'\n" + NEAR,
            },
            ".",
            "app/bots/bot.py:agent",
            [],
        ),
        # Everything below `src` is a package, and the other tree of the same name isn't this one.
        (
            {
                "org/team/bot.py": "",
                "src/org/team/__init__.py": "",
                "src/org/team/models.py": "from ..common import Shout\n",
                "src/org/common.py": MODEL,
                "src/org/team/bot.py": NEAR,
            },
            ".",
            "src.org.team.bot:agent",
            [],
        ),
        # The project's folder has the same name as the package in it.
        (
            {
                "apps/shop/pyproject.toml": "",
                "apps/shop/src/shop/__init__.py": "",
                "apps/shop/src/shop/models.py": MODEL,
                "apps/shop/src/shop/bot.py": "import shop.models\n" + NEAR,
            },
            "apps/shop",
            "shop.bot:agent",
            ["src"],
        ),
        # An __init__.py is a package however it's loaded, and the package above it is never run.
        (
            {"pkg/__init__.py": "raise RuntimeError\n", "pkg/sub/__init__.py": NEAR, "pkg/sub/models.py": MODEL},
            ".",
            "pkg/sub/__init__.py:agent",
            [],
        ),
        # A relative import that never runs, in a package that can't be imported: it loaded by its path before.
        (
            {
                "pkg/__init__.py": "import a_package_that_nobody_has\n",
                "shout.py": MODEL,
                "pkg/bot.py": "if __package__:\n    from .models import Shout\nelse:\n    from shout import Shout\n"
                + DEEP.format(imports="def helper():\n    from . import models"),
            },
            ".",
            "pkg/bot.py:agent",
            [],
        ),
        # A file next to it that it can do without, and that can't be imported here.
        (
            {
                "shout.py": MODEL,
                "scripts/settings.py": "import os\nURL = os.environ['A_VARIABLE_THAT_IS_NOT_SET']\n",
                "scripts/bot.py": "try:\n    import settings\nexcept ImportError:\n    settings = None\n"
                + DEEP.format(imports="from shout import Shout"),
            },
            ".",
            "scripts/bot.py:agent",
            [],
        ),
        # A folder that would change what `feature` means isn't added, for a file that never needs it.
        (
            {
                "feature/engine.py": MODEL,
                "scripts/feature/__init__.py": "",
                "scripts/nearby.py": "",
                "scripts/bot.py": DEEP.format(
                    imports="from feature.engine import Shout\ndef debug():\n    import nearby"
                ),
            },
            ".",
            "scripts/bot.py:agent",
            [],
        ),
        # Its package can't be imported, which doesn't matter to a file that is loaded by itself.
        (
            {
                "pkg/__init__.py": "import a_package_that_nobody_has\n",
                "shout.py": MODEL,
                "pkg/bot.py": DEEP.format(imports="from shout import Shout"),
            },
            ".",
            "pkg/bot.py:agent",
            [],
        ),
    ],
)
def test_a_found_agent_runs_however_its_code_is_laid_out(tmp_path, files, folder, graph, python_path):
    for name, code in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(code)
    [agent] = find_agents(tmp_path).new
    assert isinstance(agent, LangGraphAgent)
    assert (agent.folder, agent.graph, agent.python_path) == (folder, graph, python_path)
    agent = agent.model_copy(update={"python": sys.executable})
    assert asyncio.run(once(agent, tmp_path)).text == "HELLO"


def test_deep_agent(repo):
    (repo / "deep.py").write_text(
        "from deepagents import create_deep_agent\nfrom shout import Shout\nagent = create_deep_agent(model=Shout())\n"
    )
    answer = ask(repo, graph="deep.py:agent")
    assert answer.text == "HELLO"
    assert answer.usage and answer.usage.total_tokens == 12


@pytest.mark.parametrize(
    "code",
    [
        "def make(): return graph",
        "def make(config): return graph if config['configurable']['thread_id'] else None",
        "async def make(): return builder",
        "import contextlib\n@contextlib.asynccontextmanager\nasync def make():\n    yield graph",
    ],
    ids=["plain", "with config", "async and not compiled", "context manager"],
)
def test_function_that_makes_a_graph(repo, code):
    assert ask(repo, code, graph="app/agent.py:make").text == "HELLO"


def test_tokens_are_left_out_when_only_some_calls_report_them(repo):
    code = """
def both(state):
    Shout(reports=False).invoke("x")
    return reply(state)
two = StateGraph(MessagesState).add_node("both", both).add_edge(START, "both").compile()
"""
    answer = ask(repo, code, graph="app/agent.py:two")
    assert answer.text == "HELLO"
    assert answer.usage is None


def test_the_agents_own_database_is_not_used(repo):
    code = """
from langgraph.checkpoint.memory import InMemorySaver
class Database(InMemorySaver):
    async def aput(self, *args): raise RuntimeError("wrote to the database")
saved = builder.compile(checkpointer=Database())
"""
    assert ask(repo, code, graph="app/agent.py:saved").text == "HELLO"


def test_graph_that_waits_for_a_person(repo):
    code = """
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import interrupt
def approve(state): interrupt("OK?")
asks = StateGraph(MessagesState).add_node("approve", approve).add_edge(START, "approve").compile(InMemorySaver())
"""
    with pytest.raises(AgentError, match="stopped to wait for a person"):
        ask(repo, code, graph="app/agent.py:asks")


def test_graph_with_breakpoints(repo):
    code = "\npauses = builder.compile(interrupt_before=['reply'])\n"
    with pytest.raises(AgentError, match="has breakpoints"):
        ask(repo, code, graph="app/agent.py:pauses")


@pytest.mark.parametrize("answer", ["AIMessage(text)", "{'role': 'assistant', 'content': text}"])
def test_messages_without_langgraphs_reducer(repo, answer):
    code = f"""
from typing import TypedDict
from langchain_core.messages import AIMessage
class Plain(TypedDict): messages: list
def shout(state):
    text = state["messages"][-1].content.upper()
    return {{"messages": [{answer}]}}
plain = StateGraph(Plain).add_node("shout", shout).add_edge(START, "shout").compile()
"""
    assert ask(repo, code, graph="app/agent.py:plain").text == "HELLO"


def test_module_with_relative_imports(repo):
    (repo / "app/parts.py").write_text("from shout import Shout\n")
    assert ask(repo, "\nfrom .parts import Shout\n", graph="app.agent:graph").text == "HELLO"


def test_graph_without_messages(repo):
    code = """
from typing import TypedDict
class Other(TypedDict): question: str
other = StateGraph(Other).add_node("n", lambda s: s).add_edge(START, "n").compile()
"""
    with pytest.raises(AgentError, match="no `messages` in its state"):
        ask(repo, code, graph="app/agent.py:other")


def configure(repo: Path, **config) -> None:
    (repo / "langgraph.json").write_text(json.dumps(config))


def test_graph_named_in_langgraph_json(repo, monkeypatch):
    (repo / "lib").mkdir()
    (repo / "shout.py").rename(repo / "lib/shout.py")
    (repo / ".env").write_text("SUFFIX=!\n")
    monkeypatch.setenv("SUFFIX", "?")
    graphs = {"main": {"path": "./app/agent.py:make"}}
    configure(repo, dependencies=["langchain", "./lib"], graphs=graphs, env=".env")
    code = """
import os
def loud(state): return {"messages": [("ai", state["messages"][-1].text + os.environ["SUFFIX"])]}
def make(): return StateGraph(MessagesState).add_node("loud", loud).add_edge(START, "loud").compile()
"""
    assert ask(repo, code, graph="main").text == "hello!"


def test_mistakes_in_langgraph_json_are_explained(repo):
    with pytest.raises(AgentError, match="needs a langgraph.json"):
        ask(repo, graph="main")
    configure(repo, graphs={"web": "./src/agent.ts:graph"})
    with pytest.raises(AgentError, match="It has: web"):
        ask(repo, graph="main")
    with pytest.raises(AgentError, match="written in JavaScript"):
        ask(repo, graph="web")
    configure(repo, graphs={"main": {}})
    with pytest.raises(ValidationError, match="path"):
        ask(repo, graph="main")
