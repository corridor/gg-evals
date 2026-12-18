import pytest

from gg_eval.find_python import read

STATE_GRAPH = """
from langgraph.graph import START, MessagesState, StateGraph

builder = StateGraph(MessagesState)
builder.add_node("reply", reply)
builder.add_edge(START, "reply")
"""


def found(code: str) -> tuple[list[tuple[str, str]], list[str]]:
    in_file = read(code.encode())
    return [(a.name, a.made.label) for a in in_file.agents], in_file.out_of_reach


@pytest.mark.parametrize(
    ("code", "agents"),
    [
        (
            "from deepagents import create_deep_agent\nagent = create_deep_agent(tools=[search])",
            [("agent", "Deep Agents")],
        ),
        ("import deepagents as da\nagent: Any = da.create_deep_agent()", [("agent", "Deep Agents")]),
        ("from langchain.agents import create_agent as make\nbot = make(model)", [("bot", "LangChain")]),
        ("import langgraph.prebuilt\nbot = langgraph.prebuilt.create_react_agent(m, [])", [("bot", "LangGraph")]),
        (STATE_GRAPH + "graph = builder.compile(checkpointer=saver)", [("graph", "LangGraph")]),
        (STATE_GRAPH + "graph = builder.compile().with_config(recursion_limit=50)", [("graph", "LangGraph")]),
        (
            "from langgraph import graph as lg\napp = lg.StateGraph(S).add_node('a', a).add_edge(lg.START, 'a').compile()",  # noqa: E501
            [("app", "LangGraph")],
        ),
        (
            "from langgraph_supervisor import create_supervisor\napp = create_supervisor([a], model=m).compile()",
            [("app", "LangGraph")],
        ),
        # Set under a condition, it still exists once the file is imported.
        (
            STATE_GRAPH + "if DEBUG:\n    graph = builder.compile(debug=True)\nelse:\n    graph = builder.compile()",
            [("graph", "LangGraph")],
        ),
        # Never compiled, so the builder is what there is to run.
        (STATE_GRAPH, [("builder", "LangGraph")]),
        # A function that returns one, on its own or through another.
        (STATE_GRAPH + "def make_graph():\n    return builder.compile()", [("make_graph", "LangGraph")]),
        (
            "from deepagents import create_deep_agent\nasync def make(config: RunnableConfig):\n"
            "    agent = create_deep_agent()\n    return agent",
            [("make", "Deep Agents")],
        ),
        (
            "import contextlib\nfrom deepagents import create_deep_agent\n@contextlib.asynccontextmanager\n"
            "async def make():\n    async with tools() as t:\n        yield create_deep_agent(tools=t)",
            [("make", "Deep Agents")],
        ),
        (
            "from deepagents import create_deep_agent\ndef _base(tools):\n    return create_deep_agent(tools=tools)\n"
            "def research():\n    return _base([search])",
            [("research", "Deep Agents")],
        ),
        # The variable is the agent, and the functions behind it aren't listed again.
        (
            STATE_GRAPH
            + "def build():\n    return builder.compile()\ngraph = build()\ndef get_graph():\n    return graph",
            [("graph", "LangGraph")],
        ),
        # Through any number of functions.
        (
            "from deepagents import create_deep_agent\ndef make():\n    return build()\n"
            "def build():\n    return base()\ndef base():\n    return create_deep_agent()\nagent = make()",
            [("agent", "Deep Agents")],
        ),
        # A function that is called for something other than a variable is still the way to the agent.
        (
            "import asyncio\nfrom deepagents import create_deep_agent\nasync def make():\n"
            "    return create_deep_agent()\npicture = make().get_graph()\nrun = asyncio.run(make())",
            [("make", "Deep Agents")],
        ),
        # Two agents from one function are two agents.
        (
            "from deepagents import create_deep_agent\ndef make(config):\n    return create_deep_agent()\n"
            "one = make({})\ntwo = make({})",
            [("one", "Deep Agents"), ("two", "Deep Agents")],
        ),
        # What a name means at the top of the file isn't changed by an import inside a function.
        (
            "from langchain.agents import create_agent\nbot = create_agent(model)\n"
            "def other():\n    from mine import create_agent\n    print(create_agent)",
            [("bot", "LangChain")],
        ),
        # Made when the file is imported, whichever way the check is written.
        (
            "from deepagents import create_deep_agent\nif __name__ != '__main__':\n    a = create_deep_agent()\n"
            "if __name__ == '__main__':\n    main()\nelse:\n    b = create_deep_agent()",
            [("a", "Deep Agents"), ("b", "Deep Agents")],
        ),
        # An argument of a function is not the variable of the same name.
        (
            "from deepagents import create_deep_agent\nagent = create_deep_agent()\n"
            "def team(agent):\n    return create_deep_agent(subagents=[agent])",
            [("agent", "Deep Agents")],
        ),
        # Two names given at once are one agent, and the builder behind them isn't another.
        (STATE_GRAPH + "app = graph = builder.compile(interrupt_before=['reply'])", [("graph", "LangGraph")]),
        # Each `with_config` is an agent of its own.
        (
            STATE_GRAPH + "base = builder.compile()\nresearch = base.with_config(configurable={'role': 'r'})\n"
            "writer = base.with_config(configurable={'role': 'w'})",
            [("base", "LangGraph"), ("research", "LangGraph"), ("writer", "LangGraph")],
        ),
        # Imported inside the function that uses it.
        (
            "def make():\n    from deepagents import create_deep_agent\n    return create_deep_agent()",
            [("make", "Deep Agents")],
        ),
        # An `async def` only gives the graph when it's waited for, so the function is the way to it.
        (STATE_GRAPH + "async def make():\n    return builder.compile()\nagent = make()", [("make", "LangGraph")]),
        # A graph that is handed to another is a part of it.
        # The outer graph takes the name of the one inside it.
        (
            STATE_GRAPH + "graph = builder.compile()\n"
            "graph = StateGraph(MessagesState).add_node('child', graph).add_edge(START, 'child').compile()",
            [("graph", "LangGraph")],
        ),
        (
            STATE_GRAPH + "from langgraph.prebuilt import create_react_agent\nhelper = create_react_agent(m, [])\n"
            "builder.add_node('helper', helper)\ngraph = builder.compile()",
            [("graph", "LangGraph")],
        ),
        (
            "from deepagents import create_deep_agent\nwriter = create_deep_agent()\n"
            "lead = create_deep_agent(subagents=[{'name': 'writer', 'runnable': writer}])",
            [("lead", "Deep Agents")],
        ),
    ],
)
def test_finds(code, agents):
    assert found(code) == (agents, [])


@pytest.mark.parametrize(
    "code",
    [
        "import os\nagent = create_deep_agent()",
        # Other things with the same names.
        "from langchain.agents import create_react_agent\nagent = create_react_agent(llm, tools, prompt)",
        "from mine import StateGraph, create_deep_agent\ngraph = StateGraph().compile()\nagent = create_deep_agent()",
        # The file's own function, though another function imports LangChain's under the same name.
        "def create_agent():\n    return {}\ndef other():\n    from langchain.agents import create_agent\n"
        "app = create_agent()",
        "import re\nfrom deepagents import create_deep_agent\npattern = re.compile('a')",
        "from deepagents import create_deep_agent\nagent = create_deep_agent()\nagent = Wrapper(agent)",
        "from deepagents import create_deep_agent\nanswer = create_deep_agent().invoke(question)['messages']",
    ],
)
def test_finds_nothing(code):
    assert found(code)[0] == []


@pytest.mark.parametrize(
    ("code", "where"),
    [
        ("def main():\n    agent = create_deep_agent()\n    print(agent.invoke(q))", "inside main()"),
        ("def build(tools, model=None):\n    return create_deep_agent(tools=tools)", "build() takes arguments"),
        # gg-eval would hand each of these LangGraph's config as its first argument.
        ("def build(model=None):\n    return create_deep_agent(model=model)", "build() takes arguments"),
        ("def build(*, config=None):\n    return create_deep_agent()", "build() takes arguments"),
        ("def build(**options):\n    return create_deep_agent(**options)", "build() takes arguments"),
        ("class Bots:\n    lead = create_deep_agent()", "inside class Bots"),
        ("class Bot:\n    def __init__(self):\n        self.agent = create_deep_agent()", "inside Bot.__init__()"),
        ("def outer():\n    def inner():\n        return create_deep_agent()\n    use(inner)", "inside outer()"),
        ("if __name__ == '__main__':\n    agent = create_deep_agent()", 'under `if __name__ == "__main__"`'),
        ("agents = {'a': create_deep_agent()}", "at the top of the file, but not in a variable of its own"),
    ],
)
def test_says_where_an_agent_is_out_of_reach(code, where):
    assert found("from deepagents import create_deep_agent\n" + code) == ([], [where])


def test_out_of_reach_is_left_out_when_the_file_has_an_agent():
    code = "from deepagents import create_deep_agent\nagent = create_deep_agent()\ndef node(state):\n"
    assert found(code + "    return create_deep_agent().invoke(state)") == ([("agent", "Deep Agents")], [])


def test_uses_the_name_the_code_gives():
    code = "from langchain.agents import create_agent\nagent = create_agent(model, name='research')\n"
    assert read(code.encode()).agents[0].made.name == "research"
    assert read((STATE_GRAPH + "g = builder.compile(name='support')").encode()).agents[0].made.name == "support"


def test_other_names_for_the_same_graph_are_kept_with_it():
    code = "from deepagents import create_deep_agent\nagent = create_deep_agent()\ngraph = agent\n"
    [agent] = read((code + "def get():\n    return graph\n").encode()).agents
    assert (agent.name, agent.also) == ("graph", ["agent", "get"])


def test_a_file_python_cannot_parse():
    with pytest.raises(SyntaxError):
        read(b"from deepagents import {{ cookiecutter.name }}")
