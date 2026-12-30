import pytest

from gg_eval import find_python
from gg_eval.find_python import File, cant_answer, defines, read

MADE_BY_BUILD = [("build", "LangGraph")]

STATE_GRAPH = """
from langgraph.graph import START, MessagesState, StateGraph

builder = StateGraph(MessagesState)
builder.add_node("reply", reply)
builder.add_edge(START, "reply")
"""


def found(code: str) -> tuple[list[tuple[str, str]], list[str]]:
    in_file = read(code.encode())
    return [(a.name, a.made.label) for a in in_file.agents], [o.why for o in in_file.out_of_reach]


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
        (STATE_GRAPH + "app = graph = builder.compile(checkpointer=saver)", [("graph", "LangGraph")]),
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
        # A part's name is used again, and the graph made after that is still its own.
        (
            "from deepagents import create_deep_agent\nhelper = create_deep_agent()\n"
            "first = create_deep_agent(subagents=[helper])\nhelper = create_deep_agent()\n"
            "second = create_deep_agent(subagents=[helper])\nthird = create_deep_agent()",
            [("first", "Deep Agents"), ("second", "Deep Agents"), ("third", "Deep Agents")],
        ),
        # A function that can be run is an agent, though one that can't be run calls it.
        (
            STATE_GRAPH + "def build():\n    return builder.compile()\n"
            "def configured(model):\n    return build().with_config(model=model)",
            [("build", "LangGraph")],
        ),
        # gg-eval's call fits these: `config` comes first, and the rest can be left out.
        (STATE_GRAPH + "def build(config, *, debug=False):\n    return builder.compile(debug=debug)", MADE_BY_BUILD),
        (STATE_GRAPH + "def build(config=None, name='a', **rest):\n    return builder.compile()", MADE_BY_BUILD),
        # A function that hands back the file's graph hands back that one, and not another.
        (
            STATE_GRAPH + "graph = builder.compile()\ndef get_graph():\n    return graph\napp = get_graph()",
            [("app", "LangGraph")],
        ),
        # Breakpoints that are switched off, and a state whose fields come from somewhere else.
        (STATE_GRAPH + "graph = builder.compile(interrupt_before=[], interrupt_after=None)", [("graph", "LangGraph")]),
        (
            "from langgraph.graph import MessagesState, StateGraph\nclass State(MessagesState):\n    topic: str\n"
            "graph = StateGraph(State).compile()",
            [("graph", "LangGraph")],
        ),
        (
            "from langgraph.graph import StateGraph\nclass Asked(TypedDict):\n    messages: list\n"
            "class State(Asked):\n    topic: str\ngraph = StateGraph(State).compile()",
            [("graph", "LangGraph")],
        ),
        (
            "from langgraph.graph import MessagesState, StateGraph\nclass Asked(TypedDict):\n    topic: str\n"
            "graph = StateGraph(MessagesState, input_schema=Asked).compile()",
            [("graph", "LangGraph")],
        ),
        (
            "from langgraph.graph import StateGraph\nclass State(TypedDict):\n    topic: str\n"
            "graph = StateGraph(State, output_schema=MessagesState).compile()",
            [("graph", "LangGraph")],
        ),
        # Breakpoints that the code doesn't spell out may be none at all.
        (STATE_GRAPH + "stops = []\ngraph = builder.compile(interrupt_before=stops)", [("graph", "LangGraph")]),
        # The config comes first, whatever the function calls it.
        (STATE_GRAPH + "def build(cfg):\n    return builder.compile()", MADE_BY_BUILD),
        (STATE_GRAPH + "def build(settings: RunnableConfig):\n    return builder.compile()", MADE_BY_BUILD),
        # A name that the file takes away again is gone.
        (STATE_GRAPH + "graph = builder.compile()\nalias = graph\ndel alias", [("graph", "LangGraph")]),
        # In the order it's written, though the `else` belongs to the block for running as a script.
        (
            STATE_GRAPH + "if __name__ == '__main__':\n    pass\nelse:\n    graph = None\ngraph = builder.compile()",
            [("graph", "LangGraph")],
        ),
        # A builder that the file never compiles can be run, but next to a graph it's most likely unfinished.
        (STATE_GRAPH, [("builder", "LangGraph")]),
        (STATE_GRAPH + "graph = builder.compile()\nother = StateGraph(MessagesState)", [("graph", "LangGraph")]),
        # What only runs as a script comes after the `else` here, and a function can be made on the way.
        (
            STATE_GRAPH + "if __name__ != '__main__':\n    graph = builder.compile()\nelse:\n    graph = None",
            [("graph", "LangGraph")],
        ),
        (
            STATE_GRAPH
            + "if __name__ == '__main__':\n    pass\nelse:\n    def build():\n        return builder.compile()",
            MADE_BY_BUILD,
        ),
        # The function is the one that has the name last.
        (STATE_GRAPH + "build = None\ndef build():\n    return builder.compile()", MADE_BY_BUILD),
        # A function that returns what another hands over through `with` can be run, as gg-eval goes into the `with`.
        (
            STATE_GRAPH + "from contextlib import contextmanager\n@contextmanager\ndef held(model):\n"
            "    yield builder.compile()\ndef build():\n    return held('a model')",
            MADE_BY_BUILD,
        ),
        (STATE_GRAPH + "def build(*args):\n    return builder.compile()", MADE_BY_BUILD),
        (
            STATE_GRAPH + "from langchain_core.runnables import RunnableConfig as RC\n"
            "def build(settings: RC):\n    return builder.compile()",
            MADE_BY_BUILD,
        ),
        (STATE_GRAPH + "graph = builder.compile(interrupt_before=options['stops'])", [("graph", "LangGraph")]),
        # What a function hands over through `with` isn't what calling it gives.
        (
            STATE_GRAPH + "from contextlib import contextmanager as cm\n@cm\ndef build():\n"
            "    yield builder.compile()\ngraph = build()",
            MADE_BY_BUILD,
        ),
        # The same graph, though the function gives it a name of its own on the way.
        (
            STATE_GRAPH + "graph = builder.compile()\ndef get():\n    result = graph\n    return result\napp = get()",
            [("app", "LangGraph")],
        ),
        # The graph was made while the function was still there.
        (STATE_GRAPH + "def make():\n    return builder.compile()\ngraph = make()\ndel make", [("graph", "LangGraph")]),
        # Saying what type a name has doesn't give it a new value.
        (STATE_GRAPH + "graph = builder.compile()\ngraph: object", [("graph", "LangGraph")]),
        (
            STATE_GRAPH + "graph = builder.compile()\nreal, other = graph, None\ndel graph",
            [("real", "LangGraph")],
        ),
        (STATE_GRAPH + "a, b = builder.compile(), 1", [("a", "LangGraph")]),
        # Config under other names for its type.
        (
            STATE_GRAPH + "from langchain_core.runnables import RunnableConfig\n"
            "def build(settings: RunnableConfig | None = None):\n    return builder.compile()",
            MADE_BY_BUILD,
        ),
        (STATE_GRAPH + "def build(settings: 'RunnableConfig'):\n    return builder.compile()", MADE_BY_BUILD),
        # No breakpoints, as far as the code shows.
        (STATE_GRAPH + "graph = builder.compile(interrupt_before=[*others])", [("graph", "LangGraph")]),
        (STATE_GRAPH + "stops = []\ngraph = builder.compile(interrupt_before=stops)", [("graph", "LangGraph")]),
        (
            STATE_GRAPH + "from typing import TYPE_CHECKING\nif not TYPE_CHECKING:\n    graph = builder.compile()\n"
            "else:\n    graph = None",
            [("graph", "LangGraph")],
        ),
        # Compiled only when started as a script, so the builder is what there is when the file is imported.
        (STATE_GRAPH + "if __name__ == '__main__':\n    graph = builder.compile()", [("builder", "LangGraph")]),
        (
            STATE_GRAPH + "from typing import TYPE_CHECKING\ndef make():\n    if TYPE_CHECKING:\n"
            "        return builder.compile()",
            [("builder", "LangGraph")],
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
        # Only a type checker reads this.
        "from typing import TYPE_CHECKING\nfrom deepagents import create_deep_agent\n"
        "if TYPE_CHECKING:\n    agent = create_deep_agent()",
        "import typing\nif typing.TYPE_CHECKING and True:\n    from deepagents import create_deep_agent\n"
        "agent = create_deep_agent()",
        "from typing import TYPE_CHECKING as TC\nfrom deepagents import create_deep_agent\n"
        "if TC:\n    agent = create_deep_agent()",
        # The function's name now belongs to something else, or to nothing.
        "from deepagents import create_deep_agent\ndef make():\n    return create_deep_agent()\nmake = None",
        "from deepagents import create_deep_agent\ndef make():\n    return create_deep_agent()\nmake: object = None",
        "from deepagents import create_deep_agent\ndef make():\n    return create_deep_agent()\ndel make",
        "from deepagents import create_deep_agent\nagent = create_deep_agent()\nx = 0\ndel (agent, x)",
        "from deepagents import create_deep_agent\nif __name__ != '__main__':\n    agent = None\n"
        "else:\n    agent = create_deep_agent()",
        # This would be handed gg-eval's config, which isn't what it asks for.
        "from deepagents import create_deep_agent\ndef make(settings: ModelConfig):\n    return create_deep_agent()",
        # The file's own function has taken the imported name.
        "from langchain.agents import create_agent\ndef create_agent():\n    return {}\nagent = create_agent()",
        # The name now belongs to something else.
        "from deepagents import create_deep_agent\nagent = create_deep_agent()\nimport math as agent",
        "from deepagents import create_deep_agent\nagent = create_deep_agent()\nclass agent: ...",
        "from deepagents import create_deep_agent\nagent = create_deep_agent()\ndef agent(question): ...",
        "from deepagents import create_deep_agent\nagent = create_deep_agent()\nfor agent in []: ...",
        "from deepagents import create_deep_agent\ndef make():\n    return create_deep_agent()\n"
        "def make(a, b):\n    return a",
        # Only a type checker reads these, or a script runs them, wherever they are.
        "from typing import TYPE_CHECKING\nfrom deepagents import create_deep_agent\n"
        "if True:\n    if TYPE_CHECKING:\n        agent = create_deep_agent()",
        "from typing import TYPE_CHECKING\nfrom deepagents import create_deep_agent\n"
        "def make():\n    if TYPE_CHECKING:\n        return create_deep_agent()",
        "from deepagents import create_deep_agent\n"
        "def make():\n    if __name__ == '__main__':\n        return create_deep_agent()",
        # The function it calls needs an argument that it doesn't give.
        "from deepagents import create_deep_agent\ndef build(model):\n    return create_deep_agent(model)\n"
        "def make():\n    return build()",
        # Nothing adds a node to it, so there is nothing to run.
        "from langgraph.graph import MessagesState, StateGraph\nbuilder = StateGraph(MessagesState)",
        "from langgraph.graph import MessagesState, StateGraph\ndef make():\n    return StateGraph(MessagesState)",
        # Added to when it is started as a script, so it isn't finished when the file is imported.
        STATE_GRAPH + "if __name__ == '__main__':\n    builder.add_node('more', more)\n    graph = builder.compile()",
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
        ("class Bots(Base):\n    lead = create_deep_agent()", "inside class Bots"),
        ("class Bot:\n    def __init__(self, m):\n        self.agent = create_deep_agent(m)", "inside Bot.__init__()"),
        # It could need arguments, or make something else, which this file doesn't show.
        ("class Bot(Base):\n    def __init__(self):\n        self.a = create_deep_agent()", "inside Bot.__init__()"),
        (
            "@dataclass\nclass Bot:\n    m: str\n    def make(self):\n        return create_deep_agent()",
            "inside Bot.make()",
        ),
        ("class Bot:\n    def make(self, tools):\n        return create_deep_agent(tools)", "inside Bot.make()"),
        # Kept nowhere that gg-eval could get it from.
        ("class Bot:\n    def ask(self, q):\n        return create_deep_agent().invoke(q)", "inside Bot.ask()"),
        ("def outer():\n    def inner():\n        return create_deep_agent()\n    use(inner)", "inside outer()"),
        ("if __name__ == '__main__':\n    agent = create_deep_agent()", 'under `if __name__ == "__main__"`'),
        ("agents = {'a': create_deep_agent()}", "at the top of the file, but not in a variable of its own"),
        (
            "if __name__ == '__main__' and DEBUG:\n    agent = create_deep_agent()",
            'under `if __name__ == "__main__"`',
        ),
        # The variable holds a graph that isn't finished until the function is called.
        (
            "from langgraph.graph import StateGraph\nbuilder = StateGraph(MessagesState)\n"
            "def build(model):\n    builder.add_node('reply', model)\n    return builder.compile()",
            "build() takes arguments",
        ),
        (
            "from langgraph.graph import StateGraph\ngraph = StateGraph(MessagesState).compile(interrupt_before=['a'])",
            "graph stops at a breakpoint, and nobody is there to continue it during an eval",
        ),
        (
            "from langgraph.prebuilt import create_react_agent\ndef make():\n"
            "    return create_react_agent(model, [], interrupt_after=['tools'])",
            "make stops at a breakpoint, and nobody is there to continue it during an eval",
        ),
        (
            "from langgraph.graph import StateGraph\nclass Base(BaseModel):\n    topic: str\n"
            "class State(Base):\n    count: int\nflow = StateGraph(State).compile()",
            "flow has no `messages` in its state, which is where the question goes",
        ),
        (
            "from langgraph.graph import StateGraph\nclass State(TypedDict):\n    topic: str\n"
            "flow = StateGraph(State, input_schema=State).compile()",
            "flow has no `messages` in its state, which is where the question goes",
        ),
        # The question goes in, but the answer isn't among what comes back.
        (
            "from langgraph.graph import MessagesState, StateGraph\nclass Out(TypedDict):\n    topic: str\n"
            "flow = StateGraph(MessagesState, output_schema=Out).compile()",
            "flow has no `messages` in its state, which is where the question goes",
        ),
        (
            "from langgraph.graph import MessagesState, StateGraph\nfrom typing_extensions import TypedDict as TD\n"
            "class State(TD):\n    topic: str\nflow = StateGraph(State, input_schema=MessagesState).compile()",
            "flow has no `messages` in its state, which is where the question goes",
        ),
        # A function that returned this one wouldn't make it run.
        (
            "from langgraph.prebuilt import create_react_agent\ndef make(model):\n"
            "    return create_react_agent(model, [], interrupt_before=['tools'])",
            "make() stops at a breakpoint, and nobody is there to continue it during an eval",
        ),
        (
            STATE_GRAPH + "stops = ['reply']\ngraph = builder.compile(interrupt_before=stops)",
            "graph stops at a breakpoint, and nobody is there to continue it during an eval",
        ),
        (
            "from langgraph.graph import StateGraph\nfrom typing_extensions import TypedDict\n"
            "State = TypedDict('State', {'topic': str})\nflow = StateGraph(State).compile()",
            "flow has no `messages` in its state, which is where the question goes",
        ),
        # Where it is, and that a function wouldn't make it run either.
        (
            STATE_GRAPH + "class Bot:\n    graph = builder.compile(interrupt_before=['reply'])",
            "inside class Bot, and it stops at a breakpoint, and nobody is there to continue it during an eval",
        ),
        # The state is a class of the function's own, though another function has one of the same name.
        (
            "from langgraph.graph import StateGraph\ndef other():\n    class State(MessagesState): ...\n"
            "def flow():\n    class State(TypedDict):\n        n: int\n    return StateGraph(State)",
            "flow has no `messages` in its state, which is where the question goes",
        ),
    ],
)
def test_says_where_an_agent_is_out_of_reach(code, where):
    assert found("from deepagents import create_deep_agent\n" + code) == ([], [where])


def test_out_of_reach_is_left_out_when_the_file_has_an_agent():
    code = "from deepagents import create_deep_agent\nagent = create_deep_agent()\ndef node(state):\n"
    assert found(code + "    return create_deep_agent().invoke(state)") == ([("agent", "Deep Agents")], [])


def test_says_which_line():
    code = (
        "from deepagents import create_deep_agent\n\nclass Bot:\n    def __init__(self, m):\n        self.tools = []\n"
    )
    [where] = read((code + "        self.agent = create_deep_agent()\n").encode()).out_of_reach
    assert (where.line, where.why) == (6, "inside Bot.__init__()")
    [where] = read(
        b"from deepagents import create_deep_agent\n\ndef build(model):\n    return create_deep_agent()"
    ).out_of_reach
    assert (where.line, where.why) == (3, "build() takes arguments")


def test_classes_made_from_many_others_are_read_once_each():
    classes = "class S0(TypedDict):\n    n: int\n" + "".join(
        f"class S{n}({', '.join(f'S{m}' for m in reversed(range(n)))}): ...\n" for n in range(1, 60)
    )
    code = "from langgraph.graph import StateGraph\n" + classes + "flow = StateGraph(S59).compile()"
    assert found(code)[1] == ["flow has no `messages` in its state, which is where the question goes"]


def test_uses_the_name_the_code_gives():
    code = "from langchain.agents import create_agent\nagent = create_agent(model, name='research')\n"
    assert read(code.encode()).agents[0].made.name == "research"
    assert read((STATE_GRAPH + "g = builder.compile(name='support')").encode()).agents[0].made.name == "support"


def test_other_names_for_the_same_graph_are_kept_with_it():
    code = "from deepagents import create_deep_agent\nagent = create_deep_agent()\ngraph = agent\n"
    [agent] = read((code + "def get():\n    return graph\n").encode()).agents
    assert (agent.name, agent.also) == ("graph", ["agent", "get"])


@pytest.mark.parametrize(
    "code", ["from deepagents import {{ cookiecutter.name }}", "agent = create_deep_agent()\nreturn"]
)
def test_a_file_python_cannot_run(code):
    with pytest.raises(SyntaxError):
        read(code.encode())


def test_a_state_made_by_calling_typeddict_can_have_messages():
    code = "from langgraph.graph import StateGraph\nfrom typing import TypedDict\n"
    code += "State = TypedDict('State', {'messages': list})\nflow = StateGraph(State).compile()"
    assert found(code) == ([("flow", "LangGraph")], [])


@pytest.mark.parametrize(
    ("code", "name", "there"),
    [
        ("graph = make()", "graph", True),
        ("graph = make()", "agent", False),
        ("from .graphs import agent", "agent", True),
        ("def agent(): ...", "agent", True),
        ("if DEBUG:\n    agent = make()", "agent", True),
        ("def make():\n    agent = build()", "agent", False),
        # The code may give it a value without spelling out its name.
        ("from graphs import *", "agent", True),
        ("def __getattr__(name): ...", "agent", True),
        ("globals().update(made)", "agent", True),
        ("def make():\n    global agent\n    agent = build()", "agent", True),
        ("class Bot: ...", "Bot.graph", True),
    ],
)
def test_whether_a_file_has_a_name(code, name, there):
    assert defines(code.encode(), name) == there


@pytest.mark.parametrize(
    ("code", "names"),
    [
        ("class Bot:\n    def __init__(self):\n        self.agent = create_deep_agent()", ["Bot.agent"]),
        ("class Bot:\n    def make(self):\n        return create_deep_agent()", ["Bot.make"]),
        ("class Bot:\n    @staticmethod\n    async def make():\n        return create_deep_agent()", ["Bot.make"]),
        ("class Bots:\n    lead = create_deep_agent()", ["Bots.lead"]),
        # What can be left out isn't needed, whatever a method calls its first argument.
        (
            "class Bot(object):\n    def __init__(this, model='m', *, tools=()):\n        this.model = model\n"
            "        this.agent = this.build()\n    def build(this):\n        return create_deep_agent(this.model)",
            ["Bot.agent"],
        ),
        # Built up in one method and finished in another.
        (
            STATE_GRAPH + "class Flow:\n    def __init__(self):\n        self.steps = StateGraph(MessagesState)\n"
            "        self.steps.add_node('reply', reply)\n    def app(self):\n        return self.steps.compile()\n"
            "builder = None",
            ["Flow.app"],
        ),
        # A private name is one that Python changes.
        ("class Bot:\n    def __init__(self):\n        self.__graph = create_deep_agent()", ["Bot._Bot__graph"]),
        ("class _Bot:\n    def __make(self):\n        return create_deep_agent()", ["_Bot._Bot__make"]),
        ("class Bot:\n    __graph = create_deep_agent()", ["Bot._Bot__graph"]),
        ("class __:\n    __graph = create_deep_agent()", ["__.__graph"]),
        # The file's own function, which Python would look for as `_Bot__make`.
        (
            "def __make():\n    return create_deep_agent()\nclass Bot:\n    def go(self):\n        return __make()",
            ["__make"],
        ),
        ("def __m(x):\n    return create_deep_agent()\nclass Bot:\n    def go(self):\n        return __m(1)", []),
        # What one class calls something is nothing to another.
        (
            "class A:\n    def __init__(self):\n        made = create_deep_agent()\n        self.a = made\n"
            "class B:\n    def __init__(self, made=None):\n        self.b = made\n"
            "class C:\n    def __init__(self):\n        self.c = made",
            ["A.a"],
        ),
        # An argument that hides a graph of the file.
        ("lead = create_deep_agent\nclass Bot:\n    def __init__(self, lead=None):\n        self.lead = lead", []),
        # The file's own agent is the way to it.
        ("class Bot:\n    def make(self):\n        return create_deep_agent()\nagent = create_deep_agent()", ["agent"]),
        # The class is gone by the time the file has been imported.
        ("class Bot:\n    def make(self):\n        return create_deep_agent()\nBot = trace(Bot)", []),
    ],
)
def test_finds_what_a_class_gives_when_nothing_needs_arguments(code, names):
    assert [name for name, _ in found("from deepagents import create_deep_agent\n" + code)[0]] == names


def test_a_file_with_many_classes_is_read_no_more_often(monkeypatch):
    done = {"_Reader": 0, "_asks": 0}

    def counted(name, was):
        def count(*args, **more):
            done[name] += 1
            return was(*args, **more)

        return count

    for name in done:
        monkeypatch.setattr(find_python, name, counted(name, getattr(find_python, name)))

    def reads(classes: int) -> tuple[int, int]:
        done.update({"_Reader": 0, "_asks": 0})
        lines = (f"class C{n}:\n    def __init__(self):\n        self.a = create_deep_agent()" for n in range(classes))
        [agents, _] = found("from deepagents import create_deep_agent\n" + "\n".join(lines))
        assert len(agents) == classes
        return done["_Reader"], done["_asks"]

    (few, asked), (more, asked_more), (most, asked_most) = reads(2), reads(32), reads(62)
    assert few == more == most and asked_more - asked == asked_most - asked_more


def test_only_the_imports_that_making_a_class_runs_count_for_it():
    code = "from deepagents import create_deep_agent\n"
    for name, level in (("A", "."), ("B", "...")):
        code += f"class {name}:\n    def __init__(self):\n        from {level}x import y\n"
        code += "        self.a = create_deep_agent()\n"
    assert {a.name: a.packages for a in read(code.encode()).agents} == {"A.a": 1, "B.a": 3}


def project(**files: str) -> dict[str, File]:
    """Files next to each other that can import each other by name or with a dot."""
    made: dict[str, File] = {}

    def look(name: str) -> tuple[File, str] | None:
        module, _, called = name.lstrip(".").rpartition(".")
        return (made[module], called) if module in made else None

    made.update({name: File(code.encode, look) for name, code in files.items()})
    return made


LACKS = "flow has no `messages` in its state, which is where the question goes"


@pytest.mark.parametrize(
    ("imports", "files", "why"),
    [
        ("from .state import State", {"state": "class State(TypedDict):\n    topic: str"}, [LACKS]),
        ("from state import S as State", {"state": "class S(BaseModel):\n    topic: str"}, [LACKS]),
        ("from .state import State", {"state": "class State(TypedDict):\n    messages: list"}, []),
        # Made from a class of a third file, and handed on by one between them.
        (
            "from .parts import State",
            {
                "parts": "from .state import State",
                "state": "from .base import Base\nclass State(Base):\n    topic: str",
                "base": "class Base(TypedDict):\n    n: int",
            },
            [LACKS],
        ),
        (
            "from .state import State",
            {"state": "from langgraph.graph import MessagesState\nclass State(MessagesState):\n    topic: str"},
            [],
        ),
        # Not to be told from here.
        ("from elsewhere import State", {}, []),
        ("from .state import State", {"state": "from .state import State"}, []),
        ("from .state import State", {"state": "class State(:"}, []),
        ("from .state import State", {"state": "from .base import BaseModel\nclass State(BaseModel):\n    n: int"}, []),
    ],
)
def test_a_state_is_followed_into_the_file_it_comes_from(imports, files, why):
    code = f"from langgraph.graph import StateGraph\n{imports}\nflow = StateGraph(State).add_node('a', a).compile()"
    flow = project(flow=code, **files)["flow"]
    in_file = read(flow.source(), flow.look)
    assert [o.why for o in in_file.out_of_reach] == why and len(in_file.agents) == (not why)
    assert cant_answer(flow, "flow") == (why[0].removeprefix("flow ") if why else "")


def test_a_state_is_followed_through_the_module_it_is_in():
    code = "from langgraph.graph import StateGraph\nfrom . import state\nflow = StateGraph(state.State).compile()"
    files = {"state": "class State(TypedDict):\n    topic: str"}
    assert cant_answer(project(flow=code, **files)["flow"], "flow") == LACKS.removeprefix("flow ")


def test_a_named_graph_that_another_file_builds_is_looked_up_there():
    team = "from langgraph.graph import StateGraph\nclass State(TypedDict):\n    topic: str\n"
    team += "class Editor:\n    def __init__(self, task): ...\n    def team(self):\n        return StateGraph(State)"
    code = "from .team import Editor\neditor = Editor({'topic': 'x'})\ngraph = editor.team()\ngraph = graph.compile()"
    assert cant_answer(project(flow=code, team=team)["flow"], "graph") == LACKS.removeprefix("flow ")
    # One of its graphs could be the one.
    team += "\n    def other(self):\n        return StateGraph(MessagesState)"
    assert cant_answer(project(flow=code, team=team)["flow"], "graph") == ""


ASKS = "def ask(state):\n    interrupt('OK?')\n"
INPUT = "def ask(state):\n    return input('OK?')\ndef tell(state): ...\n"


@pytest.mark.parametrize(
    ("code", "files", "asks"),
    [
        ("from langgraph.types import interrupt\n" + ASKS, {}, True),
        ("from .human import ask", {"human": "from langgraph.types import interrupt\n" + ASKS}, True),
        ("from .human import TOOLS", {"human": f"from langgraph.types import interrupt\n{ASKS}TOOLS = [ask]"}, True),
        # Another function of that file does.
        ("from .human import tell", {"human": f"from langgraph.types import interrupt\n{ASKS}def tell(): ..."}, False),
        ("def interrupt(x): ...\n" + ASKS, {}, False),
        ("agent = create_agent(m, interrupt_on={'send': True})", {}, True),
        ("agent = create_agent(m, interrupt_on={})", {}, False),
        ("def ask(state):\n    return input('OK?')\nbuilder.add_node('ask', ask)", {}, True),
        ("@tool\ndef ask(q):\n    return input(q)", {}, True),
        ("def ask(q):\n    return input(q)\ntools = [ask]", {}, True),
        # Given to the graph here, and written in another file.
        ("from steps import ask as do\nbuilder.add_node('ask', do)", {"steps": INPUT}, True),
        ("import steps\nbuilder.add_node('ask', steps.ask)", {"steps": INPUT}, True),
        ("from . import steps\ntools = [steps.ask]", {"steps": INPUT}, True),
        ("import steps\nbuilder.add_node('tell', steps.tell)", {"steps": INPUT}, False),
        ("from steps import ask", {"steps": INPUT}, False),
        # A chat in the terminal, beside the graph.
        ("def chat():\n    graph.invoke(input('> '))", {}, False),
        ("if __name__ == '__main__':\n    graph.invoke(input('> '))", {}, False),
    ],
)
def test_whether_a_graph_may_ask_a_person(code, files, asks):
    flow = project(flow=f"{STATE_GRAPH}graph = builder.compile()\n{code}\n", **files)["flow"]
    assert [a.asks_a_person for a in read(flow.source(), flow.look).agents if a.name == "graph"] == [asks]
    assert cant_answer(flow, "graph").startswith("may stop to ask a person") == asks


FLOWS = "from langgraph.graph import MessagesState, StateGraph\nfrom langgraph.types import interrupt\n"
FLOWS += "from deepagents import create_deep_agent\n"
# Each has a step called `ask`, which only the one of `bold` stops in.
MAKES = "def {0}():\n    flow = StateGraph(MessagesState)\n    flow.add_node('ask', {1})\n    return flow.compile()\n"


@pytest.mark.parametrize(
    ("code", "asking"),
    [
        ("calm = create_deep_agent()\nbold = create_deep_agent(interrupt_on={'send': True})", {"bold"}),
        (f"{ASKS}calm = create_deep_agent(tools=[])\nbold = create_deep_agent(tools=[ask])", {"bold"}),
        # Through other variables and functions, and what is added to them.
        (
            f"{ASKS}def tell(): ...\ntools = []\ntools.append(tell)\nothers = []\nothers.append(ask)\n"
            "calm = create_deep_agent(tools=tools)\nbold = create_deep_agent(tools=[*others])",
            {"bold"},
        ),
        (
            f"{ASKS}def tell(): ...\none = StateGraph(MessagesState)\none.add_node('a', tell)\ncalm = one.compile()\n"
            "two = StateGraph(MessagesState)\n_ = two.add_node('a', ask).add_edge('a', 'b')\nbold = two.compile()",
            {"bold"},
        ),
        # What a function calls its own is nothing to another.
        (f"{ASKS}def tell(): ...\n" + MAKES.format("calm", "tell") + MAKES.format("bold", "ask"), {"bold"}),
        ("from .human import ask, tell\ncalm = create_deep_agent([tell])\nbold = create_deep_agent([ask])", {"bold"}),
        (
            "from . import human\ncalm = create_deep_agent([human.tell])\nbold = create_deep_agent([human.ask])",
            {"bold"},
        ),
        # In classes.
        (
            f"{ASKS}class A:\n    def __init__(self):\n        self.calm = create_deep_agent()\n"
            "class B:\n    def __init__(self):\n        self.bold = self.make()\n"
            "    def make(self):\n        return create_deep_agent([ask])",
            {"B.bold"},
        ),
        (
            "class A:\n    def __init__(self):\n        self.calm = create_deep_agent()\n"
            "class B:\n    def __init__(self):\n        self.bold = create_deep_agent([self.ask, Kit.ask])\n"
            "    def ask(self, what):\n        interrupt(what)\n"
            "class Kit:\n    @staticmethod\n    def ask(what):\n        interrupt(what)",
            {"B.bold"},
        ),
        # Both use it, or the code doesn't show which one does.
        (f"{ASKS}tools = [ask]\ncalm = create_deep_agent(tools)\nbold = create_deep_agent(tools)", {"calm", "bold"}),
        (f"{ASKS}calm = create_deep_agent()\nbold = create_deep_agent()", {"calm", "bold"}),
        (
            f"{ASKS}flow = StateGraph(MessagesState)\ncalm = flow.compile()\ndef add(to):\n    to.add_node('a', ask)\n"
            "add(flow)\nbold = create_deep_agent([ask])",
            {"calm", "bold"},
        ),
    ],
)
def test_which_graph_of_a_file_may_ask_a_person(code, asking):
    human = f"from langgraph.types import interrupt\n{ASKS}def tell(): ..."
    flow = project(flow=FLOWS + code, human=human)["flow"]
    agents = read(flow.source(), flow.look).agents
    assert len(agents) == 2 and {a.name for a in agents if a.asks_a_person} == asking
    if "class" not in code:
        assert {a.name for a in agents if cant_answer(flow, a.name)} == asking
