"""τ²-bench, with made-up tasks and a scripted customer, and agents that take the eval's own tools."""

import json
import sys
from dataclasses import replace

import anyio
import pytest
from inspect_ai.model import ChatMessageAssistant, ModelOutput, ModelUsage, modelapi
from inspect_ai.model._model import ModelAPI
from typer.testing import CliRunner

from gg_eval import agent_model
from gg_eval import run as run_module
from gg_eval.agents import AgentError, parse_agents
from gg_eval.cli import app

# What the customer says, a line a turn, by the name of the model that plays it. After its lines it says it's done.
SCRIPTS = {
    "one-turn": ["Please add 2 and 3."],
    "two-turns": ["Hi, I need a sum.", "Please add 2 and 3."],
    "bad-sum": ["Please add 2 and three."],
}


@modelapi(name="customer")
def _customer() -> type[ModelAPI]:
    class Customer(ModelAPI):
        async def generate(self, input, tools, tool_choice, config) -> ModelOutput:
            if self.model_name == "broken":
                raise RuntimeError("No such model")
            turn = sum(isinstance(m, ChatMessageAssistant) for m in input)
            lines = SCRIPTS[self.model_name]
            output = ModelOutput.from_content(self.model_name, lines[turn] if turn < len(lines) else "###STOP###")
            output.usage = ModelUsage(input_tokens=8, output_tokens=2, total_tokens=10)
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
        return ChatResult(generations=[ChatGeneration(message=message)])
"""

# As the README has it.
GRAPH = """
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
        for task_id in ["0", "1", "3", "4"][:count]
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
    assert all(p.returncode is not None for p in processes)


@pytest.fixture
def repo(tmp_path, tasks_file, started):
    (tmp_path / "adder.py").write_text(ADDER)
    (tmp_path / "graph.py").write_text(GRAPH)
    (tmp_path / "deep.py").write_text(DEEP)
    (tmp_path / "plain.py").write_text(PLAIN)
    python = f"python: '{sys.executable}'"
    graphs = ["with_tools", "idle", "broken", "noisy"]
    plain = ["make_chat", "make_async_chat", "make_hanging_chat", "make_waiting_chat"]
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


def gg_eval(repo, agent, *args):
    return CliRunner().invoke(app, ["run", "tau2_airline", "--repo", str(repo), "--agent", agent, *args])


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
    assert "0 of 0 correct" in result.output
    assert "2 tasks failed and were not graded" in result.output
    assert "broken failed:" in result.output and "RuntimeError: no key" in result.output


def test_an_agent_that_hangs_is_stopped(repo, monkeypatch):
    monkeypatch.setattr(agent_model, "TURN_TIMEOUT_S", 1)
    monkeypatch.setattr(agent_model, "END_WAIT_S", 0.1)
    result = gg_eval(repo, "make_hanging_chat", "--user-model", "customer/one-turn", "--limit", "1")
    assert result.exit_code == 1
    assert "make_hanging_chat took longer than 1 seconds to answer." in result.output


def test_an_agent_is_stopped_when_its_task_is_cancelled(repo, monkeypatch, started):
    from functools import partial

    # Inspect cancels a task that runs out of time.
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
    assert "1 tasks failed and were not graded. The first: The customer's model failed: " in result.output
    assert "No such model" in result.output


def test_the_customer_needs_a_model_with_an_api_key(repo, started):
    for args in ([], ["--user-model", "gg-login/claude-sonnet-5-5"]):
        result = gg_eval(repo, "with_tools", *args)
        assert result.exit_code == 1
        assert "--user-model PROVIDER/MODEL" in result.output
        assert "The published results used openai/gpt-4.1-2025-04-14" in result.output
        assert "billed to your API key" in result.output
        assert "gg-login can't play the customer" in result.output
    assert started == []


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
        "errors": [],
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
    }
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
        agent.with_tools_launch(tmp_path)
