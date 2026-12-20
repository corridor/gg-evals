import asyncio
import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from gg_eval.agents import Agent, AgentError, LangGraphAgent
from gg_eval.find import find_agents
from gg_eval.gg_login import Answer

# Shouts the last message back. Each call reports 12 tokens, 4 of them cached.
MODEL = """
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

class Shout(BaseChatModel):
    reports: bool = True

    @property
    def _llm_type(self):
        return "shout"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        usage = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12, "input_token_details": {"cache_read": 4}}
        text = [{"type": "text", "text": messages[-1].text.upper()}]
        message = AIMessage(content=text, usage_metadata=usage if self.reports else None)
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


def test_found_python_agents_run(repo):
    files = {
        # In a package, with an import that only works as part of it.
        "pkg/__init__.py": "",
        "pkg/models.py": "from shout import Shout\n",
        "pkg/bots/__init__.py": "",
        "pkg/bots/deep.py": "from deepagents import create_deep_agent\nfrom ..models import Shout\n"
        "agent = create_deep_agent(model=Shout())\n",
        # In a package that isn't where the project starts, with an import that only runs when the agent is made.
        "src/inner/__init__.py": "",
        "src/inner/models.py": "from shout import Shout\n",
        "src/inner/deep.py": "from deepagents import create_deep_agent\n"
        "def late():\n    from .models import Shout\n    return create_deep_agent(model=Shout())\n",
        # In a folder that is only a package by where it is.
        "loose/models.py": "from shout import Shout\n",
        "loose/deep.py": "from deepagents import create_deep_agent\nfrom .models import Shout\n"
        "loose_agent = create_deep_agent(model=Shout())\n",
        # Next to a file it imports, and made by a function.
        "scripts/quiet.py": "from shout import Shout\n",
        "scripts/bot.py": "from deepagents import create_deep_agent\nimport quiet\n"
        "def make():\n    return create_deep_agent(model=quiet.Shout())\n",
    }
    for name, code in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(code)
    found = {a.name: a for a in find_agents(repo).new}
    assert list(found) == ["graph", "loose_agent", "agent", "make", "late"]
    assert [a.graph for a in found.values() if isinstance(a, LangGraphAgent)] == [
        "app/agent.py:graph",
        "loose.deep:loose_agent",
        "pkg.bots.deep:agent",
        "scripts/bot.py:make",
        "inner.deep:late",
    ]
    for agent in found.values():
        agent = agent.model_copy(update={"python": sys.executable})
        assert asyncio.run(once(agent, repo)).text == "HELLO"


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
