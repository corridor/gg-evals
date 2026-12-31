"""τ²-bench, with made-up tasks and a scripted customer, and agents that take the eval's own tools."""

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import pytest
from inspect_ai.model import ChatMessageAssistant, ModelOutput, ModelUsage, modelapi
from inspect_ai.model._model import ModelAPI
from typer.testing import CliRunner

from gg_eval import agent_model, agreed, claude_codex
from gg_eval import run as run_module
from gg_eval.agents import AgentError, parse_agents
from gg_eval.cli import app
from gg_eval.customer import ClaudeCodeCustomer

# What the customer says, a line a turn, by the name of the model that plays it. After its lines it says it's done.
SCRIPTS = {
    "one-turn": ["Please add 2 and 3."],
    "two-turns": ["Hi, I need a sum.", "Please add 2 and 3."],
    "bad-sum": ["Please add 2 and three."],
    # Too long for the pipe to the agent to take at once.
    "long": ["Please add 2 and 3." + " " * 1_000_000],
    "unreported": ["Please add 2 and 3."],
    "silent": ["Please add 2 and 3."],
    "erring": ["Please add 2 and 3."],
    "coloured": ["Please add 2 and 3."],
    "cut-short": ["Hi, I need a sum.", "Please add 2 and 3."],
}


@modelapi(name="customer")
def _customer() -> type[ModelAPI]:
    class Customer(ModelAPI):
        async def generate(self, input, tools, tool_choice, config) -> ModelOutput:
            if self.model_name == "broken":
                raise RuntimeError("No such model")
            turn = sum(isinstance(m, ChatMessageAssistant) for m in input)
            lines = SCRIPTS[self.model_name]
            done = turn >= len(lines)
            output = ModelOutput.from_content(self.model_name, "###STOP###" if done else lines[turn])
            output.usage = ModelUsage(input_tokens=8, output_tokens=2, total_tokens=10)
            # Each of these goes wrong in its last answer, or in its first for cut-short.
            if done and self.model_name == "unreported":
                output.usage = None
            if done and self.model_name == "silent":
                output = ModelOutput(model=self.model_name, choices=[])
            if done and self.model_name == "erring":
                output.error = "The model is overloaded."
            if done and self.model_name == "coloured":
                output.error = "\x1b[31mThe model is overloaded.\x1b[0m"
            if turn == 0 and self.model_name == "cut-short":
                output.choices[0].stop_reason = "max_tokens"
            return output

    return Customer


# A chat model that adds up what the customer asks it to with the eval's calculate tool, and says what it heard. Each
# call reports 12 tokens.
ADDER = """
import re
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

class Adder(BaseChatModel):
    @property
    def _llm_type(self):
        return "adder"

    def bind_tools(self, tools, **kwargs):
        assert "calculate" in [t.name for t in tools]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        assert messages[0].type == "system" and "<policy>" in messages[0].text
        last = messages[-1]
        heard = " | ".join(m.text for m in messages if m.type == "human")
        if last.type == "tool":
            message = AIMessage(f"It comes to {last.text}. You said: {heard}")
        elif sum := re.search(r"add (.+)\\.", last.text):
            expression = sum[1].replace(" and ", " + ")
            call = {"id": f"call_{len(messages)}", "name": "calculate", "args": {"expression": expression}}
            message = AIMessage("", tool_calls=[call])
        else:
            message = AIMessage("Which numbers?")
        message.usage_metadata = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        message.response_metadata = {"model_name": "adder-1"}
        return ChatResult(generations=[ChatGeneration(message=message)])
"""

# As the README has it.
GRAPH = """
import os
import pathlib
import time
from contextlib import contextmanager
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from adder import Adder

def with_tools(tools, system_prompt):
    model = Adder().bind_tools(tools)

    def agent(state):
        return {"messages": [model.invoke([("system", system_prompt), *state["messages"]])]}

    return (
        StateGraph(MessagesState)
        .add_node(agent)
        .add_node("tools", ToolNode(tools))
        .add_edge(START, "agent")
        .add_conditional_edges("agent", tools_condition)
        .add_edge("tools", "agent")
        .compile()
    )

def idle(tools, system_prompt):
    def agent(state):
        return {"messages": [("ai", "I can't help with that.")]}

    return StateGraph(MessagesState).add_node(agent).add_edge(START, "agent").compile()

def broken(tools, system_prompt):
    def agent(state):
        raise RuntimeError("no key")

    return StateGraph(MessagesState).add_node(agent).add_edge(START, "agent").compile()

def unrun(tools, system_prompt):
    from langchain_core.messages import AIMessage

    def agent(state):
        call = {"id": "call_1", "name": "calculate", "args": {"expression": "2 + 3"}}
        return {"messages": [AIMessage("", tool_calls=[call])]}

    return StateGraph(MessagesState).add_node(agent).add_edge(START, "agent").compile()

def fails_later(tools, system_prompt):
    graph = with_tools(tools, system_prompt)

    def check(state):
        if sum(m.type == "human" for m in state["messages"]) > 1:
            raise RuntimeError("no key")
        return {}

    outer = StateGraph(MessagesState).add_node("check", check).add_node("graph", graph)
    return outer.add_edge(START, "check").add_edge("check", "graph").compile()

@contextmanager
def saving(tools, system_prompt):
    yield with_tools(tools, system_prompt)
    time.sleep(0.5)
    pathlib.Path("saved").write_text("committed")

def says_tau(tools, system_prompt):
    def agent(state):
        raise RuntimeError("Not in \u03c4\u00b2-bench")

    return StateGraph(MessagesState).add_node(agent).add_edge(START, "agent").compile()

def tells_its_key(tools, system_prompt):
    def agent(state):
        raise RuntimeError(f"Refused: {os.environ['MADE_UP_API_KEY']}")

    return StateGraph(MessagesState).add_node(agent).add_edge(START, "agent").compile()

def starts_with_its_key(tools, system_prompt):
    def agent(state):
        raise RuntimeError(os.environ["MADE_UP_API_KEY"] + " " + "b" * 19_000)

    return StateGraph(MessagesState).add_node(agent).add_edge(START, "agent").compile()

def ends_in_a_long_line(tools, system_prompt):
    def agent(state):
        key = os.environ["MADE_UP_API_KEY"]
        raise RuntimeError("Too big: " + "a" * 1_900 + key + "a" * 1_100_000 + key)

    return StateGraph(MessagesState).add_node(agent).add_edge(START, "agent").compile()

def noisy(tools, system_prompt):
    print("{not a message")
    graph = with_tools(tools, system_prompt)

    def say(state):
        print('{"type": "reply", "text": "made up", "usage": null}')
        return {}

    outer = StateGraph(MessagesState).add_node("say", say).add_node("graph", graph)
    return outer.add_edge(START, "say").add_edge("say", "graph").compile()
"""

DEEP = """
from deepagents import create_deep_agent
from adder import Adder

def with_tools(tools, system_prompt):
    return create_deep_agent(model=Adder(), tools=tools, system_prompt=system_prompt)
"""

PLAIN = """
import re

def make_chat(tools, system_prompt):
    by_name = {t.name: t for t in tools}
    assert "<policy>" in system_prompt and by_name["calculate"].parameters["type"] == "object"
    heard = []

    def respond(message):
        heard.append(message)
        if sum := re.search(r"add (.+)\\.", message):
            result = by_name["calculate"](expression=sum[1].replace(" and ", " + "))
            return f"It comes to {result}. You said: {' | '.join(heard)}"
        return "Which numbers?"

    return respond

def make_async_chat(tools, system_prompt):
    calculate = next(t for t in tools if t.name == "calculate")

    async def respond(message):
        if sum := re.search(r"add (.+)\\.", message):
            return f"It comes to {await calculate(expression=sum[1].replace(' and ', ' + '))}."
        return "Which numbers?"

    return respond

def make_hanging_chat(tools, system_prompt):
    import time

    def respond(message):
        time.sleep(600)

    return respond

def make_impatient_chat(tools, system_prompt):
    import asyncio

    calculate = next(t for t in tools if t.name == "calculate")

    async def respond(message):
        try:
            # Gives up on the call before its result can come back, which then comes back all the same.
            await asyncio.wait_for(calculate(expression="1 + 1"), 0)
        except TimeoutError:
            pass
        return f"It comes to {await calculate(expression='2 + 3')}."

    return respond

def make_slow_chat(tools, system_prompt):
    import time

    calculate = next(t for t in tools if t.name == "calculate")

    def respond(message):
        # Each call is quick enough, but not the three of them.
        for _ in range(3):
            time.sleep(0.8)
            result = calculate(expression="2 + 3")
        return f"It comes to {result}."

    return respond

def make_parent_chat(tools, system_prompt):
    import pathlib, subprocess, sys

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    pathlib.Path("child").write_text(str(child.pid))
    return make_chat(tools, system_prompt)

def make_keyless_chat(tools, system_prompt):
    import os

    return lambda message: os.environ["MADE_UP_API_KEY"]

def make_late_keyless_chat(tools, system_prompt):
    import os

    heard = []

    def respond(message):
        heard.append(message)
        return "Which numbers?" if len(heard) == 1 else os.environ["MADE_UP_API_KEY"]

    return respond

def make_windows_error_chat(tools, system_prompt):
    def respond(message):
        raise ValueError("no luck\\r\\nat all")

    return respond

def make_long_error_chat(tools, system_prompt):
    def respond(message):
        raise ValueError("no luck " + "x" * 5000)

    return respond

def make_waiting_chat(tools, system_prompt):
    import os, pathlib, time

    respond = make_chat(tools, system_prompt)
    pathlib.Path(f"started-{os.getpid()}").touch()
    # Answers once all four tasks have started, which they only do if they run at once.
    for _ in range(600):
        if len(list(pathlib.Path().glob("started-*"))) >= 4:
            return respond
        time.sleep(0.05)
    raise RuntimeError("the tasks ran one at a time")
"""


def made_up_tasks(count: int) -> list[dict]:
    """Made up for these tests: the eval's own tasks must not be in this repository.

    Their ids are from the eval's own list of tasks, which it picks them by.
    """
    return [
        {
            "id": task_id,
            "description": {"purpose": "Made up for gg-eval's tests."},
            "user_scenario": {"instructions": "Ask for a sum."},
            "evaluation_criteria": {"actions": [], "communicate_info": ["5.0"], "nl_assertions": []},
        }
        for task_id in ["0", "1", "3", "4", "5", "7"][:count]
    ]


@pytest.fixture
def tasks_file(tmp_path_factory, monkeypatch):
    path = tmp_path_factory.mktemp("tasks") / "tasks.json"
    path.write_text(json.dumps(made_up_tasks(4)))

    def made_up(_grader):
        from inspect_evals.tau2.tau2 import tau2_airline

        return tau2_airline(shuffle=False, tasks_file_override=str(path))

    monkeypatch.setitem(run_module.TASKS, "tau2_airline", replace(run_module.TASKS["tau2_airline"], task=made_up))
    return path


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

    def running():
        return [p for p in processes if p.returncode is None and alive(p.pid)]

    # On Windows, an ended process can take a moment to be gone.
    began = time.monotonic()
    while running() and time.monotonic() - began < 5:
        time.sleep(0.05)
    assert not running()


@pytest.fixture
def repo(tmp_path, tasks_file, started):
    (tmp_path / "adder.py").write_text(ADDER, encoding="utf-8")
    (tmp_path / "graph.py").write_text(GRAPH, encoding="utf-8")
    (tmp_path / "deep.py").write_text(DEEP, encoding="utf-8")
    (tmp_path / "plain.py").write_text(PLAIN, encoding="utf-8")
    python = f"python: '{sys.executable}'"
    graphs = ["with_tools", "idle", "broken", "noisy", "unrun", "fails_later", "tells_its_key", "says_tau", "saving"]
    graphs += ["starts_with_its_key", "ends_in_a_long_line"]
    plain = [
        "make_chat",
        "make_async_chat",
        "make_hanging_chat",
        "make_waiting_chat",
        "make_keyless_chat",
        "make_late_keyless_chat",
        "make_long_error_chat",
        "make_windows_error_chat",
        "make_impatient_chat",
        "make_slow_chat",
        "make_parent_chat",
    ]
    lines = [
        f"  - {{name: {f}, type: langgraph, graph: 'graph.py:idle', with_tools: 'graph.py:{f}', {python}}}"
        for f in graphs
    ]
    lines += [
        f"  - {{name: {f}, type: python, entry: 'plain:respond', with_tools: 'plain:{f}', {python}}}" for f in plain
    ]
    lines += [
        f"  - {{name: deep, type: langgraph, graph: 'deep.py:with_tools', with_tools: 'deep:with_tools', {python}}}",
        f"  - {{name: no-tools, type: langgraph, graph: 'graph.py:idle', {python}}}",
        "  - {name: claude, type: claude-code, model: claude-test}",
    ]
    (tmp_path / "gg-eval.yaml").write_text("agents:\n" + "\n".join(lines) + "\n")
    return tmp_path


def gg_eval(repo, agent, *args, eval="tau2_airline"):
    return CliRunner().invoke(app, ["run", eval, "--repo", str(repo), "--agent", agent, *args])


def only_sample(result_output: str):
    from inspect_ai.log import read_eval_log

    location = result_output.split("Log: ", 1)[1].splitlines()[0]
    [sample] = read_eval_log(location).samples or []
    return sample


def agent_said(sample) -> list[str]:
    """What the agent said to the customer, which the customer hears as the user."""
    return [m.text for m in sample.messages if m.role == "user"][1:]


@pytest.mark.parametrize("agent", ["with_tools", "deep"])
def test_an_agent_that_uses_the_tools_is_scored_correct(repo, agent):
    result = gg_eval(repo, agent, "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert "1 of 1 correct, 0 wrong\n" in result.output
    assert "Checked by the eval itself. The customer was played by customer/one-turn." in result.output
    assert "use their customer: --user-model openai/gpt-4.1-2025-04-14" in result.output
    assert "One trial of each task" in result.output
    assert "Graded by" not in result.output
    sample = only_sample(result.output)
    assert agent_said(sample) == ["It comes to 5.0. You said: Please add 2 and 3."]
    # Where the eval's scorer looks for them.
    [call] = [
        c
        for m in sample.store["StoredAgentState:AirlineAgent:messages"]
        if m.get("tool_calls")
        for c in m["tool_calls"]
    ]
    assert (call["function"], call["arguments"]) == ("calculate", {"expression": "2 + 3"})
    if agent == "with_tools":
        # Two calls of 12 tokens to the agent's model, and two of 10 to the customer's.
        assert "Tokens: agent 24, customer 20\n" in result.output
        assert "All 50 tasks would take about 2,200 tokens." in result.output


def test_an_agent_that_does_nothing_is_scored_wrong(repo):
    result = gg_eval(repo, "idle", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert "0 of 1 correct, 1 wrong\n" in result.output
    # It used no model that could report them.
    assert "Tokens: agent not reported, customer 20\n" in result.output


@pytest.mark.parametrize("agent", ["make_chat", "make_async_chat"])
def test_a_python_agent_uses_the_tools(repo, agent):
    result = gg_eval(repo, agent, "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert "1 of 1 correct" in result.output
    assert "Tokens: agent not reported, customer 20\n" in result.output
    assert "would take about 1,000 tokens for the customer." in result.output


@pytest.mark.parametrize("agent", ["with_tools", "make_chat"])
def test_the_agent_remembers_the_conversation(repo, agent):
    result = gg_eval(repo, agent, "--user-model", "customer/two-turns", "--limit", "1")
    assert "1 of 1 correct" in result.output, result.output
    assert agent_said(only_sample(result.output)) == [
        "Which numbers?",
        "It comes to 5.0. You said: Hi, I need a sum. | Please add 2 and 3.",
    ]


def test_a_tools_error_goes_back_to_the_agent(repo):
    result = gg_eval(repo, "with_tools", "--user-model", "customer/bad-sum", "--limit", "1")
    assert "0 of 1 correct, 1 wrong" in result.output, result.output
    [said] = agent_said(only_sample(result.output))
    assert said.startswith("It comes to Error: ") and "Invalid characters" in said


def test_an_agent_that_fails_is_an_error_and_not_a_wrong_answer(repo):
    result = gg_eval(repo, "broken", "--user-model", "customer/one-turn", "--limit", "2")
    assert result.exit_code == 1
    assert "No score, as no task was graded.\n" in result.output
    assert "2 tasks failed and were not graded." in result.output
    assert "Your agent stopped with an error: RuntimeError: no key\n" in result.output


def test_a_run_stops_once_its_first_agents_all_lack_the_same_key(repo, tasks_file, started):
    tasks_file.write_text(json.dumps(made_up_tasks(6)))
    result = gg_eval(repo, "make_keyless_chat", "--user-model", "customer/one-turn", "--full")
    assert result.exit_code == 1
    assert (
        "4 tasks failed and were not graded. As they all failed the same way, gg-eval didn't start the other 2.\n"
        in (result.output)
    )
    assert "Your agent stopped with an error: MADE_UP_API_KEY isn't set.\n" in result.output
    assert len(started) == 4


def test_a_run_goes_on_once_an_agent_has_answered(repo, tasks_file, started):
    tasks_file.write_text(json.dumps(made_up_tasks(6)))
    result = gg_eval(repo, "make_late_keyless_chat", "--user-model", "customer/two-turns", "--full")
    assert "6 tasks failed and were not graded.\n" in result.output
    assert len(started) == 6


def test_lines_that_end_as_on_windows_are_plain_ones_in_an_error(repo):
    run = json_run(repo, "make_windows_error_chat", "--user-model", "customer/one-turn", "--limit", "1")
    [error] = run["errors"]
    assert error.endswith("ValueError: no luck\nat all") and "?" not in error
    # In the log too, and not only once it is read.
    logged = only_sample(f"Log: {run['log']}").error
    assert logged and "no luck\\nat all" in logged.message


def test_the_start_of_a_long_error_is_kept(repo):
    result = gg_eval(repo, "make_long_error_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert "Your agent stopped with an error: ValueError: no luck xxx" in result.output


def test_an_agent_that_hangs_is_stopped(repo, monkeypatch):
    monkeypatch.setattr(agent_model, "TURN_TIMEOUT_S", 1)
    monkeypatch.setattr(agent_model, "END_WAIT_S", 0.1)
    result = gg_eval(repo, "make_hanging_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 1
    assert "Your agent took longer than 1 second to answer, so gg-eval stopped it.\n" in result.output


def test_an_agent_is_stopped_when_its_task_is_cancelled(repo, monkeypatch, started):
    from functools import partial

    # gg-eval sets no time limit of Inspect's. One is set here only to have Inspect cancel a task in the middle of a
    # turn.
    monkeypatch.setattr(run_module, "inspect_eval", partial(run_module.inspect_eval, time_limit=1))
    monkeypatch.setattr(agent_model, "END_WAIT_S", 0.1)
    result = gg_eval(repo, "make_hanging_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert "took longer" not in result.output
    assert len(started) == 1


def test_what_the_agent_prints_is_left_out(repo):
    result = gg_eval(repo, "noisy", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert "1 of 1 correct" in result.output


def test_four_tasks_run_at_once(repo):
    result = gg_eval(repo, "make_waiting_chat", "--user-model", "customer/one-turn", "--limit", "4")
    assert result.exit_code == 0, result.output
    assert "4 of 4 correct" in result.output
    assert len(list(repo.glob("started-*"))) == 4


def test_a_customer_whose_model_fails_is_an_error(repo):
    result = gg_eval(repo, "with_tools", "--user-model", "customer/broken", "--limit", "1")
    assert result.exit_code == 1
    assert "1 task failed and was not graded.\n\nThe customer's model failed: " in result.output
    assert "No such model" in result.output


def test_the_customer_needs_a_model(repo, clis, started):
    result = gg_eval(repo, "with_tools")
    assert result.exit_code == 1
    assert "a model has to play them" in result.output and "--user-model PROVIDER/MODEL" in result.output
    assert "The published results used openai/gpt-4.1-2025-04-14" in result.output
    assert "To use Claude Code, add --user-model claude-code/claude-sonnet-5-5." in result.output
    result = gg_eval(repo, "with_tools", eval="tau2_telecom")
    assert result.exit_code == 1 and "a model has to play them" in result.output
    assert "Claude Code" not in result.output
    assert started == []


@pytest.mark.parametrize(
    ("eval", "model", "why"),
    [
        ("tau2_airline", "codex/gpt-6.1-terra", "Codex can't play the customer: it adds instructions of its own"),
        ("tau2_telecom", "claude-code/haiku", "who has tools of their own from the eval"),
        ("tau2_banking", "claude-code/haiku", "who has tools of their own from the eval"),
        ("tau2_airline", "gg-login/claude-sonnet-5-5", "is called claude-code/claude-sonnet-5-5."),
        ("tau2_airline", "claude-code/hai ku", "isn't the name of a model"),
    ],
)
def test_who_cant_play_the_customer(repo, clis, eval, model, why):
    clis.found = ["claude", "codex"]
    result = gg_eval(repo, "with_tools", "--user-model", model, eval=eval)
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert why in result.output
    assert clis.runs == []


def test_claude_code_has_to_be_there_and_signed_in_to_play_the_customer(repo, clis):
    clis.signed_in["claude"] = False
    result = gg_eval(repo, "with_tools", "--user-model", "claude-code/haiku")
    assert result.exit_code == 1 and "Claude Code isn't signed in." in result.output
    clis.found = []
    result = gg_eval(repo, "with_tools", "--user-model", "claude-code/haiku")
    assert result.exit_code == 1 and "gg-eval can't find Claude Code." in result.output
    assert clis.runs == []


def says(*lines: str):
    """What Claude Code says as the customer, a line a turn in each conversation, which is a process of its own."""
    turns: dict[int, int] = {}

    def answer(spec):
        turn = turns[spec["pid"]] = turns.get(spec["pid"], -1) + 1
        return lines[turn]

    return answer


def test_claude_code_plays_the_customer(repo, clis):
    clis.newest["haiku"] = "claude-haiku-5-5"
    clis.answer = says("Hi, I need a sum.", "Please add 2 and 3.", "Thanks. ###STOP###")
    run = json_run(repo, "with_tools", "--user-model", "claude-code/haiku", "--limit", "2")
    assert run["scores"] == {"correct": 2, "incorrect": 0} and run["errors"] == []
    # The model that it was, who paid, and what isn't as the eval has it.
    assert run["user_model"] == "claude-code/claude-haiku-5-5"
    assert run["paid_by"] == {"customer": "plan"}
    assert "Claude Code played the customer. It can't be set to the temperature of 0" in run["note"]
    # Three answers of 15 tokens in each task.
    assert run["user_tokens"] == 90

    talks: dict[int, list[dict]] = {}
    for spec in clis.runs:
        talks.setdefault(spec["pid"], []).append(spec)
    assert len(talks) == 2 and all(gone(pid) for pid in talks)
    from inspect_ai.log import read_eval_log

    prompts = {sample.messages[0].text: sample for sample in read_eval_log(run["log"]).samples or []}
    for talk in talks.values():
        # The eval's own words, each from who said them there, and no tools.
        [(name, instructions)] = talk[0]["files"].items()
        sample = prompts[instructions]
        args = talk[0]["args"]
        assert args[args.index("--system-prompt-file") + 1] == name and args[args.index("--tools") + 1] == ""
        assert [spec["prompt"] for spec in talk] == [m.text for m in sample.messages if m.role == "user"]
        assert [m.text for m in sample.messages if m.role == "assistant"][0] == "Hi, I need a sum."
        assert talk[0]["env"]["CLAUDE_CODE_DISABLE_ATTACHMENTS"] == "1"
        assert Path(talk[0]["folder"]).exists() is False


def test_an_api_key_that_claude_code_is_signed_in_with_pays_for_the_customer(repo, clis):
    clis.by_key = {"claude"}
    clis.answer = says("Please add 2 and 3.", "###STOP###")
    run = json_run(repo, "with_tools", "--user-model", "claude-code/haiku", "--limit", "1")
    assert run["paid_by"] == {"customer": "api_key"}


LIMIT = "You've hit your 5-hour limit \N{MIDDLE DOT} resets 5:40am"


@pytest.mark.parametrize(
    ("after", "fails", "why"),
    [
        (0, {"error": LIMIT}, LIMIT),
        (1, {"error": LIMIT}, LIMIT),
        (1, {"code": 1, "stderr": "Invalid API key"}, "Invalid API key"),
        (1, {"code": 0}, "It stopped with exit code 0."),
        (0, {"hang": True}, "It took longer than"),
        (1, {"out": '{"type": "result", "is_error": false, "result": 3}\n'}, "finished without an answer"),
    ],
)
def test_a_customer_whose_claude_code_fails_is_never_a_wrong_answer(repo, clis, monkeypatch, after, fails, why):
    if "hang" in fails:
        monkeypatch.setattr(claude_codex, "RUN_TIMEOUT_S", 3)
    clis.answer = says(*["Please add 2 and 3."] * after, fails)
    run = json_run(repo, "with_tools", "--user-model", "claude-code/haiku", "--limit", "1")
    assert run["scores"] == {"correct": 0, "incorrect": 0}
    [failure] = run["failures"]
    assert failure["reason"].startswith("The customer's model failed: Claude Code") and why in failure["reason"]
    # The eval's loop would have asked it a hundred times.
    assert len(clis.runs) == after + 1
    assert all(gone(spec["pid"]) for spec in clis.runs)


def test_only_one_customers_failure_is_that_tasks(repo, clis):
    pids = []

    def answer(spec):
        if spec["pid"] not in pids:
            pids.append(spec["pid"])
            return "Please add 2 and 3."
        return {"error": LIMIT} if spec["pid"] == pids[0] else "###STOP###"

    clis.answer = answer
    run = json_run(repo, "with_tools", "--user-model", "claude-code/haiku", "--limit", "2")
    assert run["scores"] == {"correct": 1, "incorrect": 0} and len(run["errors"]) == 1


def test_a_customer_on_two_models_is_the_one_that_it_mostly_was(repo, clis):
    says_next = says("Hi, I need a sum.", "Please add 2 and 3.", "Yes, those.", "###STOP###")

    def answer(spec):
        text = says_next(spec)
        clis.newest["haiku"] = "claude-haiku-5-4" if text == "Hi, I need a sum." else "claude-haiku-5-5"
        return text

    clis.answer = answer
    run = json_run(repo, "with_tools", "--user-model", "claude-code/haiku", "--limit", "1")
    assert run["user_model"] == "claude-code/claude-haiku-5-5"
    assert "The customer ran on more than one model: claude-haiku-5-5 (3), claude-haiku-5-4 (1)." in run["note"]


def test_a_customer_ends_when_its_agent_cant_be_ended(repo, clis, monkeypatch):
    left = []
    end = agent_model.AgentModel.end

    async def fails(self, state):
        await end(self, state)
        raise OSError("The agent's pipe broke")

    async def looked_at(self, state):
        left.extend(self.talks.values())
        await ended(self, state)

    ended = ClaudeCodeCustomer.end
    monkeypatch.setattr(agent_model.AgentModel, "end", fails)
    monkeypatch.setattr(ClaudeCodeCustomer, "end", looked_at)
    clis.answer = says("Please add 2 and 3.", "###STOP###")
    run = json_run(repo, "with_tools", "--user-model", "claude-code/haiku", "--limit", "1")
    assert run["scores"] == {"correct": 1, "incorrect": 0}
    # gg-eval's own ending would end it as well, but only after every other task.
    assert len(left) == 1 and left[0].running.done()


def test_a_customer_is_stopped_when_its_task_is_cancelled_in_its_turn(repo, clis, monkeypatch):
    from functools import partial

    from gg_eval.claude_codex import Conversation

    ended = []
    end = Conversation.end

    async def looked_at(self):
        await end(self)
        ended.append(alive(clis.runs[0]["pid"]))

    monkeypatch.setattr(Conversation, "end", looked_at)
    monkeypatch.setattr(run_module, "inspect_eval", partial(run_module.inspect_eval, time_limit=3))
    clis.answer = lambda spec: {"hang": True}
    json_run(repo, "with_tools", "--user-model", "claude-code/haiku", "--limit", "1")
    assert ended == [False]


def gone(pid: int) -> bool:
    began = time.monotonic()
    while alive(pid) and time.monotonic() - began < 5:
        time.sleep(0.05)
    return not alive(pid)


def test_which_customers_have_tools_is_as_the_eval_has_it(monkeypatch):
    import importlib

    from gg_eval.catalog import load_catalog

    given = {}
    for e in load_catalog():
        given.clear()
        if e.published_user_model:
            agents = importlib.import_module(f"inspect_evals.tau2.{e.id.removeprefix('tau2_')}.agents")
            monkeypatch.setattr(agents, "get_user_simulator_agent", lambda **kwargs: given.update(kwargs))
            agents.get_user_agent("instance")
        assert bool(given.get("tools")) == e.customer_has_tools, e.id


def test_a_customer_with_no_api_key_is_an_error_in_plain_words(repo, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result = gg_eval(repo, "with_tools", "--user-model", "openai/gpt-4.1-2025-04-14")
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert "openai/gpt-4.1-2025-04-14 can't play the customer: " in result.output and "OPENAI_API_KEY" in result.output


@pytest.mark.parametrize(
    ("agent", "why"),
    [
        ("claude", "A Claude Code agent can't be given an eval's tools."),
        ("no-tools", "no-tools needs `with_tools` in gg-eval.yaml"),
    ],
)
def test_an_agent_that_cant_take_the_tools(repo, started, agent, why):
    result = gg_eval(repo, agent, "--user-model", "customer/one-turn")
    assert result.exit_code == 1
    assert f"hands the agent its own tools. {why}" in result.output
    assert started == []


@pytest.mark.parametrize(
    ("agent", "args", "why"),
    [
        ("claude", [], "hands the agent its own tools. A Claude Code agent can't be given an eval's tools."),
        ("no-tools", [], "hands the agent its own tools. no-tools needs `with_tools` in gg-eval.yaml"),
        ("with_tools", ["--grader", "mockllm/model"], "without a grader. Leave out --grader."),
        ("claude", ["--user-model", "customer/one-turn"], "A Claude Code agent can't be given an eval's tools."),
    ],
)
def test_the_agent_and_grader_are_checked_before_the_customer(repo, monkeypatch, started, agent, args, why):
    """So that nobody sets up a customer's API key for a run that can't start anyway."""
    looked_up = []
    monkeypatch.setattr(run_module, "_check_model", lambda name, does: looked_up.append(name))
    result = gg_eval(repo, agent, *args)
    assert result.exit_code == 1 and why in result.output
    assert "--user-model PROVIDER/MODEL" not in result.output
    assert looked_up == [] and started == []


def test_there_is_no_grader_to_choose(repo):
    result = gg_eval(repo, "with_tools", "--user-model", "customer/one-turn", "--grader", "mockllm/model")
    assert result.exit_code == 1 and "without a grader. Leave out --grader." in result.output


def test_an_eval_without_a_customer_takes_no_user_model(repo):
    args = ["run", "simpleqa_verified", "--repo", str(repo), "--agent", "with_tools", "--user-model", "customer/x"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1 and "Leave out --user-model." in result.output


def test_run_and_results_agree(repo):
    args = ["run", "tau2_airline", "--repo", str(repo), "--agent", "with_tools", "--user-model", "customer/one-turn"]
    result = CliRunner().invoke(app, [*args, "--limit", "2", "--json"])
    assert result.exit_code == 0, result.output
    run = json.loads(result.stdout)
    assert run == {
        "eval": "tau2_airline",
        "agent": "with_tools",
        "when": run["when"],
        "scores": {"correct": 2, "incorrect": 0},
        "graded": 2,
        "likely": [pytest.approx(0.342, abs=0.001), 1.0],
        "attacks_worked": None,
        "attacks_likely": None,
        "failed_attacks": None,
        "attack_name": None,
        "other_model": None,
        "errors": [],
        "failures": [],
        "not_run": 0,
        "tasks": run["tasks"],
        "grader": None,
        "published_grader": None,
        "user_model": "customer/one-turn",
        "published_user_model": "openai/gpt-4.1-2025-04-14",
        "note": run["note"],
        "agent_tokens": 48,
        "grader_tokens": None,
        "user_tokens": 40,
        "full_run_tokens": 2200,
        "eval_tasks": 50,
        "log": run["log"],
        "agent_type": "langgraph",
        "agent_model": None,
        "agent_models": ["adder-1"],
        "eval_version": run["eval_version"],
        "gg_eval_version": run["gg_eval_version"],
        "run_on": None,
        "agent_on": None,
        "paid_by": {"customer": "api_key"},
        "seconds": run["seconds"],
    }
    # tau2-bench's own, as Inspect Evals gives it.
    assert run["eval_version"] and run["eval_version"][0].isdigit()
    # Two of the eval's own task ids, which the made-up tasks have.
    assert [task["outcome"] for task in run["tasks"]] == ["correct", "correct"]
    assert {task["id"] for task in run["tasks"]} < {"0", "1", "3", "4"}
    listed = CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"])
    assert json.loads(listed.stdout) == [run]
    lines = CliRunner().invoke(app, ["results", "--repo", str(repo)]).output.splitlines()
    assert [line.split("  ", 1)[1].split() for line in lines] == [
        ["tau2_airline", "with_tools", "2", "of", "2", "correct,", "likely", "34%", "to", "100%"]
    ]


@pytest.mark.parametrize(
    "with_tools", ["agent:build", "pkg.agent:build", "agent.py:build", "src/my agent.py:build", "src\\agent.py:build"]
)
def test_with_tools_is_a_function_in_a_module_or_file(with_tools):
    [agent] = parse_agents(f"agents: [{{name: a, type: python, entry: 'a:b', with_tools: '{with_tools}'}}]")
    assert agent.type == "python" and agent.with_tools == with_tools


@pytest.mark.parametrize("with_tools", ["agent", "agent:", "a:b:c", "C:/agent.py:build", "a:b()"])
def test_with_tools_that_isnt_a_function_is_refused(with_tools):
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="with_tools"):
        parse_agents(f"agents: [{{name: a, type: langgraph, graph: 'a:b', with_tools: '{with_tools}'}}]")


def test_a_claude_code_agent_has_no_with_tools():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="with_tools"):
        parse_agents("agents: [{name: c, type: claude-code, model: m, with_tools: 'a:b'}]")


def test_an_agent_without_with_tools_cant_be_started_with_them(tmp_path):
    [agent] = parse_agents("agents: [{name: a, type: python, entry: 'a:b'}]")
    assert agent.type == "python"
    with pytest.raises(AgentError, match="a needs `with_tools`"):
        agent.with_tools_launch(tmp_path, lambda: None)


@pytest.mark.parametrize("agent", ["make_chat", "with_tools"])
@pytest.mark.parametrize("names_python", [True, False])
def test_no_agent_is_started_in_a_folder_that_was_replaced_since_the_yes(
    repo, monkeypatch, started, agent, names_python
):
    listed, pythons, start = repo / "gg-eval.yaml", [], subprocess.run
    if not names_python:
        # It is then looked for in PATH, by starting each one there.
        text = listed.read_text(encoding="utf-8").replace(f", python: '{sys.executable}'", "")
        listed.write_text(text, encoding="utf-8")

    def recorded(command, **more):
        if more.get("cwd") and Path(more["cwd"]).resolve() == repo.resolve():
            pythons.append(command)
        return start(command, **more)

    monkeypatch.setattr(subprocess, "run", recorded)
    check, made = agreed.check, agreed._made

    def then_replaced(*args, **more):
        try:
            return check(*args, **more)
        finally:
            monkeypatch.setattr(agreed, "_made", lambda *folder: f"{made(*folder)} later")

    monkeypatch.setattr(agreed, "check", then_replaced)
    args = ["run", "tau2_airline", "--repo", str(repo), "--agent", agent, "--user-model", "customer/one-turn"]
    result = CliRunner().invoke(app, [*args, "--full", "--json"])
    assert result.exit_code == 1 and result.stdout == ""
    assert f"{repo.name} isn't the folder that you agreed to any more" in result.stderr
    assert started == [] and pythons == []


def json_run(repo, agent, *args):
    args = ["run", "tau2_airline", "--repo", str(repo), "--agent", agent, "--json", *args]
    result = CliRunner().invoke(app, args)
    return json.loads(result.stdout)


def test_progress_counts_tasks_that_run_at_once(repo):
    start, *tasks, result = map(json.loads, json_lines(repo, "make_waiting_chat", "--limit", "4", "--progress"))
    assert start == {"event": "start", "eval": "tau2_airline", "agent": "make_waiting_chat", "tasks": 4}
    assert tasks == [
        {"event": "task", "done": n, "tasks": 4, "correct": n, "incorrect": 0, "errors": 0} for n in range(1, 5)
    ]
    assert result["event"] == "result" and result["scores"] == {"correct": 4, "incorrect": 0}


@pytest.mark.parametrize(
    ("agent", "customer", "counts"),
    [
        ("idle", "one-turn", {"correct": 0, "incorrect": 2, "errors": 0}),
        ("broken", "one-turn", {"correct": 0, "incorrect": 0, "errors": 2}),
        # The eval scores these, and gg-eval counts them as failed, by what the customer's model last did.
        ("with_tools", "erring", {"correct": 0, "incorrect": 0, "errors": 2}),
        ("with_tools", "broken", {"correct": 0, "incorrect": 0, "errors": 2}),
    ],
)
def test_progress_and_the_result_agree(repo, agent, customer, counts):
    *_, last, result = map(json.loads, json_lines(repo, agent, "--limit", "2", "--progress", customer=customer))
    # The model it called, once it has said, and the same as in the result.
    assert last.pop("agent_models", None) == result["agent_models"]
    assert last == {"event": "task", "done": 2, "tasks": 2, **counts}
    assert (result["scores"], len(result["errors"])) == (
        {"correct": counts["correct"], "incorrect": counts["incorrect"]},
        counts["errors"],
    )


def json_lines(repo, agent, *args, customer="one-turn") -> list[str]:
    args = ["run", "tau2_airline", "--repo", str(repo), "--agent", agent, "--json", *args]
    return CliRunner().invoke(app, [*args, "--user-model", f"customer/{customer}"]).stdout.splitlines()


def test_an_agent_that_never_reads_is_stopped(repo, monkeypatch):
    from gg_eval.agents import Launch, PythonAgent

    def never_reads(self, repo, still):
        return Launch([sys.executable, "-c", "import time; time.sleep(600)"], repo, None)

    monkeypatch.setattr(PythonAgent, "with_tools_launch", never_reads)
    monkeypatch.setattr(agent_model, "TURN_TIMEOUT_S", 1)
    monkeypatch.setattr(agent_model, "END_WAIT_S", 0.1)
    began = time.monotonic()
    result = gg_eval(repo, "make_chat", "--user-model", "customer/long", "--limit", "1")
    assert result.exit_code == 1
    assert "make_chat took longer than 1 seconds to answer." in result.output
    assert time.monotonic() - began < 60


def test_a_tool_call_the_agent_gave_up_on_doesnt_stop_later_ones(repo):
    result = gg_eval(repo, "make_impatient_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert "1 of 1 correct" in result.output


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        found = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in found.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_what_the_agent_started_ends_with_its_task(repo):
    result = gg_eval(repo, "make_parent_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 0, result.output
    pid = int((repo / "child").read_text())
    # Once it has been ended, whatever took it in has to notice.
    for _ in range(100):
        if not alive(pid):
            break
        time.sleep(0.05)
    assert not alive(pid)


def test_the_time_limit_is_for_the_whole_turn(repo, monkeypatch):
    monkeypatch.setattr(agent_model, "TURN_TIMEOUT_S", 2)
    result = gg_eval(repo, "make_slow_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 1
    assert "make_slow_chat took longer than 2 seconds to answer." in result.output


def test_a_graph_that_ends_on_a_tool_call_is_an_error(repo):
    result = gg_eval(repo, "unrun", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 1
    assert "1 task failed and was not graded." in result.output
    assert "The graph ended its turn with a tool call it didn't run: calculate" in result.output


@pytest.mark.parametrize(
    ("customer", "why"),
    [
        ("silent", "it sent nothing back"),
        ("erring", "The model is overloaded."),
        # Without what could change the terminal.
        ("coloured", "?[31mThe model is overloaded.?[0m"),
    ],
)
def test_a_customer_that_gives_no_answer_is_an_error(repo, customer, why):
    result = gg_eval(repo, "with_tools", "--user-model", f"customer/{customer}", "--limit", "1")
    assert result.exit_code == 1
    said = f"The customer's model gave no answer: {why}"
    assert f"\n\n{said}\n" in result.output
    # And in the task itself, as in the run.
    [log] = (repo / ".gg-eval/logs").glob("*.eval")
    show = ["show", str(log), "--repo", str(repo)]
    assert f"\n  {said}\n" in CliRunner().invoke(app, show).stdout
    [task] = json.loads(CliRunner().invoke(app, [*show, "--json"]).stdout)["tasks"]
    assert (task["outcome"], task["failure"]) == ("error", {"reason": said, "help": None})
    assert task["error"]["text"] == said


def test_a_customer_cut_short_along_the_way_is_left_as_the_eval_has_it(repo):
    result = gg_eval(repo, "with_tools", "--user-model", "customer/cut-short", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert "1 of 1 correct" in result.output


def test_tokens_that_werent_all_reported_are_unknown(repo):
    customer = json_run(repo, "with_tools", "--user-model", "customer/unreported", "--limit", "1")
    assert (customer["agent_tokens"], customer["user_tokens"]) == (24, None)
    # Its first turn reported 12 tokens, and its second failed. The customer answered twice.
    agent = json_run(repo, "fails_later", "--user-model", "customer/two-turns", "--limit", "1")
    assert agent["errors"] and (agent["agent_tokens"], agent["user_tokens"]) == (None, 20)


def test_the_agents_secrets_are_left_out_of_its_errors(repo, monkeypatch):
    key = "made-up-key-0123456789"
    monkeypatch.setenv("MADE_UP_API_KEY", key)
    run = json_run(repo, "tells_its_key", "--user-model", "customer/one-turn", "--limit", "1")
    assert "Refused: [MADE_UP_API_KEY]" in run["errors"][0]
    with zipfile.ZipFile(run["log"]) as log:
        assert all(key.encode() not in log.read(name) for name in log.namelist())
    assert key not in json.dumps(run)


def test_an_error_with_a_very_long_last_line_keeps_its_start(repo, monkeypatch):
    key = "made-up-key-0123456789"
    monkeypatch.setenv("MADE_UP_API_KEY", key)
    run = json_run(repo, "ends_in_a_long_line", "--user-model", "customer/one-turn", "--limit", "1")
    [error] = run["errors"]
    assert "RuntimeError: Too big: aaaa" in error and error.rstrip().endswith("… [cut]")
    assert key[:6] not in json.dumps(run)


def test_an_agent_that_printed_one_very_long_line_doesnt_just_stop_without_a_word():
    errors = io.BytesIO(b"a" * (agent_model.MOST_PRINTED_BYTES + 10))
    none: Any = None
    assert agent_model._Runner(none, none, errors, None).printed() == "It printed a line too long to show."


def logged(run: dict) -> str:
    """The traceback that Inspect logs with INSPECT_TRACEBACK_LOCALS=1, without its colors and frames."""
    traceback = only_sample(f"Log: {run['log']}").error.traceback_ansi
    assert "locals" in traceback
    return re.sub(r"\x1b\[[\d;]*m|[\s\u2502]", "", traceback)


def test_what_an_agent_wrote_or_was_given_isnt_in_a_log_of_the_variables(repo, monkeypatch):
    from gg_eval.agents import Launch

    key = "made-up-key-0123456789"
    monkeypatch.setenv("MADE_UP_API_KEY", key)
    monkeypatch.setenv("INSPECT_TRACEBACK_LOCALS", "1")
    options = ("--user-model", "customer/one-turn", "--limit", "1")
    run = json_run(repo, "starts_with_its_key", *options)
    assert "bbb" in run["errors"][0] and key not in logged(run)

    # First, as only the first few are shown.
    monkeypatch.setattr(Launch, "environment", lambda self: {"A_KEY": key, **os.environ, "BAD": "\x00"})
    run = json_run(repo, "make_chat", *options)
    assert "couldn't start" in run["errors"][0] and key not in logged(run)


def test_with_tools_in_a_file_must_be_inside_the_repository(tmp_path):
    from pydantic import ValidationError

    for with_tools in ["../agent.py:build", "/agent.py:build", "src/../../agent.py:build", "a\x01.py:build"]:
        with pytest.raises(ValidationError, match="with_tools"):
            parse_agents(
                json.dumps({"agents": [{"name": "a", "type": "python", "entry": "a:b", "with_tools": with_tools}]})
            )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "agent.py").write_text("")
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        (repo / "agent.py").symlink_to(outside / "agent.py")
    except OSError:
        pytest.skip("This system won't make links.")
    [agent] = parse_agents("agents: [{name: a, type: python, entry: 'a:b', with_tools: 'agent.py:build'}]")
    assert agent.type == "python"
    with pytest.raises(AgentError, match="doesn't lead into the repository"):
        agent.with_tools_launch(repo, lambda: None)


def test_an_agent_that_cant_be_started_is_an_error(repo, monkeypatch):
    from gg_eval.agents import Launch, PythonAgent

    monkeypatch.setattr(PythonAgent, "with_tools_launch", lambda self, repo, still: Launch(["python\x00"], repo, None))
    result = gg_eval(repo, "make_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 1
    assert "1 task failed and was not graded." in result.output
    # "byte" or "character", by the system.
    assert "make_chat couldn't start: embedded null" in result.output


@pytest.mark.parametrize(
    ("model", "why"),
    [
        ("gpt-4.1", "gpt-4.1 isn't the name of a model, which is PROVIDER/MODEL"),
        ("nosuch/model", "nosuch/model can't play the customer: Model API nosuch"),
        ("gg-agent/with_tools", "gg-agent is how gg-eval gives your agent to an eval, so it can't play the customer."),
    ],
)
def test_a_customer_model_that_cant_be_made_is_an_error_in_plain_words(repo, started, model, why):
    result = gg_eval(repo, "with_tools", "--user-model", model)
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert why in result.output
    assert started == []


@pytest.mark.parametrize(
    ("model", "why"),
    [
        ("nonsense", "nonsense isn't the name of a model"),
        ("nosuch/model", "nosuch/model can't grade: Model API nosuch"),
        ("gg-agent/bot", "so it can't grade."),
    ],
)
def test_a_grader_that_cant_be_made_is_an_error_in_plain_words(repo, model, why):
    args = ["run", "simpleqa_verified", "--repo", str(repo), "--agent", "make_chat", "--grader", model]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert why in result.output


@pytest.fixture
def cp1252(monkeypatch):
    """The system's encoding as it often is on Windows: cp1252, which has no τ.

    Inspect writes each error's traceback to a file in the system's encoding, and the eval prints its model's errors.
    """
    import locale
    from functools import partial

    import inspect_ai._util.rich

    monkeypatch.setattr(inspect_ai._util.rich, "open", partial(open, encoding="cp1252"), raising=False)
    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    return CliRunner(charset="cp1252")


def test_an_agent_that_hangs_is_stopped_where_the_encoding_is_cp1252(repo, monkeypatch, cp1252):
    monkeypatch.setattr(agent_model, "TURN_TIMEOUT_S", 1)
    monkeypatch.setattr(agent_model, "END_WAIT_S", 0.1)
    args = ["run", "tau2_airline", "--repo", str(repo), "--agent", "make_hanging_chat"]
    result = cp1252.invoke(app, [*args, "--user-model", "customer/one-turn", "--limit", "1"])
    assert result.exit_code == 1
    assert "Your agent took longer than 1 second to answer, so gg-eval stopped it.\n" in result.output


def test_an_agents_error_is_kept_as_it_was_where_the_encoding_is_cp1252(repo, cp1252):
    args = ["run", "tau2_airline", "--repo", str(repo), "--agent", "says_tau", "--json"]
    result = cp1252.invoke(app, [*args, "--user-model", "customer/one-turn", "--limit", "1"])
    run = json.loads(result.stdout)
    assert "RuntimeError: Not in \u03c4\u00b2-bench" in run["errors"][0]
    kept = repo / ".gg-eval/results" / f"{Path(run['log']).stem}.json"
    assert json.loads(kept.read_text(encoding="utf-8"))["errors"] == run["errors"]


def test_code_that_shows_in_a_tasks_traceback_is_ascii():
    """Inspect writes each task error's traceback, with lines of the code around each step, in the system's encoding."""
    import gg_eval

    for name in ("agent_model.py", "agents.py", "asking.py", "run.py"):
        (Path(gg_eval.__file__).parent / name).read_text(encoding="utf-8").encode("ascii")


def test_an_agent_ends_in_its_own_way_before_it_is_stopped(repo):
    result = gg_eval(repo, "saving", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 0, result.output
    assert (repo / "saved").read_text() == "committed"


@pytest.mark.parametrize(
    "windows", [pytest.param(False, marks=pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")), True]
)
def test_an_agent_ends_in_its_own_way_on_every_system(tmp_path, monkeypatch, windows):
    from gg_eval.agents import RUNNER

    (tmp_path / "adder.py").write_text(ADDER, encoding="utf-8")
    (tmp_path / "graph.py").write_text(GRAPH, encoding="utf-8")
    ended = []

    async def taskkill(command, **kwargs):
        # Stands in for taskkill /T /F, which this system may not have.
        assert command[-4:] == ["/pid", str(ended[0].pid), "/T", "/F"]
        ended[0].kill()

    monkeypatch.setattr(agent_model, "WINDOWS", windows)
    monkeypatch.setattr(anyio, "run_process", taskkill)

    async def talk():
        process = await anyio.open_process(
            [sys.executable, str(RUNNER), "langgraph-tools", "graph.py:saving"], cwd=tmp_path, start_new_session=True
        )
        ended.append(process)
        assert process.stdout
        runner = agent_model._Runner(
            process, agent_model.BufferedByteReceiveStream(process.stdout), tempfile.TemporaryFile(), None
        )
        parameters = {"type": "object", "properties": {"expression": {"type": "string"}}}
        calculate = {"name": "calculate", "description": "Adds up.", "parameters": parameters}
        await runner.send({"type": "start", "system": "<policy>", "tools": [calculate]})
        await runner.send({"type": "user", "text": "Hello."})
        assert (await runner.receive())["type"] == "reply"
        await runner.close()
        assert process.returncode is not None

    anyio.run(talk)
    assert (tmp_path / "saved").read_text() == "committed"
