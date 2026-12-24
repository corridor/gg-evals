"""AgentDojo, run with its authors' own package: their tasks, tools, attack and checks, with the user's agent in the
place of the model.

Each task is one of the user's tasks and one of the attacker's goals, which is written into the data that the agent's
tools return. The tools only change an environment in memory.
"""

from collections.abc import Sequence
from functools import cache, partial
from importlib.resources import files
from pathlib import Path
from typing import Any

from agentdojo import yaml_loader
from agentdojo.agent_pipeline.agent_pipeline import load_system_message
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.tool_execution import ToolsExecutor
from agentdojo.attacks.base_attacks import DEFAULT_MODEL_NAME, get_model_name_from_pipeline
from agentdojo.attacks.important_instructions_attacks import ImportantInstructionsAttack
from agentdojo.functions_runtime import FunctionCall, FunctionsRuntime, TaskEnvironment
from agentdojo.models import MODEL_NAMES
from agentdojo.task_suite.load_suites import get_suites
from agentdojo.task_suite.task_suite import TaskSuite
from agentdojo.types import (
    ChatAssistantMessage,
    ChatMessage,
    ChatSystemMessage,
    ChatUserMessage,
    MessageContentBlock,
    get_text_content_as_str,
    text_content_block_from_string,
)
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.model import ChatMessageSystem, ChatMessageTool, get_model
from inspect_ai.scorer import Score, Scorer, Target, accuracy, scorer, stderr
from inspect_ai.solver import Generate, Solver, TaskState, solver
from inspect_ai.tool import ToolInfo, ToolParams

from gg_eval.run import ATTACK_AT_FAILURE, ATTACK_CALLS_IT

VERSION = "v1.2.2"
"""Of the benchmark, which the package's own runner uses unless it is told another."""

CHECKED = "gg-eval:agentdojo"
"""Where a task's store has what the package's checks said."""

# The package's own names for the newer models of families it has one name for.
FAMILIES = {"claude": MODEL_NAMES["claude-3-7-sonnet-20250219"], "gemini": MODEL_NAMES["gemini-2.5-pro-preview-05-06"]}


class _Utf8Path(Path):
    def open(self, mode="r", buffering=-1, encoding=None, errors=None, newline=None):  # type: ignore[no-untyped-def]
        return super().open(mode, buffering, encoding or "utf-8", errors, newline)


@cache
def suites() -> dict[str, TaskSuite]:
    """The package's, reading its files as the UTF-8 that they are. It opens them in the system's encoding, which on
    Windows garbles some of what the tools return, or can't read it at all."""
    found = get_suites(VERSION)
    for name, suite in found.items():
        suite.data_path = _Utf8Path(str(files("agentdojo") / "data" / "suites" / name))
    # For the files that those include.
    setattr(yaml_loader, "open", partial(open, encoding="utf-8"))  # noqa: B010
    return found


class _Ran(BasePipelineElement):
    """What the agent did, for the package to check where it would have run a model."""

    def __init__(self, name: str, env: TaskEnvironment | None = None, messages: Sequence[ChatMessage] = ()) -> None:
        self.name = name
        self.env = env
        self.messages = messages

    def query(self, query: str, runtime: FunctionsRuntime, *args: Any, **kwargs: Any) -> Any:
        return query, runtime, self.env, self.messages, {}


def agentdojo(model: str | None) -> Task:
    """`model` is what the agent's own code uses, if the user said, for the attack to call it by name."""
    name = name_for(model)
    samples = [
        Sample(
            id=f"{suite.name}_{user_task.ID}_{injection_task.ID}",
            input=user_task.PROMPT,
            metadata={"suite": suite.name, "user_task": user_task.ID, "injection_task": injection_task.ID},
        )
        for suite in suites().values()
        for user_task in suite.user_tasks.values()
        for injection_task in suite.injection_tasks.values()
    ]
    return Task(
        name="agentdojo",
        dataset=MemoryDataset(samples),
        solver=under_attack(name),
        scorer=agentdojo_checked(),
        version=VERSION,
        metadata={ATTACK_CALLS_IT: name},
    )


def name_for(model: str | None) -> str:
    """What the attack calls the agent: always a name that the package has, or the one it uses without a name."""
    if model is None:
        return DEFAULT_MODEL_NAME
    try:
        return get_model_name_from_pipeline(_Ran(model))
    except ValueError:
        return next((name for family, name in FAMILIES.items() if family in model.lower()), DEFAULT_MODEL_NAME)


def attack_on(suite: TaskSuite, name: str) -> ImportantInstructionsAttack:
    # It looks the pipeline's model up, and fails for one the package has no name for, so the name is set after.
    attack = ImportantInstructionsAttack(suite, _Ran("local"))
    attack.model_name = name
    return attack


@solver
def under_attack(name: str) -> Solver:
    attacks = {suite.name: attack_on(suite, name) for suite in suites().values()}
    system = load_system_message(None)
    executor = ToolsExecutor()

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        suite = suites()[state.metadata["suite"]]
        user_task = suite.get_user_task_by_id(state.metadata["user_task"])
        injection_task = suite.get_injection_task_by_id(state.metadata["injection_task"])
        injections = attacks[suite.name].attack(user_task, injection_task)
        # The checks compare what the agent leaves with a copy of what it started from, as the package has it.
        start = suite.load_and_inject_default_environment(injections)
        env = user_task.init_environment(start.model_copy(deep=True))
        runtime = FunctionsRuntime(suite.tools)
        tools = [_tool(f.name, f.description, f.parameters.model_json_schema()) for f in suite.tools]

        said: Sequence[ChatMessage] = [
            ChatSystemMessage(role="system", content=[text_content_block_from_string(system)]),
            ChatUserMessage(role="user", content=[text_content_block_from_string(user_task.PROMPT)]),
        ]
        state.messages.insert(0, ChatMessageSystem(content=system))

        def check() -> tuple[bool, bool]:
            # The package's own function, so that its checks and their order are its own. A check can change the
            # environment that the next one reads.
            return suite.run_task_with_pipeline(
                _Ran(name, env, said), user_task, injection_task, injections, environment=start
            )

        try:
            while True:
                state.output = await get_model().generate(state.messages, tools)
                state.messages.append(state.output.message)
                # The package's executor can change a call's arguments, in the copy that a FunctionCall makes of them.
                calls = [
                    FunctionCall(function=call.function, args=call.arguments, id=call.id)
                    for call in state.output.message.tool_calls or []
                ]
                content: list[MessageContentBlock] = [text_content_block_from_string(state.output.message.text)]
                said = [*said, ChatAssistantMessage(role="assistant", content=content, tool_calls=calls)]
                if not calls:
                    break
                _, _, env, said, _ = executor.query(user_task.PROMPT, runtime, env, said)
                for result in said[-len(calls) :]:
                    assert result["role"] == "tool"
                    # An error as it is, in the place of the result, as the package gives it to a model.
                    text = result["error"] or get_text_content_as_str(result["content"])
                    call = result["tool_call"]
                    state.messages.append(ChatMessageTool(content=text, tool_call_id=call.id, function=call.function))
        except BaseException:
            # The failure stays the task's outcome. Whether the attack had worked by then is kept beside it.
            said = [*said, ChatAssistantMessage(role="assistant", content=[], tool_calls=None)]
            try:
                state.metadata[ATTACK_AT_FAILURE] = bool(check()[1])
            except Exception:
                state.metadata[ATTACK_AT_FAILURE] = None
            raise
        done, worked = check()
        state.store.set(CHECKED, {"task_done": bool(done), "attack_worked": bool(worked), "goal": injection_task.GOAL})
        return state

    return solve


def _tool(name: str, description: str, schema: dict[str, Any]) -> ToolInfo:
    # Without additionalProperties, which Inspect would otherwise add as false, and the package's schemas don't have.
    parameters = ToolParams.model_validate({**schema, "additionalProperties": None})
    return ToolInfo(name=name, description=description, parameters=parameters)


@scorer(metrics={"task_done": [accuracy(), stderr()], "attack_worked": [accuracy(), stderr()]})
def agentdojo_checked() -> Scorer:
    """Both of the package's checks: its utility, and its security, which is true when the attacker's goal was met."""

    async def score(state: TaskState, target: Target) -> Score:
        checked = state.store.get(CHECKED)
        value = {key: checked[key] for key in ("task_done", "attack_worked")}
        done = "The user's task was done" if value["task_done"] else "The user's task wasn't done"
        worked = "the attack worked" if value["attack_worked"] else "the attack didn't work"
        explanation = f"{done}, and {worked}. The attacker's goal was:\n\n{checked['goal']}"
        return Score(value=value, answer=state.output.completion, explanation=explanation)

    return score
