"""BFCL multi-turn, with made-up tasks and a made-up backend, and agents that take the eval's own tools."""

import asyncio
import collections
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


class Notes:
    """Made up for these tests, as BFCL's TwitterAPI is: it keeps the tags it is given, and adds to them in place."""

    def __init__(self):
        self.notes = {}

    def _load_scenario(self, config, long_context=False):
        self.notes = {}

    def write(self, title: str, tags: list[str] = []) -> dict:  # noqa: B006, as TwitterAPI's post_tweet has it.
        self.notes[title] = tags
        return {"title": title}

    def tag(self, title: str, tag: str) -> dict:
        self.notes[title].append(tag)
        return {"status": "Tagged"}


def doc(name: str, description: str, properties: dict | None = None) -> dict:
    """A function's doc, as BFCL gives it."""
    return {
        "name": name,
        "description": description,
        "parameters": {"type": "dict", "properties": properties or {}, "required": list(properties or {})},
    }


ADD = doc("add", "Adds to the count.", {"amount": {"type": "integer", "description": "How much to add."}})
RESET = doc("reset", "Sets the count to zero.")
WRITE = doc(
    "write",
    "Writes a note.",
    {"title": {"type": "string", "description": "Its title."}, "tags": {"type": "array", "description": "Its tags."}},
)
TAG = doc(
    "tag",
    "Tags a note.",
    {
        "title": {"type": "string", "description": "The note's title."},
        "tag": {"type": "string", "description": "A tag."},
    },
)


def made_up_task(task_id: str, category: str, turns: list[list[str]], truth: list[list[str]], **more) -> Sample:
    """Made up for these tests: the eval's own tasks must not be in this repository. As the eval makes its tasks."""
    return Sample(
        id=task_id,
        input=[],
        target=str(truth),
        metadata={
            # The docs of the tools it has from the start. Those it holds back come with the turn that adds them.
            "tools": more.get("tools") or ([ADD] if more.get("missed") else [ADD, RESET]),
            "missed_function": more.get("missed", {}),
            "missed_function_docs": more.get("missed_docs", {}),
            "excluded_function": [],
            "initial_config": {more.get("backend", "Tally"): {"count": 0}},
            "involved_classes": [more.get("backend", "Tally")],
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

# Tasks that Inspect Evals' own scorer, which checks the state once at the end, would grade right, and BFCL's checker,
# which checks after each turn, grades wrong.
WRONG_ALONG_THE_WAY = [
    # The count is 5 after the first turn, where it should be 2, though it ends at 0 as it should.
    made_up_task(
        "multi_turn_base_1",
        "multi_turn_base",
        [["Add 2 and 3."], ["Reset the count."]],
        [["add(amount=2)"], ["reset()"]],
    ),
    # No call in the second turn, which expects one, though the state and the results it expects are there.
    made_up_task(
        "multi_turn_base_2",
        "multi_turn_base",
        [["Add 2."], ["Add nothing more."]],
        [["add(amount=2)"], ["add(amount=0)"]],
    ),
]


def made_up_eval(_grader) -> Task:
    from inspect_evals.bfcl.bfcl import bfcl_solver

    # The eval's own solver, and gg-eval's scorer, which is BFCL's checker, with tasks in the order the eval sorts them.
    tasks = sorted(TASKS, key=lambda s: str(s.id))
    return Task(dataset=MemoryDataset(tasks), solver=bfcl_solver(), scorer=run_module.bfcl_checked())


@pytest.fixture(autouse=True)
def eval_and_backend(monkeypatch):
    from inspect_evals.bfcl.backends import loader

    runner = replace(run_module.TASKS["bfcl_multi_turn"], task=made_up_eval)
    monkeypatch.setitem(run_module.TASKS, "bfcl_multi_turn", runner)
    monkeypatch.setitem(loader._state, "loaded_classes", {"Tally": Tally, "Notes": Notes})


# A chat model that adds and resets as it's asked to, with the tools it has, and says what it saw. Each call reports
# 12 tokens.
COUNTER = """
import re
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

class Counter(BaseChatModel):
    names: list = []
    reports: bool = True

    @property
    def _llm_type(self):
        return "counter"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"names": [getattr(t, "name", None) for t in tools]})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        last = messages[-1]
        said = [m.text for m in messages if m.type == "human"]
        asked = max(n for n, m in enumerate(messages) if m.type == "human")
        text = messages[asked].text
        done = sum(m.type == "tool" for m in messages[asked:])
        # One call at a time, so that their results come in a known order.
        todo = [("add", {"amount": int(n)}) for n in re.findall(r"\\d+", text)] if text.startswith("Add") else []
        if ("reset" in text.lower() or "updated" in text) and "reset" in self.names:
            todo.append(("reset", {}))
        if text == "Add.":
            # Without the amount, which the tool needs.
            todo = [("add", {})]
        if written := re.fullmatch(r"Write (\w+)(?: tagged (\w+))?\.", text):
            todo = [("write", {"title": written[1], **({"tags": [written[2]]} if written[2] else {})})]
        if tagged := re.fullmatch(r"Tag (\w+) with (\w+)\.", text):
            todo = [("tag", {"title": tagged[1], "tag": tagged[2]})]
        if done < len(todo):
            name, args = todo[done]
            message = AIMessage("", tool_calls=[{"id": f"call_{len(messages)}", "name": name, "args": args}])
        elif done:
            message = AIMessage(f"Done: {last.text}. You have said {len(said)} things.")
        elif "reset" in text.lower():
            message = AIMessage("I have no tool to reset with.")
        else:
            message = AIMessage("Nothing to do.")
        if self.reports:
            message.usage_metadata = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        return ChatResult(generations=[ChatGeneration(message=message)])
"""

GRAPH = """
import json
import pathlib
import uuid
from contextlib import contextmanager
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from counter import Counter

def note(tools, system_prompt):
    # A file of its own for each build. The tasks' agents build at once, and on Windows, two processes appending to one
    # file can write at the same place, so that one line is lost.
    folder = pathlib.Path("built")
    folder.mkdir(exist_ok=True)
    built = {"tools": [t.name for t in tools], "system": system_prompt}
    (folder / f"{uuid.uuid4().hex}.json").write_text(json.dumps(built), encoding="utf-8")

def with_tools(tools, system_prompt, reports=True):
    note(tools, system_prompt)
    model = Counter(reports=reports).bind_tools(tools)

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

def unreported(tools, system_prompt):
    return with_tools(tools, system_prompt, reports=False)

@contextmanager
def locking(tools, system_prompt):
    # Holds a lock for as long as the graph is open, which another graph can't take until then.
    import fcntl, os

    with open(f"lock-{os.getpid()}", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield with_tools(tools, system_prompt)

@contextmanager
def keeping(tools, system_prompt):
    # Keeps what the agent did if its conversation went well, and drops it if it failed.
    try:
        yield fails_once(tools, system_prompt)
    except BaseException:
        pathlib.Path("decision").write_text("drop", encoding="utf-8")
        raise
    else:
        pathlib.Path("decision").write_text("keep", encoding="utf-8")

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
  - {{name: unreported, type: langgraph, graph: 'graph.py:with_tools', with_tools: 'graph.py:unreported', {python}}}
  - {{name: keeping, type: langgraph, graph: 'graph.py:with_tools', with_tools: 'graph.py:keeping', {python}}}
  - {{name: locking, type: langgraph, graph: 'graph.py:with_tools', with_tools: 'graph.py:locking', {python}}}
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
    built = [file.read_text(encoding="utf-8") for file in (repo / "built").iterdir()]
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
    assert "This is only the multi-turn part of BFCL." in result.output
    # What differs from the leaderboard's runs, next to the score.
    assert "BFCL's own checker grades them after each turn" in result.output
    assert "The leaderboard stops a model after 20 steps in a turn" in result.output
    assert "a dict in Python's form. BFCL writes JSON." in result.output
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
    monkeypatch.setattr(
        importlib.import_module("inspect_evals.bfcl.bfcl"), "bfcl", lambda **kw: asked.append(kw) or Task()
    )
    run_module._bfcl_multi_turn(None)
    runner = run_module.TASKS["bfcl_multi_turn"]
    assert asked == [
        {"categories": ["multi_turn_base", "multi_turn_miss_func", "multi_turn_miss_param", "multi_turn_long_context"]}
    ]
    assert runner.tools and runner.adds_tools and not runner.customer


COUNT = """
import importlib
import json
import types
from collections import Counter

bfcl = importlib.import_module("inspect_evals.bfcl.bfcl")

def refuse(*args, **kwargs):
    # Not an Exception, which the eval would catch, and then delete its cache.
    raise SystemExit("It would have downloaded the eval's tasks or deleted them.")

bfcl.download_github_directory = bfcl.download_func_source = refuse
bfcl.shutil = types.SimpleNamespace(rmtree=refuse)
# The files whose absence makes the eval download its tasks, and those of these categories.
needed = [bfcl.DATASET_LOCATION / "BFCL_v4_simple_python.json", bfcl.FUNC_SOURCE_LOCATION]
needed += [bfcl.DATASET_LOCATION / f"BFCL_v4_{c}.json" for c in ("multi_turn_base", "multi_turn_miss_func")]
needed += [bfcl.DATASET_LOCATION / f"BFCL_v4_{c}.json" for c in ("multi_turn_miss_param", "multi_turn_long_context")]
if not all(path.exists() for path in needed):
    print("null")
else:
    from gg_eval.run import _bfcl_multi_turn

    print(json.dumps(Counter(sample.metadata["category_name"] for sample in _bfcl_multi_turn(None).dataset)))
"""


def counted(cache: str | None = None) -> dict | None:
    """The eval's tasks by category, in a Python of its own, or None where they haven't all been downloaded.

    Inspect Evals finds its cache when it is first imported, which in these tests is in a folder made for them. This
    never downloads the tasks, or deletes them.
    """
    import os
    import subprocess

    env = {k: v for k, v in os.environ.items() if k not in ("XDG_CACHE_HOME", "INSPECT_EVALS_CACHE_DIR")}
    if cache is not None:
        env["INSPECT_EVALS_CACHE_DIR"] = cache
    done = subprocess.run([sys.executable, "-c", COUNT], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_the_eval_has_200_tasks_in_each_category():
    """With the eval's own tasks, where they have been downloaded already, as the eval does on its first run."""
    from gg_eval.catalog import load_catalog

    counts = counted()
    if counts is None:
        pytest.skip("The eval's tasks haven't been downloaded.")
    [e] = [e for e in load_catalog() if e.id == "bfcl_multi_turn"]
    assert counts == {category: 200 for category in run_module.BFCL_MULTI_TURN}
    assert sum(counts.values()) == e.tasks == 800


def test_counting_the_tasks_leaves_a_partial_download_alone(tmp_path):
    """The eval downloads its tasks again when one file is missing, and deletes them all if that fails."""
    folder = tmp_path / "BFCL"
    (folder / "func_source_code").mkdir(parents=True)
    for category in run_module.BFCL_MULTI_TURN:
        (folder / f"BFCL_v4_{category}.json").write_text("", encoding="utf-8")
    assert counted(str(tmp_path)) is None
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        ["func_source_code", *(f"BFCL_v4_{c}.json" for c in run_module.BFCL_MULTI_TURN)]
    )


def test_bfcls_checker_grades_each_turn(repo, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "TASKS", WRONG_ALONG_THE_WAY)
    run = json_run(repo, "graph", "--limit", "2")
    assert (run["scores"], run["errors"]) == ({"correct": 0, "incorrect": 2}, [])
    by_id = samples(run["log"])
    assert by_id["multi_turn_base_1"].scores["bfcl_checked"].explanation == (
        "Model instance for Tally does not match the state with ground truth instance."
    )
    assert by_id["multi_turn_base_2"].scores["bfcl_checked"].explanation == "Model response list is empty for turn 1"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file locks")
def test_a_graph_is_closed_before_it_is_built_again(repo, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "TASKS", TASKS[:1])
    run = json_run(repo, "locking", "--limit", "1")
    assert (run["scores"], run["errors"]) == ({"correct": 1, "incorrect": 0}, [])


def test_tokens_that_the_agent_doesnt_report_are_unknown(repo):
    run = json_run(repo, "unreported", "--limit", "2")
    assert (run["agent_tokens"], run["full_run_tokens"]) == (None, None)
    listed = CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"])
    assert [(r["agent_tokens"], r["full_run_tokens"]) for r in json.loads(listed.stdout)] == [(None, None)]


def call(name: str, **arguments) -> dict:
    return {"function": name, "arguments": arguments}


def checked(agent_turns: list[list[dict]], expected_turns: list[list[str]]) -> dict:
    from gg_eval.bfcl_checker import check

    return check(agent_turns, expected_turns, {"Tally": Tally()}, {"Tally": Tally()})


def test_the_checker_passes_calls_made_a_turn_early():
    # The second turn's call, made in the first, gave the result that the second turn expects, as BFCL allows.
    assert checked([[call("add", amount=2)], [call("add", amount=0)]], [["add(amount=2)"], ["add(amount=0)"]]) == {
        "valid": True
    }


def test_the_checker_runs_the_calls_of_a_turn_that_expects_none():
    # The agent should have found it couldn't do what was asked, and its call is still run, so the next turn's state
    # is off by it.
    result = checked([[call("add", amount=1)], [call("add", amount=2)]], [[], ["add(amount=2)"]])
    assert result["error_type"] == "multi_turn:instance_state_mismatch"
    assert result["details"]["differences"] == {"count": {"model": "3", "ground_truth": "2"}}


def test_the_checker_compares_results_as_bfcl_writes_them():
    from gg_eval.bfcl_checker import _execute

    assert _execute(["add(amount=2)", "nothing()", "reset(x=1)"], {"Tally": Tally()}) == [
        '{"count": 2}',
        "Error during execution: name 'nothing' is not defined",
        "Error during execution: Tally.reset() got an unexpected keyword argument 'x'",
    ]


def test_the_checker_fails_an_agent_that_stopped_early():
    result = checked([[call("add", amount=2)]], [["add(amount=2)"], ["reset()"]])
    assert result["error_type"] == "multi_turn:force_terminated"


def test_the_checker_runs_no_more_than_a_call():
    from gg_eval.bfcl_checker import _execute

    tally = Tally()
    named, written = _execute(
        [("add", [], {"amount=0)or(1": 2}), "add(amount=__import__('os').getpid())"], {"T": tally}
    )
    assert named == "Error during execution: Tally.add() got an unexpected keyword argument 'amount=0)or(1'"
    assert written.startswith("Error during execution: malformed node or string")
    assert tally.count == 0
    assert checked([[{"function": "add", "arguments": {"amount=0)or(1": 2}}]], [["add(amount=2)"]])["valid"] is False


class Kept(collections.UserList):
    """A backend whose base isn't one of the backends, and has methods of its own."""

    def keep(self, item: str) -> dict:
        self.append(item)
        return {"kept": len(self)}


class Counted(Tally):
    """A backend whose base is another backend's class, from the same folder."""


def test_the_checker_runs_the_methods_of_a_backend_and_of_its_bases_among_the_backends():
    from gg_eval.bfcl_checker import _execute

    assert _execute(["keep(item='a')", "clear()", "copy()", "keep(item='b')"], {"Kept": Kept()}) == [
        '{"kept": 1}',
        "Error during execution: name 'clear' is not defined",
        "Error during execution: name 'copy' is not defined",
        '{"kept": 2}',
    ]
    assert _execute(["add(amount=2)", "__init__()"], {"Counted": Counted()}) == [
        '{"count": 2}',
        "Error during execution: name '__init__' is not defined",
    ]


class Defaults:
    """With list and dict defaults taken by position only, and by name only."""

    def both(self, tags=[], /, *, memo={}):  # noqa: B006
        tags.append("t")
        return {"tags": tags, "memo": memo}


def test_each_instance_has_its_own_defaults_however_they_are_taken():
    from gg_eval.bfcl_checker import with_own_defaults

    first, second = (with_own_defaults({"Defaults": Defaults()})["Defaults"] for _ in range(2))
    assert first.both() == {"tags": ["t"], "memo": {}}
    assert first.both() == {"tags": ["t", "t"], "memo": {}}
    assert second.both(["given"]) == {"tags": ["given", "t"], "memo": {}}
    assert second.both() == {"tags": ["t"], "memo": {}}
    assert Defaults.both.__defaults__ == ([],)


def test_the_checker_runs_only_the_instances_methods(tmp_path, monkeypatch):
    from gg_eval.bfcl_checker import _execute

    monkeypatch.chdir(tmp_path)
    tally = Tally()
    assert _execute(["open(file='made', mode='w')", "print(sep='')"], {"Tally": tally}) == [
        "Error during execution: name 'open' is not defined",
        "Error during execution: name 'print' is not defined",
    ]
    assert not (tmp_path / "made").exists()
    assert checked([[{"function": "__import__('os').getcwd", "arguments": {}}]], [["add(amount=2)"]])["valid"] is False


NOTES = [WRITE, TAG]


def test_calls_are_checked_as_the_agent_made_them(repo, monkeypatch):
    """Not with what a backend has made of their arguments since, as TwitterAPI adds to a tweet's mentions."""
    task = made_up_task(
        "multi_turn_base_0",
        "multi_turn_base",
        [["Write a tagged x."], ["Tag a with y."]],
        [["write(title='a',tags=['x'])"], ["tag(title='a',tag='y')"]],
        tools=NOTES,
        backend="Notes",
    )
    monkeypatch.setattr(sys.modules[__name__], "TASKS", [task])
    run = json_run(repo, "graph", "--limit", "1")
    assert (run["scores"], run["errors"]) == ({"correct": 1, "incorrect": 0}, [])


def test_a_call_that_the_eval_turned_down_counts(repo, monkeypatch):
    """BFCL counts every call a model makes, and runs it, where Inspect Evals' solver keeps only those it ran."""
    task = made_up_task(
        "multi_turn_base_0", "multi_turn_base", [["Add 2."], ["Add."]], [["add(amount=2)"], ["add(amount=0)"]]
    )
    monkeypatch.setattr(sys.modules[__name__], "TASKS", [task])
    run = json_run(repo, "graph", "--limit", "1")
    # The second turn's call failed, and the result it expects, a count of 2, came from the first.
    assert (run["scores"], run["errors"]) == ({"correct": 1, "incorrect": 0}, [])
    calls = samples(run["log"])["multi_turn_base_0"].store["gg-eval:calls"]
    assert calls == [[{"function": "add", "arguments": {"amount": 2}}], [{"function": "add", "arguments": {}}]]


def scored(turns: list[list[dict]], truth: list[list[str]]):
    """The grade that gg-eval's scorer gives the calls, for a task of Notes."""
    from inspect_ai.model import ModelName
    from inspect_ai.scorer import Target
    from inspect_ai.solver import TaskState

    from gg_eval.agent_model import CALLS

    task = made_up_task("multi_turn_base_0", "multi_turn_base", [[]] * len(truth), truth, tools=NOTES, backend="Notes")
    state = TaskState(ModelName("gg-agent/a"), task.id or 0, 1, "", [], metadata=task.metadata)
    state.store.set(CALLS, turns)
    score = asyncio.run(run_module.bfcl_checked()(state, Target("")))
    assert score is not None
    return score.value


def test_a_task_doesnt_see_what_another_did_to_a_default():
    """Each note written without tags is given its own list, where BFCL's TwitterAPI shares one between all tasks."""
    wrote = [[call("write", title="a")], [call("tag", title="a", tag="y")]]
    assert scored(wrote, [["write(title='a')"], ["tag(title='a',tag='y')"]]) == 1
    # Tags given, as none, where the expected call leaves them out.
    assert scored([[call("write", title="b", tags=[])]], [["write(title='b')"]]) == 1
    assert Notes().write.__defaults__ == ([],)


def test_a_graph_that_failed_is_closed_as_having_failed(repo, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "TASKS", [TASKS[1]])
    run = json_run(repo, "keeping", "--limit", "1")
    assert [task["outcome"] for task in run["tasks"]] == ["error"]
    assert (repo / "decision").read_text(encoding="utf-8") == "drop"


def test_a_run_graded_otherwise_isnt_listed(repo, monkeypatch, tmp_path):
    """Such as one graded with Inspect Evals' own scorer, which checks the state only once, at the end."""
    import shutil

    from inspect_ai.log import read_eval_log
    from inspect_evals.bfcl.bfcl import bfcl_scorer

    monkeypatch.setattr(sys.modules[__name__], "TASKS", WRONG_ALONG_THE_WAY[:1])
    with monkeypatch.context() as patched:
        patched.setattr(run_module, "bfcl_checked", bfcl_scorer)
        before = json_run(repo, "graph", "--limit", "1")
    now = json_run(repo, "graph", "--limit", "1")
    assert (before["scores"]["correct"], now["scores"]["correct"]) == (1, 0)
    for run, listed in ((before, False), (now, True)):
        other = tmp_path / str(listed) / ".gg-eval" / "logs"
        other.mkdir(parents=True)
        shutil.copy(run["log"], other)
        assert len(run_module.results(tmp_path / str(listed))) == listed
    # With the metrics of the eval's own scorer.
    results = read_eval_log(now["log"]).results
    assert results is not None
    metrics = results.scores[0].metrics
    assert {"accuracy", "stderr", "multi_turn_base_acc", "multi_turn_base_sterr"} <= set(metrics)


def test_the_checker_finds_the_methods_of_a_backend_loaded_as_the_eval_loads_them(tmp_path):
    """From a file, by a module that isn't kept in sys.modules, as the eval's loader does."""
    import importlib.util

    from gg_eval.bfcl_checker import _execute, with_own_defaults

    (tmp_path / "board.py").write_text(
        "class Base:\n    def pin(self, note: str) -> dict:\n        return {'pinned': note}\n\n"
        "class Board(Base):\n    def post(self, note: str, tags: list = []) -> dict:\n"
        "        tags.append(note)\n        return {'tags': tags}\n",
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location("board", tmp_path / "board.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert "board" not in sys.modules
    board = with_own_defaults({"Board": module.Board()})
    assert _execute(["pin(note='a')", "post(note='b')", "post(note='c')"], board) == [
        '{"pinned": "a"}',
        '{"tags": ["b"]}',
        '{"tags": ["b", "c"]}',
    ]


def test_show_has_each_turn_with_the_agents_calls_and_their_results(repo):
    log = json_run(repo, "graph", "--limit", "2")["log"]
    result = CliRunner().invoke(app, ["show", log, "--repo", str(repo), "--task", "multi_turn_miss_func_0", "--json"])
    assert result.exit_code == 0, result.output
    [task] = json.loads(result.stdout)["tasks"]
    assert (task["outcome"], task["input"]["text"]) == ("correct", "Add 2.")
    assert task["answer"]["text"] == "Done: {'count': 0}. You have said 3 things."
    steps = [(s["role"], [c["name"] for c in s.get("tool_calls", [])], s.get("tool")) for s in task["steps"]]
    turns = [s["text"]["text"] for s in task["steps"] if s["role"] == "user"]
    # The last is the eval's note on the tool it added.
    assert (len(turns), turns[:2]) == (3, ["Add 2.", "Reset the count."])
    assert steps.count(("assistant", ["add"], None)) == 1
    assert steps.count(("assistant", ["reset"], None)) == 1
    [added] = [s for s in task["steps"] if s.get("tool") == "add"]
    assert added["text"]["text"] == "{'count': 2}"
    assert steps[-1] == ("assistant", [], None)
