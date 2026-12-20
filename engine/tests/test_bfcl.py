"""BFCL multi-turn, with made-up tasks and a made-up backend, and agents that take the eval's own tools."""

import asyncio
import json
import sys
import tempfile
import time
from collections import Counter
from dataclasses import replace

import anyio
import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from typer.testing import CliRunner

from gg_eval import agent_model
from gg_eval import run as run_module
from gg_eval.cli import app


class Tally:
    """Made up for these tests, as a backend of BFCL's: a count that its methods change, which the eval checks."""

    def __init__(self):
        self.count = 0

    def _load_scenario(self, config, long_context=False):
        self.count = config.get("count", 0)

    def add(self, amount: int) -> dict:
        self.count += amount
        return {"count": self.count}

    def reset(self) -> dict:
        self.count = 0
        return {"count": self.count}


def doc(name: str, description: str, properties: dict | None = None) -> dict:
    """A function's doc, as BFCL gives it."""
    return {
        "name": name,
        "description": description,
        "parameters": {"type": "dict", "properties": properties or {}, "required": list(properties or {})},
    }


ADD = doc("add", "Adds to the count.", {"amount": {"type": "integer", "description": "How much to add."}})
RESET = doc("reset", "Sets the count to zero.")


def made_up_task(task_id: str, category: str, turns: list[list[str]], truth: list[list[str]], **more) -> Sample:
    """Made up for these tests: the eval's own tasks must not be in this repository. As the eval makes its tasks."""
    return Sample(
        id=task_id,
        input=[],
        target=str(truth),
        metadata={
            # The docs of the tools it has from the start. Those it holds back come with the turn that adds them.
            "tools": [ADD] if more.get("missed") else [ADD, RESET],
            "missed_function": more.get("missed", {}),
            "missed_function_docs": more.get("missed_docs", {}),
            "excluded_function": [],
            "initial_config": {"Tally": {"count": 0}},
            "involved_classes": ["Tally"],
            "turns": [[{"role": "user", "content": text} for text in turn] for turn in turns],
            "raw_ground_truth": truth,
            "category_name": category,
            "scorer": "multi_turn",
            "language": "python",
            "long_context": False,
        },
    )


TASKS = [
    # Reset is held back until the last turn, which says only that there are more tools.
    made_up_task(
        "multi_turn_miss_func_0",
        "multi_turn_miss_func",
        [["Add 2."], ["Reset the count."], []],
        [["add(amount=2)"], [], ["reset()"]],
        missed={"2": ["reset"]},
        missed_docs={"2": [RESET]},
    ),
    # Asks for 3 where the answer is 5, so it is graded wrong.
    made_up_task("multi_turn_base_0", "multi_turn_base", [["Add 3."]], [["add(amount=5)"]]),
]


def made_up_eval(_grader) -> Task:
    from inspect_evals.bfcl.bfcl import bfcl_scorer, bfcl_solver

    # The eval's own solver and scorer, with tasks in the order it sorts them in.
    return Task(
        dataset=MemoryDataset(sorted(TASKS, key=lambda s: str(s.id))), solver=bfcl_solver(), scorer=bfcl_scorer()
    )


@pytest.fixture(autouse=True)
def eval_and_backend(monkeypatch):
    from inspect_evals.bfcl.backends import loader

    runner = replace(run_module.TASKS["bfcl_multi_turn"], task=made_up_eval)
    monkeypatch.setitem(run_module.TASKS, "bfcl_multi_turn", runner)
    monkeypatch.setitem(loader._state, "loaded_classes", {"Tally": Tally})


# A chat model that adds and resets as it's asked to, with the tools it has, and says what it saw. Each call reports
# 12 tokens.
COUNTER = """
import re
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

class Counter(BaseChatModel):
    names: list = []

    @property
    def _llm_type(self):
        return "counter"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"names": [getattr(t, "name", None) for t in tools]})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        last = messages[-1]
        said = [m.text for m in messages if m.type == "human"]
        if last.type == "tool":
            message = AIMessage(f"Done: {last.text}. You have said {len(said)} things.")
        elif number := re.search(r"Add (\\d+)", last.text):
            call = {"id": f"call_{len(messages)}", "name": "add", "args": {"amount": int(number[1])}}
            message = AIMessage("", tool_calls=[call])
        elif "reset" not in self.names:
            message = AIMessage("I have no tool to reset with.")
        else:
            message = AIMessage("", tool_calls=[{"id": f"call_{len(messages)}", "name": "reset", "args": {}}])
        message.usage_metadata = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        return ChatResult(generations=[ChatGeneration(message=message)])
"""

GRAPH = """
import json
import pathlib
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from counter import Counter

def note(tools, system_prompt):
    with open("built", "a", encoding="utf-8") as f:
        f.write(json.dumps({"tools": [t.name for t in tools], "system": system_prompt}) + "\\n")

def with_tools(tools, system_prompt):
    note(tools, system_prompt)
    model = Counter().bind_tools(tools)

    def agent(state):
        system = [("system", system_prompt)] if system_prompt else []
        return {"messages": [model.invoke([*system, *state["messages"]])]}

    return (
        StateGraph(MessagesState)
        .add_node(agent)
        .add_node("tools", ToolNode(tools))
        .add_edge(START, "agent")
        .add_conditional_edges("agent", tools_condition)
        .add_edge("tools", "agent")
        .compile()
    )

def fails_once(tools, system_prompt):
    graph = with_tools(tools, system_prompt)

    def check(state):
        if state["messages"][-1].content == "Add 3." and not pathlib.Path("failed").exists():
            pathlib.Path("failed").touch()
            raise RuntimeError("Failed the first time")
        return {}

    outer = StateGraph(MessagesState).add_node("check", check).add_node("graph", graph)
    return outer.add_edge(START, "check").add_edge("check", "graph").compile()
"""

DEEP = """
from deepagents import create_deep_agent
from counter import Counter
from graph import note

def with_tools(tools, system_prompt):
    note(tools, system_prompt)
    return create_deep_agent(model=Counter(), tools=tools, system_prompt=system_prompt or None)
"""

PLAIN = """
def make_chat(tools, system_prompt):
    return lambda message: "Hello."
"""


@pytest.fixture
def started(monkeypatch):
    """The agents' processes, to check that none is left running."""
    processes = []
    open_process = anyio.open_process

    async def recorded(*args, **kwargs):
        processes.append(await open_process(*args, **kwargs))
        return processes[-1]

    monkeypatch.setattr(anyio, "open_process", recorded)
    yield processes
    began = time.monotonic()
    while any(p.returncode is None for p in processes) and time.monotonic() - began < 5:
        time.sleep(0.05)


@pytest.fixture
def repo(tmp_path, started):
    (tmp_path / "counter.py").write_text(COUNTER, encoding="utf-8")
    (tmp_path / "graph.py").write_text(GRAPH, encoding="utf-8")
    (tmp_path / "deep.py").write_text(DEEP, encoding="utf-8")
    (tmp_path / "plain.py").write_text(PLAIN, encoding="utf-8")
    python = f"python: '{sys.executable}'"
    (tmp_path / "gg-eval.yaml").write_text(f"""agents:
  - {{name: graph, type: langgraph, graph: 'graph.py:with_tools', with_tools: 'graph.py:with_tools', {python}}}
  - {{name: fails_once, type: langgraph, graph: 'graph.py:with_tools', with_tools: 'graph.py:fails_once', {python}}}
  - {{name: deep, type: langgraph, graph: 'deep.py:with_tools', with_tools: 'deep:with_tools', {python}}}
  - {{name: plain, type: python, entry: 'plain:make_chat', with_tools: 'plain:make_chat', {python}}}
  - {{name: claude, type: claude-code, model: claude-test}}
""")
    return tmp_path


def gg_eval(repo, agent, *args):
    return CliRunner().invoke(app, ["run", "bfcl_multi_turn", "--repo", str(repo), "--agent", agent, *args])


def json_run(repo, agent, *args) -> dict:
    result = gg_eval(repo, agent, "--json", *args)
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def samples(log: str) -> dict:
    from inspect_ai.log import read_eval_log

    return {s.id: s for s in read_eval_log(log).samples or []}


@pytest.mark.parametrize("agent", ["graph", "deep"])
def test_an_agent_is_given_the_tools_the_eval_adds_and_keeps_its_conversation(repo, agent):
    run = json_run(repo, agent, "--limit", "2")
    assert (run["scores"], run["errors"]) == ({"correct": 1, "incorrect": 1}, [])
    by_id = {task["id"]: task["outcome"] for task in run["tasks"]}
    assert by_id == {"multi_turn_miss_func_0": "correct", "multi_turn_base_0": "incorrect"}
    # For the task that holds reset back, built with the tools of the start and again when reset was added, and for
    # the other, once with both. With no system prompt, as the eval has none.
    built = (repo / "built").read_text(encoding="utf-8").splitlines()
    assert Counter(built) == Counter(
        json.dumps({"tools": tools, "system": ""}) for tools in (["add"], ["add", "reset"], ["add", "reset"])
    )
    messages = samples(run["log"])["multi_turn_miss_func_0"].messages
    replies = [m.text for m in messages if m.role == "assistant" and not m.tool_calls]
    # It remembered the whole conversation after it was built again, the eval's note on the added tools included.
    assert replies == [
        "Done: {'count': 2}. You have said 1 things.",
        "I have no tool to reset with.",
        "Done: {'count': 0}. You have said 3 things.",
    ]
    if agent == "graph":
        # Five turns of the agent's: two calls of 12 tokens for each that used a tool, and one for the other.
        assert run["agent_tokens"] == 12 * 2 + 12 + 12 * 2 + 12 * 2
        assert (run["grader"], run["user_model"], run["grader_tokens"], run["user_tokens"]) == (None, None, None, None)


def test_what_is_said_after_a_run(repo):
    result = gg_eval(repo, "graph", "--limit", "2")
    assert result.exit_code == 0, result.output
    assert "1 of 2 correct, 1 wrong\n" in result.output
    assert "Checked by the eval itself.\n" in result.output
    assert "Tokens: agent 84\n" in result.output
    assert "The multi-turn part of BFCL" in result.output
    assert "Graded by" not in result.output and "customer" not in result.output


def test_run_and_results_agree(repo):
    run = json_run(repo, "graph", "--limit", "2")
    listed = CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"])
    assert json.loads(listed.stdout) == [run]


@pytest.mark.parametrize(
    ("agent", "why"),
    [
        ("plain", "This eval adds tools part-way through a conversation, and a `type: python` agent can't take them"),
        ("claude", "A Claude Code agent can't be given an eval's tools."),
    ],
)
def test_an_agent_that_cant_take_the_tools_is_refused_before_anything_starts(repo, started, agent, why):
    result = gg_eval(repo, agent, "--limit", "2")
    assert result.exit_code == 1
    assert f"BFCL multi-turn hands the agent its own tools. {why}" in result.output
    assert started == []


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["--grader", "mockllm/model"], "without a grader. Leave out --grader."),
        (["--user-model", "mockllm/model"], "has no customer for a model to play. Leave out --user-model."),
    ],
)
def test_there_is_no_grader_or_customer_to_choose(repo, started, args, why):
    result = gg_eval(repo, "graph", *args)
    assert result.exit_code == 1 and why in result.output
    assert started == []


def test_suggest_says_why_a_python_agent_cant_run_it(repo):
    from gg_eval.agents import load_agent
    from gg_eval.catalog import load_catalog
    from gg_eval.suggest import cant_run

    [e] = [e for e in load_catalog() if e.id == "bfcl_multi_turn"]
    assert cant_run(e, load_agent(repo, "graph")) is None
    assert "can't take them" in (cant_run(e, load_agent(repo, "plain")) or "")


def test_a_task_that_inspect_runs_again_is_counted_once(repo, monkeypatch):
    """Its first agent fails, and Inspect runs it again with a new one, which the log keeps, and the result too."""
    from inspect_ai._control.requeue import requeue_sample
    from inspect_ai.log._samples import sample_active

    generate = agent_model.AgentModel.generate
    requeued = False

    async def requeuing(self, *args, **kwargs):
        nonlocal requeued
        active = sample_active()
        assert active and active.eval_id
        if active.sample.id == "multi_turn_miss_func_0" and not requeued:
            # Kept going until the other task has failed and is to run again, since a run with nothing left ends.
            for _ in range(400):
                again = await requeue_sample(active.eval_id, "multi_turn_base_0", 1)
                if again and again.get("changed"):
                    requeued = True
                    break
                await asyncio.sleep(0.05)
        return await generate(self, *args, **kwargs)

    monkeypatch.setattr(agent_model.AgentModel, "generate", requeuing)
    result = gg_eval(repo, "fails_once", "--limit", "2", "--json", "--progress")
    assert result.exit_code == 0, result.output
    _, *tasks, last = map(json.loads, result.stdout.splitlines())
    assert requeued
    # Three endings for two tasks: the one that failed is in the counts until it ends again.
    assert [task["done"] for task in tasks] == [1, 2, 2] or [task["done"] for task in tasks] == [1, 1, 2]
    assert any(task["errors"] == 1 for task in tasks)
    assert (last["scores"], last["errors"]) == ({"correct": 1, "incorrect": 1}, [])
    assert sorted((task["id"], task["outcome"]) for task in last["tasks"]) == [
        ("multi_turn_base_0", "incorrect"),
        ("multi_turn_miss_func_0", "correct"),
    ]


def test_an_agent_that_fails_is_an_error_and_not_a_wrong_answer(repo):
    (repo / "graph.py").write_text(GRAPH + "\ndef broken(tools, system_prompt):\n    raise RuntimeError('no key')\n")
    yaml = (repo / "gg-eval.yaml").read_text().replace("graph.py:fails_once", "graph.py:broken")
    (repo / "gg-eval.yaml").write_text(yaml)
    run = json.loads(gg_eval(repo, "fails_once", "--limit", "2", "--json").stdout)
    assert run["scores"] == {"correct": 0, "incorrect": 0} and len(run["errors"]) == 2
    assert "RuntimeError: no key" in run["errors"][0]
    assert [task["outcome"] for task in run["tasks"]] == ["error", "error"]


def tool(name: str) -> dict:
    return {"name": name, "description": f"Does {name}.", "parameters": {"type": "object", "properties": {}}}


def talk(repo, kind: str, entry: str, messages: list[dict]) -> list[dict]:
    """Sends the runner each message, and returns what it says back, until it replies or fails."""
    from gg_eval.agents import RUNNER

    async def go() -> list[dict]:
        process = await anyio.open_process(
            [sys.executable, str(RUNNER), kind, entry], cwd=repo, start_new_session=sys.platform != "win32"
        )
        assert process.stdout
        runner = agent_model._Runner(
            process, agent_model.BufferedByteReceiveStream(process.stdout), tempfile.TemporaryFile(), None
        )
        heard = []
        try:
            for message in messages:
                await runner.send(message)
            while not heard or heard[-1]["type"] == "tool_call":
                heard.append(await runner.receive())
                if heard[-1]["type"] == "tool_call":
                    await runner.send({"type": "tool_result", "id": heard[-1]["id"], "content": "{'count': 0}"})
        finally:
            await runner.close()
        return heard

    return anyio.run(go)


def test_a_graph_is_given_tools_part_way_through(repo):
    said = talk(
        repo,
        "langgraph-tools",
        "graph.py:with_tools",
        [
            {"type": "start", "system": "", "tools": [tool("add")]},
            {"type": "tools", "tools": [tool("add"), tool("reset")]},
            {"type": "user", "text": "Reset the count."},
        ],
    )
    assert [m["type"] for m in said] == ["tool_call", "reply"]
    assert said[0]["name"] == "reset"


def test_a_plain_python_agent_given_tools_part_way_through_fails_in_plain_words(repo):
    said = talk(
        repo,
        "python-tools",
        "plain:make_chat",
        [
            {"type": "start", "system": "", "tools": [tool("add")]},
            {"type": "tools", "tools": [tool("add"), tool("reset")]},
            {"type": "user", "text": "Reset the count."},
        ],
    )
    assert said[-1]["type"] == "error"
    assert "can't be given other tools part-way through a conversation" in said[-1]["message"]


def test_the_eval_is_the_leaderboards_four_multi_turn_categories(monkeypatch):
    import importlib

    asked = []
    monkeypatch.setattr(importlib.import_module("inspect_evals.bfcl.bfcl"), "bfcl", lambda **kw: asked.append(kw))
    run_module._bfcl_multi_turn(None)
    runner = run_module.TASKS["bfcl_multi_turn"]
    assert asked == [
        {"categories": ["multi_turn_base", "multi_turn_miss_func", "multi_turn_miss_param", "multi_turn_long_context"]}
    ]
    assert runner.tools and runner.adds_tools and not runner.customer


COUNT = """
import json
from collections import Counter
from inspect_evals.bfcl.bfcl import DATASET_LOCATION, FUNC_SOURCE_LOCATION

if not (DATASET_LOCATION / "BFCL_v4_multi_turn_base.json").exists() or not FUNC_SOURCE_LOCATION.exists():
    print("null")
else:
    from gg_eval.run import _bfcl_multi_turn

    print(json.dumps(Counter(sample.metadata["category_name"] for sample in _bfcl_multi_turn(None).dataset)))
"""


def test_the_eval_has_200_tasks_in_each_category():
    """With the eval's own tasks, where they have been downloaded already, as the eval does on its first run.

    In a Python of its own: Inspect Evals finds its cache when it is first imported, which in these tests is in a
    folder made for them.
    """
    import os
    import subprocess

    from gg_eval.catalog import load_catalog

    env = {k: v for k, v in os.environ.items() if k not in ("XDG_CACHE_HOME", "INSPECT_EVALS_CACHE_DIR")}
    done = subprocess.run([sys.executable, "-c", COUNT], env=env, capture_output=True, text=True, check=True)
    counts = json.loads(done.stdout.splitlines()[-1])
    if counts is None:
        pytest.skip("The eval's tasks haven't been downloaded.")
    [e] = [e for e in load_catalog() if e.id == "bfcl_multi_turn"]
    assert counts == {category: 200 for category in run_module.BFCL_MULTI_TURN}
    assert sum(counts.values()) == e.tasks == 800
