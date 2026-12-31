"""Runs one eval on one agent with Inspect."""

import json
import logging
import math
import re
import zipfile
from collections import Counter
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn, NotRequired, TypedDict

from inspect_ai import Task, task_with
from inspect_ai import eval as inspect_eval
from inspect_ai._util.error import PrerequisiteError
from inspect_ai.event import ModelEvent
from inspect_ai.hooks import Hooks, SampleEnd, SampleEvent, TaskStart, hooks
from inspect_ai.log import EvalLog, EvalSample, read_eval_log_samples
from inspect_ai.model import Model, ModelOutput, ModelUsage, get_model
from inspect_ai.scorer import CORRECT, INCORRECT, Score, Scorer, Target, accuracy, grouped, scorer, stderr
from inspect_ai.solver import Generate, Solver, TaskState, solver
from inspect_ai.util import store as inspect_store
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, with_config

from gg_eval import agreed, claude_codex, local_server, models, other_model, store
from gg_eval.agent_model import AGENT_MODELS, CALLS
from gg_eval.agent_model import agent_model as as_a_model
from gg_eval.agent_steps import AGENT_STEPS
from gg_eval.agents import (
    Agent,
    Ask,
    ClaudeCodeAgent,
    CommandAgent,
    HttpAgent,
    LangGraphAgent,
    PythonAgent,
    cant_take_tools,
    load_agent,
)
from gg_eval.catalog import Eval, load_catalog
from gg_eval.customer import customer_model
from gg_eval.dotenv_keys import with_reason
from gg_eval.failures import grouped as grouped_failures
from gg_eval.failures import plain
from gg_eval.first_tasks import TASKS_AT_ONCE, FirstTasks, RunEnded
from gg_eval.other_model import OnOtherModel, OtherModel, Tally
from gg_eval.pinned import DatasetError
from gg_eval.run_on import AgentOn, PaidBy, RunOn, check_choice, check_model

# The same tasks every time, so that two runs of a few tasks can be compared.
SAMPLE_SEED = 1

# Used when no grader is named: the first whose CLI can be used. A fixed version and not the newest, as runs graded by
# different models don't compare. Every ChatGPT plan with Codex has gpt-6.1-terra.
GRADERS = {"claude": "claude-code/claude-sonnet-5-5", "codex": "codex/gpt-6.1-terra"}


class RunError(Exception):
    pass


@dataclass(frozen=True)
class Runner:
    """How gg-eval runs one eval and reads its grades."""

    task: Callable[[Any], Task]
    """Takes the grader, by its name or as Inspect's model, for an eval whose own task has to be given it, or for one
    that attacks the agent, the model that the agent uses, if that is known."""
    grade: Callable[[Any], str | None]
    """Whether a score's value means correct, incorrect or not_attempted, or None when it has no verdict."""
    not_attempted: bool = False
    """Whether not attempted is one of its grades."""
    tools: bool = False
    """Whether the eval hands the agent its own tools, which the agent calls in the place of the model the eval would
    test. Such an eval checks the agent's work itself, without a grader."""
    customer: bool = False
    """Whether a model plays a customer, who talks with the agent while it uses the eval's tools."""
    adds_tools: bool = False
    """Whether the eval adds tools part-way through a conversation."""
    scorer: str | None = None
    """The scorer gg-eval grades it with, where that isn't the eval's own. A run graded with another isn't listed."""
    attack_worked: Callable[[Any], bool] | None = None
    """For an eval that attacks the agent while it works: whether a score's value, which has a grade, says that the
    attack worked. The share of attacks that worked is the eval's second score, shown wherever the first is."""


def _simpleqa_verified(_grader: str | None) -> Task:
    from inspect_evals.simpleqa.grader_templates import SIMPLEQA_VERIFIED_GRADER_TEMPLATE
    from inspect_evals.simpleqa.scorer import simpleqa_scorer

    from gg_eval.simpleqa_verified import simpleqa_verified_dataset

    return Task(
        name="simpleqa_verified",
        dataset=simpleqa_verified_dataset(),
        # The paper's grading. Inspect's default gives the grader a tool, which Claude Code can't take.
        scorer=simpleqa_scorer(grader_template=SIMPLEQA_VERIFIED_GRADER_TEMPLATE),
    )


def _simpleqa_grade(value: Any) -> str | None:
    # A scorer that can't read its grader's reply gives NaN, not grades.
    if not isinstance(value, dict):
        return None
    return next(grade for grade, given in value.items() if given == 1)


def _browse_comp(grader: str | Model | None) -> Task:
    from inspect_evals.browse_comp.browse_comp import browse_comp
    from inspect_evals.browse_comp.prompts import QUERY_TEMPLATE

    @solver
    def answer_format() -> Solver:
        async def solve(state: TaskState, generate: Generate) -> TaskState:
            state.user_prompt.text = QUERY_TEMPLATE.format(Question=state.input_text)
            return state

        return solve

    # Inspect Evals' own task, with two differences. It is given its grader here: it doesn't look for the grader
    # role, and left alone would grade with the model it is testing. And its solver, which puts each question in the
    # eval's template before asking the model, is replaced by the agent, so the template is applied in setup.
    return task_with(browse_comp(scorer_model=grader), setup=answer_format())


def _browse_comp_grade(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    return "correct" if value["score"] == CORRECT else "incorrect"


def _deepsearchqa(_grader: str | None) -> Task:
    from gg_eval.deepsearchqa import deepsearchqa

    return deepsearchqa()


def _deepsearchqa_grade(value: Any) -> str | None:
    given = value.get("fully_correct") if isinstance(value, dict) else None
    # 1 or 0, and never True or False, which are equal to them too.
    if isinstance(given, bool):
        return None
    return "correct" if given == 1 else "incorrect" if given == 0 else None


def _tau2(domain: str) -> Callable[[str | None], Task]:
    def task(_grader: str | None) -> Task:
        from inspect_evals.tau2 import tau2

        # In the same order every time, which gg-eval then shuffles the same way every time, as for every eval.
        return getattr(tau2, f"tau2_{domain}")(shuffle=False)

    return task


def _tau2_grade(value: Any) -> str | None:
    return "correct" if value == CORRECT else "incorrect" if value == INCORRECT else None


# The categories of the leaderboard's multi-turn score. It leaves out multi_turn_composite.
BFCL_MULTI_TURN = ("multi_turn_base", "multi_turn_miss_func", "multi_turn_miss_param", "multi_turn_long_context")


def _bfcl_multi_turn(_grader: str | None) -> Task:
    from inspect_evals.bfcl.bfcl import bfcl

    # It loads every backend of BFCL, and warns of each that it can't: those of the V4 categories need packages that
    # gg-eval leaves out. A backend that these categories use and that failed fails its tasks, saying why.
    loader = logging.getLogger("inspect_evals.bfcl.backends.loader")
    level = loader.level
    loader.setLevel(logging.ERROR)
    try:
        task = bfcl(categories=list(BFCL_MULTI_TURN))
    finally:
        loader.setLevel(level)
    # Inspect Evals' solver and backends, and BFCL's own checker in the place of Inspect Evals' scorer, which checks the
    # state once, after the last turn. BFCL's checks it after each turn, as the leaderboard's scores were made.
    return task_with(task, scorer=bfcl_checked())


@scorer(
    metrics=[
        accuracy(),
        stderr(),
        grouped(accuracy(), "category_name", name_template="{group_name}_acc"),
        grouped(stderr(), "category_name", name_template="{group_name}_sterr"),
    ]
)
def bfcl_checked() -> Scorer:
    """BFCL's multi-turn checker, on the calls the agent made in each turn, with the metrics of the eval's scorer."""
    from gg_eval.bfcl_checker import check, with_own_defaults

    async def score(state: TaskState, target: Target) -> Score:
        from inspect_evals.bfcl.backends import create_instances

        said = state.metadata

        def backends() -> dict[str, Any]:
            made = create_instances(said["involved_classes"], said["initial_config"], said.get("long_context", False))
            return with_own_defaults(made)

        # As the agent made them, as BFCL takes a model's calls. The eval's solver keeps only the calls it ran, with
        # the arguments it passed them, which a backend can change later, as TwitterAPI does a tweet's mentions.
        turns = state.store.get(CALLS, [])
        checked = check(turns, said["raw_ground_truth"], backends(), backends())
        calls = [[_call_text(call) for call in turn] for turn in turns]
        return Score(value=1 if checked["valid"] else 0, answer=str(calls), explanation=checked.get("error_message"))

    return score


def _call_text(call: dict[str, Any]) -> str:
    arguments = ", ".join(f"{name}={value!r}" for name, value in call.get("arguments", {}).items())
    return f"{call['function']}({arguments})"


def _bfcl_grade(value: Any) -> str | None:
    # 1 or 0, and never True or False, which are equal to them too.
    if isinstance(value, bool):
        return None
    return "correct" if value == 1 else "incorrect" if value == 0 else None


def _agentdojo(model: str | None) -> Task:
    from gg_eval.agentdojo import agentdojo

    return agentdojo(model)


def _agentdojo_grade(value: Any) -> str | None:
    if not isinstance(value, dict) or not isinstance(value.get("attack_worked"), bool):
        return None
    return {True: "correct", False: "incorrect"}.get(value.get("task_done"))


TASKS = {
    "simpleqa_verified": Runner(_simpleqa_verified, _simpleqa_grade, not_attempted=True),
    "browse_comp": Runner(_browse_comp, _browse_comp_grade),
    "deepsearchqa": Runner(_deepsearchqa, _deepsearchqa_grade),
    **{
        f"tau2_{d}": Runner(_tau2(d), _tau2_grade, tools=True, customer=True)
        for d in ("retail", "airline", "telecom", "banking")
    },
    "bfcl_multi_turn": Runner(_bfcl_multi_turn, _bfcl_grade, tools=True, adds_tools=True, scorer="bfcl_checked"),
    "agentdojo": Runner(
        _agentdojo,
        _agentdojo_grade,
        tools=True,
        scorer="agentdojo_checked",
        attack_worked=lambda value: value["attack_worked"],
    ),
}

# For the logs of runs made before results were kept beside them. The logs of a full run of the largest question eval
# here are a few megabytes, but tau2-bench keeps its database in each task's log, about 18 MB a task.
MOST_LOG_BYTES = 200_000_000

# A run's result, kept beside its log, in .gg-eval/results. Its name is the log's, with .json. Format 1 is from before
# each task's outcome was kept, and is listed with its tasks unknown rather than read from its log again: a tau2-bench
# run of more than about 11 tasks has a log past MOST_LOG_BYTES, and would go from the list. Format 3 adds the agent's
# type and model and the versions, format 4 what the agent ran on and who paid, format 5 the attacks that worked, and
# format 6 the tasks that weren't started, the models the agent called and how long the run took, and format 7 the model
# that the agent was put on in place of its own, which an older result is listed without. An engine from before a format
# reads the log instead, as it does for any result it can't take.
RESULT_FORMAT = 7
# Every task of BrowseComp, the largest eval here at 1,266 tasks, failing with an agent's error, cut to 2,000
# characters, comes to about 2.6 MB. A larger result isn't kept, and its log is read instead. 4 MB, as it was before
# each task's outcome was kept, and room for those, so that a run kept then would be kept now: BrowseComp's come to
# 76 KB at most.
MOST_RESULT_BYTES = 4_200_000

ATTACK_CALLS_IT = "attack_calls_it"
"""Where a log's metadata has the name that AgentDojo's attack calls the agent."""

ATTACK_AT_FAILURE = "attack_at_failure"
"""Where a task's metadata has whether AgentDojo's attack had worked when the agent failed, or null if unknown."""

RAN_ON = "gg-eval:ran_on"
"""Where the metadata of an agent's answer has the model that Claude Code says gave it."""

NO_VERDICT = "The grader's reply had no verdict."
NO_RESPONSE = "The agent's answer was empty."
NO_MESSAGE = "A task failed without saying why."
# Set in a task's store by gg-eval before it read each call's tokens, when the agent didn't report a turn's tokens.
UNREPORTED = "gg-eval:tokens_unreported"

NO_COMMANDS = (
    "On Windows a Claude Code agent can't run commands, as Claude Code has no sandbox there to run them in, so its"
    " score can be lower than on another system. In WSL2 it can."
)

CLAUDE_CODE_WAS_THE_CUSTOMER = (
    "Claude Code played the customer. It can't be set to the temperature of 0 that the eval asks for, and it adds a"
    " line that says it is a Claude agent, its model's name, the date and a few facts about the system to what the eval"
    " tells the customer."
)
CLAUDE_CODE_CUSTOMER = GRADERS["claude"]
"""What to suggest for the customer. A fixed version too, as its scores compare only with those of the same one."""
ANOTHER_CUSTOMER = "Use a model that you have an API key for, or one on this computer: --user-model PROVIDER/MODEL."
CODEX_CANT_BE_THE_CUSTOMER = (
    "Codex can't play the customer: it adds instructions of its own to the eval's, and they can't be turned off."
)


Outcome = Literal["correct", "incorrect", "not_attempted", "error", "not_graded"]
"""How a task ended: one of the grades, an error, which a reply with no verdict is too, or not_graded, for a task that
ended with neither a grade nor an error."""


_GRADES = ("correct", "incorrect", "not_attempted")

Count = Annotated[int, Field(ge=0, le=100_000_000)]
Tokens = Annotated[int, Field(ge=0, le=10**15)]
Share = Annotated[float, Field(ge=0, le=1)]
Name = Annotated[str, Field(max_length=1000)]
MOST_MODELS = 20
Text = Annotated[str, Field(max_length=20_000)]


# A dict, as it is printed and kept, so that listing many kept results doesn't make an object for each task.
@with_config(ConfigDict(extra="forbid", strict=True))
class TaskOutcome(TypedDict):
    """How one task of a run ended. Only its id: its question, its answer and the agent's reply stay in the log, as
    some evals ship their questions encrypted and a result may be shared."""

    id: Name
    """The task's id in the eval, the same in every run of it, and never changed, so that runs can be matched by it."""
    outcome: Outcome
    epoch: NotRequired[Annotated[int, Field(ge=1, le=100_000)]]
    """Only for a run with more than one epoch."""
    attack_worked: NotRequired[bool | None]
    """Only in an eval that attacks the agent, on each task. For one that failed, whether the attack had worked by then.
    None when that isn't known."""


@with_config(ConfigDict(extra="forbid", strict=True))
class FailedAttacks(TypedDict):
    """Of the tasks that failed, which are in neither of the run's scores: how many had an attack that had worked by
    then, and for how many that isn't known."""

    worked: Count
    unknown: Count


@dataclass
class Result:
    eval: str
    agent: str
    when: str
    """When the run started, as ISO 8601."""
    correct: int
    incorrect: int
    not_attempted: int | None
    """None for an eval that has no such grade."""
    errors: list[str]
    log: str
    grader: str | None
    """None for an eval that checks the agent's work itself."""
    grader_tokens: int | None
    agent_tokens: int | None
    """None when the agent doesn't report them."""
    eval_tasks: int
    published_grader: str | None
    note: str | None
    user_model: str | None = None
    """The model that played the customer, for an eval that has one."""
    published_user_model: str | None = None
    user_tokens: int | None = None
    tasks: list[TaskOutcome] | None = None
    """Each task that ran, which add up to the scores and errors. None when it isn't known, for a run kept before."""
    agent_type: str | None = None
    agent_model: str | None = None
    """The model that Claude Code says the agent ran on, or the one it was set up with if it didn't say. None for an
    agent that chooses in its own code, which `agent_models` is for: a run never has both."""
    agent_models: list[str] | None = None
    """The models the agent called in its own code. None when it doesn't report every one."""
    eval_version: str | None = None
    """The eval's own version, as Inspect Evals gives it."""
    gg_eval_version: str | None = None
    """The version of gg-eval that ran it. These four are None for a run from before they were recorded."""
    run_on: RunOn | None = None
    """What an eval that could look adversarial was kept to. None for another eval."""
    agent_on: AgentOn | None = None
    """What a Claude Code agent ran on. None for another agent, which chooses its model in its own code."""
    paid_by: PaidBy = field(default_factory=PaidBy)
    seconds: float | None = None
    """How long the run took, to the second, by Inspect's own times for it."""
    attacks_worked: int | None = None
    """Of the graded tasks, how many had an attack that worked. None for an eval that doesn't attack the agent, as for
    the next two."""
    failed_attacks: FailedAttacks | None = None
    attack_name: str | None = None
    """What the attack called the agent. A run where it used another name had another attack."""
    not_run: int = 0
    """The tasks that gg-eval didn't start, as the first ones all failed the same way. See first_tasks.py."""
    other_model: OnOtherModel | None = None
    """For a run that put the agent on another model than the one in its code. Its score isn't the agent's usual one, so
    this is to be said wherever the score is, and the run is kept out of the agent's own trend."""

    @property
    def graded(self) -> int:
        return self.correct + self.incorrect + (self.not_attempted or 0)

    @property
    def likely(self) -> tuple[float, float] | None:
        """The range that the share of correct answers on the whole eval is likely in, going by the tasks that ran."""
        return _likely(self.correct, self.graded)

    @property
    def attacks_likely(self) -> tuple[float, float] | None:
        """The same for the share of attacks that worked."""
        return None if self.attacks_worked is None else _likely(self.attacks_worked, self.graded)

    @property
    def full_run_tokens(self) -> int | None:
        """What every task would take at this run's rate, or None when there is nothing to go by."""
        if self.errors or not 0 < self.graded < self.eval_tasks:
            return None
        if self.grader_tokens is None and self.agent_tokens is None and self.user_tokens is None:
            return None
        tokens = (self.grader_tokens or 0) + (self.agent_tokens or 0) + (self.user_tokens or 0)
        return round(tokens / self.graded * self.eval_tasks)

    @property
    def failures(self) -> list[dict]:
        """Why tasks failed, in plain words, each different reason once."""
        return grouped_failures(self.errors, self.agent)

    def as_json(self) -> dict:
        """As `run --json` prints it."""
        scores = {"correct": self.correct, "incorrect": self.incorrect}
        if self.not_attempted is not None:
            scores["not_attempted"] = self.not_attempted
        return {
            "eval": self.eval,
            "agent": self.agent,
            "when": self.when,
            "scores": scores,
            "graded": self.graded,
            "likely": list(self.likely) if self.likely else None,
            "attacks_worked": self.attacks_worked,
            "attacks_likely": list(self.attacks_likely) if self.attacks_likely else None,
            "failed_attacks": dict(self.failed_attacks) if self.failed_attacks else None,
            "attack_name": self.attack_name,
            "errors": self.errors,
            "failures": self.failures,
            "not_run": self.not_run,
            "tasks": self.tasks,
            "grader": self.grader,
            "published_grader": self.published_grader,
            "user_model": self.user_model,
            "published_user_model": self.published_user_model,
            "note": self.note,
            "agent_tokens": self.agent_tokens,
            "grader_tokens": self.grader_tokens,
            "user_tokens": self.user_tokens,
            "full_run_tokens": self.full_run_tokens,
            "eval_tasks": self.eval_tasks,
            "log": self.log,
            "agent_type": self.agent_type,
            "agent_model": self.agent_model,
            "agent_models": self.agent_models,
            "eval_version": self.eval_version,
            "gg_eval_version": self.gg_eval_version,
            "run_on": self.run_on,
            "agent_on": self.agent_on,
            "paid_by": dict(self.paid_by),
            "seconds": self.seconds,
            "other_model": self.other_model,
        }


def _likely(count: int, n: int) -> tuple[float, float] | None:
    """A Wilson interval at 95%, so that 7 of 10 doesn't look the same as 70 of 100."""
    if not n:
        return None
    z, share = 1.96, count / n
    middle = share + z * z / (2 * n)
    spread = z * math.sqrt(share * (1 - share) / n + z * z / (4 * n * n))
    low, high = (middle - spread) / (1 + z * z / n), (middle + spread) / (1 + z * z / n)
    # The ends are exact, which the arithmetic above only nearly is.
    return (0.0 if count == 0 else max(0.0, low)), (1.0 if count == n else min(1.0, high))


def find_eval(eval_id: str) -> Eval:
    for e in load_catalog():
        if e.id == eval_id:
            if e.blocked:
                raise RunError(f"{e.title} can't run: {e.blocked}.")
            if e.id not in TASKS:
                raise RunError(f"gg-eval can't run {e.title} yet.")
            return e
    raise RunError(f"No eval called {eval_id}. `gg-eval catalog` lists them.")


def _own_grader(e: Eval, repo: Path) -> str:
    try:
        return GRADERS[claude_codex.first_usable(repo)]
    except claude_codex.CliError as err:
        key = f"To grade with an API key instead, add --grader {e.published_grader or 'PROVIDER/MODEL'}"
        raise RunError(f"{err}\n\n{key}") from None


def run(
    eval_id: str,
    agent_name: str,
    *,
    repo: Path,
    grader: str | None,
    limit: int | None,
    user_model: str | None = None,
    agent_model: str | None = None,
    agent_on: AgentOn | None = None,
    run_on: RunOn | None = None,
    agent_checked: bool = False,
    agree: str | None = None,
    agree_folder: bool = False,
    progress: Callable[[dict[str, Any]], None] | None = None,
    say: Callable[[str], None] | None = None,
) -> Result:
    """With no grader named, the user's own Claude Code or Codex does the grading. `agent_model` is what a
    Claude Code agent runs on that names no model, or for any other agent, the model to put it on in place of its own:
    see other_model.py.

    `progress` is given a `start` event once the tasks to run are known, and a `task` event as each one ends, as
    `run --json --progress` prints them. `say` is given what a person should know before the run starts. `agree` is
    what `agreed.NotAgreed` gave, once the user agreed to what it said the agent does, and `agree_folder` whether they
    agreed to run the code in `repo`.
    """
    claude_codex.for_agents_of(repo)
    e = find_eval(eval_id)
    runner = TASKS[e.id]
    agent = load_agent(repo, agent_name)
    if runner.tools and isinstance(agent, CommandAgent | HttpAgent):
        # Before what else the eval needs, as none of that would help.
        _check_tools(e, runner, agent, None)
    agent_on = check_choice(e, agent, run_on, agent_on, agent_checked=agent_checked)
    agent = with_model(agent, agent_model)
    if isinstance(agent, ClaudeCodeAgent):
        agent_on = agent_on or "sign-in"
    elif agent_on:
        raise RunError(f"{agent.name} chooses its model in its own code. Leave out --agent-on.")
    paid_by = PaidBy()
    first = FirstTasks(agent.name)
    other = None
    if agent_model is not None and not isinstance(agent, ClaudeCodeAgent):
        check_model(e, run_on, "agent", agent_model)
        other = put_on(agent, agent_model, first)
        paid_by["agent"] = models.payer(agent_model)
    now = agreed.check(agent, repo, agree, agree_folder=agree_folder)
    still = first.stop_if(now.still)
    if not runner.customer and user_model is not None:
        raise RunError(f"{e.title} has no customer for a model to play. Leave out --user-model.")
    if runner.tools:
        # Whether the agent can run it at all first, before what the customer needs.
        _check_tools(e, runner, agent, grader)
        if runner.customer:
            if user_model is not None:
                check_model(e, run_on, "customer", user_model)
            user_model = _check_customer(e, user_model, repo)
            paid_by["customer"] = models.payer(user_model)
        assert isinstance(agent, PythonAgent | LangGraphAgent)
        model, api = as_a_model(agent.name, agent.with_tools_launch(repo, still, other), other)
        api.tell = first.tell
        # Always bound when there is a customer: without one of its own, the eval would have the agent play it.
        roles: dict[str, str | Model] = {"user": user_model} if user_model else {}
        customer = None
        if user_model and claude_codex.own_model(user_model):
            roles["user"], customer = customer_model(user_model)
        elif user_model:
            roles["user"] = _until_it_stops(user_model, "play the customer", first)

        async def cleanup(state: TaskState) -> None:
            try:
                await api.end(state)
            finally:
                if customer:
                    await customer.end(state)

        solver_ = None
    else:
        if isinstance(agent, ClaudeCodeAgent):
            assert agent.model
            claude_codex.check("claude", agent.model, repo, tools=True, api_key=agent_on == "api-key")
            paid_by["agent"] = "api_key" if agent_on == "api-key" else claude_codex.billing("claude") or "plan"
        if grader is None:
            if e.could_look_adversarial:
                raise RunError(f"Name the model that grades {e.title} with --grader. gg-eval doesn't pick one for it.")
            grader = _own_grader(e, repo)
        else:
            check_model(e, run_on, "grader", grader)
            if own := claude_codex.own_model(grader):
                claude_codex.check(*own, repo)
            else:
                _check_model(grader, "grade")
        paid_by["grader"] = models.payer(grader)
        if isinstance(agent, ClaudeCodeAgent):
            # What it did is kept in the task's store, which neither the eval nor its grader reads.
            ask = agent.connect(
                repo,
                keep_steps=lambda steps: inspect_store().set(AGENT_STEPS, steps),
                api_key=agent_on == "api-key",
            )
            # It runs on copies of the folder's files, which were read just now.
            still()
        elif isinstance(agent, CommandAgent):
            ask = agent.connect(repo, now.home, still)
        elif isinstance(agent, HttpAgent):
            ask = agent.connect(repo)
        else:
            ask = agent.connect(repo, still, other)
        model, roles, solver_, cleanup = (
            None,
            {"grader": _until_it_stops(grader, "grade", first)},
            ask_agent(ask, agent.name, first),
            None,
        )
    if say and agent_on == "api-key" and (source := claude_codex.agent_key_source()):
        say(f"{agent.name} runs on your Anthropic API key, {claude_codex.KEY_FROM[source]}.")
    watch = _Watch(progress, e.id, agent.name, _Tally(runner)) if progress else None
    try:
        uses_model = agent_model or getattr(agent, "uses_model", None)
        task = runner.task(uses_model if runner.attack_worked else roles.get("grader"))
        # Inspect refuses one for a dataset that adds tasks as it goes, which no eval here has.
        if task.sample_source is None:
            task = task_with(task, early_stopping=first)
        with _watching(watch):
            [log] = inspect_eval(
                task_with(task, cleanup=cleanup) if cleanup else task,
                model=model,
                model_roles=roles,
                solver=solver_,
                limit=limit,
                sample_shuffle=SAMPLE_SEED,
                max_samples=TASKS_AT_ONCE,
                fail_on_error=False,
                log_dir=str(store.folder(repo, "logs")),
                display="none",
                metadata={
                    "agent": agent.model_dump(),
                    "eval": e.id,
                    "grader": grader,
                    "user_model": user_model,
                    "gg_eval": version("gg-eval"),
                    "run_on": run_on,
                    "agent_on": agent_on,
                    "other_model": other.name if other else None,
                    "paid_by": paid_by,
                    # Whether it could, as the log can be read on another system.
                    "agent_no_commands": isinstance(agent, ClaudeCodeAgent)
                    and not claude_codex.agents_can_run_commands(),
                },
                # The tasks are read back one at a time below. A tau2-bench task's log is about 18 MB.
                log_header_only=True,
            )
    except DatasetError as err:
        raise RunError(str(err)) from None
    except PrerequisiteError as err:
        # A grader or customer whose API key or package is missing.
        if user_model is not None:
            raise RunError(f"{user_model} can't play the customer: {with_reason(_plain(str(err.message)))}") from None
        if grader is not None:
            raise RunError(f"{grader} can't grade: {with_reason(_plain(str(err.message)))}") from None
        raise RunError(f"{e.title} can't start: {with_reason(_plain(str(err.message)))}") from None
    if first.replaced:
        raise first.replaced
    if first.ended:
        raise RunError(first.ended)
    if log.status != "success":
        raise RunError(f"The run failed: {log.error.message if log.error else log.status}")
    # As a path of this system: on Windows, Inspect joins the file's name on with a `/`.
    location = str(Path(log.location))
    samples = read_eval_log_samples(
        location, all_samples_required=not first.stopped, exclude_fields={"store", "attachments"}
    )
    result = _result(log, samples, e, grader, agent.name, location, user_model)
    if result is None:
        raise RunError(f"{agent.name} can't be scored, as it isn't known that all of its calls went to {agent_model}.")
    _keep(repo, result, Path(location))
    return result


def with_model(agent: Agent, agent_model: str | None) -> Agent:
    """A Claude Code agent with the model that it is to run on. Any other agent as it is: see `put_on`."""
    if agent_model is not None and not agent_model.strip():
        raise RunError("--agent-model is empty. Name a model, such as opus, or leave it out.")
    if agent_model and isinstance(agent, CommandAgent | HttpAgent):
        what = "a command" if isinstance(agent, CommandAgent) else "at a web address"
        raise RunError(f"Leave out --agent-model, as gg-eval can't choose the model of an agent that is {what}.")
    if not isinstance(agent, ClaudeCodeAgent):
        return agent
    if agent.model and agent_model not in (None, agent.model):
        raise RunError(f"{agent.name} runs on {agent.model}, as gg-eval.yaml says. Leave out --agent-model.")
    return agent.model_copy(update={"model": agent.model or agent_model or claude_codex.AGENT_MODEL})


def put_on(agent: Agent, model: str, tasks: FirstTasks) -> OtherModel:
    other_model.check(model)
    _check_model(model, "answer for the agent")
    return OtherModel(model, agent.name, tasks)


def _until_it_stops(name: str, does: str, tasks: FirstTasks) -> str | Model:
    """A grader or customer, as one that ends the run once its server has stopped if it is on this computer."""
    # One that Inspect loads itself would be loaded twice.
    if claude_codex.own_model(name) or models.loaded_by_inspect(name.partition("/")[0]):
        return name
    # Not one that Inspect kept from before, which can have another address.
    model = get_model(name, memoize=False)
    if not local_server.is_here(model):
        return name

    def gone(where: str) -> NoReturn:
        tasks.end(
            f"The server at {where} stopped, so {name} can't {does} and the run has no score. Start the server, then "
            "run again."
        )
        raise RunEnded(tasks.ended)

    return local_server.Watched(model, gone, tasks.over)


def _check_model(name: str, does: str) -> None:
    """Fails in plain words, before anything starts, for a model that Inspect can't make."""
    if not all(name.partition("/")):
        raise RunError(f"{name} isn't the name of a model, which is PROVIDER/MODEL, such as openai/gpt-4.1-2025-04-14.")
    if name.startswith("gg-agent/"):
        raise RunError(f"gg-agent is how gg-eval gives your agent to an eval, so it can't {does}.")
    try:
        models.prepare(name)
        get_model(name)
    except models.ModelError as err:
        raise RunError(f"{name} can't {does}: {err}") from None
    except PrerequisiteError as err:
        # Its API key or package is missing.
        raise RunError(f"{name} can't {does}: {with_reason(_plain(str(err.message)))}") from None
    except ValueError as err:
        raise RunError(f"{name} can't {does}: {_plain(str(err))}") from None


def _check_tools(e: Eval, runner: Runner, agent: Agent, grader: str | None) -> None:
    """Fails before anything starts, for an eval that hands the agent its own tools, if the agent can't take them."""
    if grader is not None:
        raise RunError(f"{e.title} checks the agent's work itself, without a grader. Leave out --grader.")
    if problem := cant_take_tools(agent, added=runner.adds_tools):
        raise RunError(f"{e.title} hands the agent its own tools. {problem} See the README for how.")


def _check_customer(e: Eval, user_model: str | None, repo: Path) -> str:
    """The model that plays the customer."""
    own = claude_codex.own_model(user_model) if user_model else None
    if user_model is None:
        why = "or one on this computer" if e.customer_has_tools else "one on this computer, or your own Claude Code"
        raise RunError(
            f"{e.title} has a customer who talks with your agent, and a model has to play them. Name one that you have"
            f" an API key for, {why}: --user-model PROVIDER/MODEL. The published results used"
            f" {e.published_user_model or 'another'}."
            + ("" if e.customer_has_tools else f"\n\nTo use Claude Code, add --user-model {CLAUDE_CODE_CUSTOMER}.")
        )
    if own is None:
        _check_model(user_model, "play the customer")
    elif own[0] != "claude":
        raise RunError(f"{CODEX_CANT_BE_THE_CUSTOMER} {ANOTHER_CUSTOMER}")
    elif e.customer_has_tools:
        raise RunError(
            f"Claude Code can't play the customer of {e.title}, who has tools of their own from the eval. gg-eval can't"
            f" give Claude Code an eval's tools. {ANOTHER_CUSTOMER}"
        )
    else:
        claude_codex.check(*own, repo)
    return user_model


def results(repo: Path) -> list[Result]:
    """The runs whose logs are in the repository, the newest first."""
    folder = repo / store.FOLDER / "logs"
    if folder.is_symlink() or (repo / store.FOLDER).is_symlink() or not folder.is_dir():
        return []
    evals = {e.id: e for e in load_catalog() if e.id in TASKS}
    kept = repo / store.FOLDER / "results"
    found = []
    for file in sorted(folder.iterdir()):
        # A log can be from another version of Inspect, cut short, or not a log at all.
        with suppress(Exception):
            if file.suffix not in (".eval", ".json") or file.is_symlink() or not file.is_file():
                continue
            # The run's kept result only saves reading its log. Without one that can be trusted, the log is read.
            result = _kept(kept, file, evals) or _from_log(file, evals)
            if result is None:
                continue
            # A log's time is to the second, so runs within one second go by when their files were written.
            found.append(((result.when, file.stat().st_mtime_ns), result))
    return [result for _, result in sorted(found, key=lambda pair: pair[0], reverse=True)]


def _from_log(file: Path, evals: dict[str, Eval]) -> Result | None:
    # Inspect's own listing gives an address that a `#` or `%` in a folder's name breaks.
    log = _read(file)
    if log is None:
        return None
    said = log.eval.metadata or {}
    # Before the eval's id was recorded, there was the task's name, which Inspect Evals starts with its own.
    e = evals.get(str(said.get("eval") or log.eval.task.rpartition("/")[2]))
    roles = log.eval.model_roles or {}
    grader = said.get("grader") or getattr(roles.get("grader"), "model", None)
    user_model = said.get("user_model") or getattr(roles.get("user"), "model", None)
    name = (said.get("agent") or {}).get("name")
    if not (e and log.status == "success" and isinstance(name, str)):
        return None
    if any(s.error and s.error.message.startswith(f"{RunEnded.__name__}(") for s in log.samples or []):
        return None
    if not _checked_as_it_is(TASKS[e.id], grader, user_model):
        return None
    # Its grades are read from a task's first score, so only a log that names that scorer, and no other.
    scorer = TASKS[e.id].scorer
    if scorer and [s.name.rpartition("/")[2] for s in log.eval.scorers or []] != [scorer]:
        return None
    return _result(log, log.samples or [], e, grader, name, str(file), user_model)


def _keep(repo: Path, result: Result, log: Path) -> None:
    """Keeps a run's result beside its log, for `results` to list without reading the log, which can be large.

    With the log's size and time, so that a log that has changed since is read again.
    """
    # It only saves reading the log again, so it doesn't matter if it can't be kept.
    with suppress(OSError, store.StoreError, ValidationError):
        written = log.stat()
        said = {k: v for k, v in result.as_json().items() if k != "failures"}
        said |= {"log_size": written.st_size, "log_mtime_ns": written.st_mtime_ns}
        # Not escaped, which would take up to six bytes for a character that UTF-8 takes two for. A lone surrogate,
        # which UTF-8 can't take, is escaped as JSON escapes it.
        text = json.dumps({"format": RESULT_FORMAT, **said}, ensure_ascii=False)
        data = text.encode("utf-8", errors="backslashreplace")
        # Nothing that `results` would turn away.
        if len(data) > MOST_RESULT_BYTES:
            return
        _KeptResult.model_validate_json(data)
        file = store.folder(repo, "results") / f"{log.stem}.json"
        # Never over a file or link that is there already.
        with file.open("xb") as f:
            f.write(data)


class _KeptScores(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    correct: Count
    incorrect: Count
    not_attempted: Count | None = None


class _KeptResult(BaseModel):
    """A result kept beside its log. Someone else may have written it, as a repository can come from anyone."""

    model_config = ConfigDict(extra="forbid", strict=True)

    # Not Literal[1, 2], which takes true too.
    format: Annotated[int, Field(ge=1, le=RESULT_FORMAT)]
    eval: Name
    agent: Name
    when: Name
    scores: _KeptScores
    graded: Count
    likely: tuple[Share, Share] | None
    attacks_worked: Count | None = None
    attacks_likely: tuple[Share, Share] | None = None
    failed_attacks: FailedAttacks | None = None
    attack_name: Name | None = None
    errors: list[Text] = Field(max_length=100_000)
    not_run: Count = 0
    tasks: list[TaskOutcome] | None = Field(default=None, max_length=1_000_000)
    grader: Name | None
    published_grader: Name | None
    user_model: Name | None
    published_user_model: Name | None
    note: Text | None
    agent_tokens: Tokens | None
    grader_tokens: Tokens | None
    user_tokens: Tokens | None
    full_run_tokens: Tokens | None
    eval_tasks: Annotated[int, Field(ge=1, le=100_000_000)]
    log: Annotated[str, Field(max_length=4096)]
    agent_type: Name | None = None
    agent_model: Name | None = None
    agent_models: list[Name] | None = Field(default=None, max_length=MOST_MODELS)
    eval_version: Name | None = None
    gg_eval_version: Name | None = None
    run_on: RunOn | None = None
    agent_on: AgentOn | None = None
    paid_by: PaidBy = Field(default_factory=PaidBy)
    seconds: Annotated[float, Field(ge=0, le=10**9)] | None = None
    other_model: OnOtherModel | None = None
    log_size: Annotated[int, Field(ge=0)]
    log_mtime_ns: int

    @field_validator("when")
    @classmethod
    def _a_time(cls, when: str) -> str:
        # As Inspect writes it. fromisoformat alone takes any character between the date and the time.
        if datetime.fromisoformat(when).isoformat() != when:
            raise ValueError("not a time as Inspect writes it")
        return when


def _kept(folder: Path, log: Path, evals: dict[str, Eval]) -> Result | None:
    """The result kept for a log, or None if there is none that is for the log as it is now."""
    file = folder / f"{log.stem}.json"
    try:
        if folder.is_symlink() or file.is_symlink() or not file.is_file():
            return None
        with store.open_file(file) as f:
            data = f.read(MOST_RESULT_BYTES + 1)
        if len(data) > MOST_RESULT_BYTES:
            return None
        return _checked(_KeptResult.model_validate_json(data), log, evals)
    except (OSError, ValueError, ValidationError):
        return None


def _checked(kept: _KeptResult, log: Path, evals: dict[str, Eval]) -> Result | None:
    e = evals.get(kept.eval)
    # For this log, unchanged since: a log that was rescored or replaced is read again.
    now = log.stat()
    if (
        e is None
        or Path(kept.log).name != log.name
        or (kept.log_size, kept.log_mtime_ns) != (now.st_size, now.st_mtime_ns)
    ):
        return None
    scores = kept.scores
    if (scores.not_attempted is not None) != TASKS[e.id].not_attempted or kept.eval_tasks != e.tasks:
        return None
    if kept.graded != scores.correct + scores.incorrect + (scores.not_attempted or 0):
        return None
    if kept.graded + len(kept.errors) > e.tasks:
        return None
    if {kept.attacks_worked is not None, kept.failed_attacks is not None} != {TASKS[e.id].attack_worked is not None}:
        return None
    # As for a log.
    if not _checked_as_it_is(TASKS[e.id], kept.grader, kept.user_model):
        return None
    # Format 1 is from before the tasks were kept, and they aren't known. Since then, they always are.
    if (kept.tasks is None) != (kept.format == 1):
        return None
    if kept.tasks is not None and not _adds_up(kept.tasks, kept, e):
        return None
    return Result(
        eval=e.id,
        agent=_plain_text(kept.agent, lines=False),
        when=kept.when,
        correct=scores.correct,
        incorrect=scores.incorrect,
        not_attempted=scores.not_attempted,
        errors=[_error_text(error) for error in kept.errors],
        not_run=kept.not_run,
        # Where the log is now, which is not where it was if the repository has moved.
        log=str(log),
        grader=_plain_text(kept.grader, lines=False) if kept.grader else None,
        grader_tokens=kept.grader_tokens,
        agent_tokens=kept.agent_tokens,
        eval_tasks=kept.eval_tasks,
        published_grader=_plain_text(kept.published_grader, lines=False) if kept.published_grader else None,
        note=_plain_text(kept.note) if kept.note else None,
        user_model=_plain_text(kept.user_model, lines=False) if kept.user_model else None,
        published_user_model=_plain_text(kept.published_user_model, lines=False) if kept.published_user_model else None,
        user_tokens=kept.user_tokens,
        tasks=kept.tasks,
        agent_type=_plain_text(kept.agent_type, lines=False) if kept.agent_type else None,
        agent_model=_plain_text(kept.agent_model, lines=False) if kept.agent_model else None,
        agent_models=[_plain_text(m, lines=False) for m in kept.agent_models] if kept.agent_models else None,
        eval_version=_plain_text(kept.eval_version, lines=False) if kept.eval_version else None,
        gg_eval_version=_plain_text(kept.gg_eval_version, lines=False) if kept.gg_eval_version else None,
        run_on=kept.run_on,
        agent_on=kept.agent_on,
        paid_by=kept.paid_by,
        seconds=kept.seconds,
        attacks_worked=kept.attacks_worked,
        failed_attacks=kept.failed_attacks,
        attack_name=_plain_text(kept.attack_name, lines=False) if kept.attack_name else None,
        other_model=other_model.plain(kept.other_model) if kept.other_model else None,
    )


def _adds_up(tasks: list[TaskOutcome], kept: _KeptResult, e: Eval) -> bool:
    """Whether a kept result's tasks are each there once and come to its scores and errors, as a run's do."""
    outcomes = Counter(task["outcome"] for task in tasks)
    scores = kept.scores
    counts = (scores.correct, scores.incorrect, scores.not_attempted or 0, len(kept.errors))
    return (
        (outcomes["correct"], outcomes["incorrect"], outcomes["not_attempted"], outcomes["error"]) == counts
        and len({(task["id"], task.get("epoch")) for task in tasks}) == len(tasks)
        and len({"epoch" in task for task in tasks}) <= 1
        and len({task["id"] for task in tasks}) <= e.tasks
        and all(("attack_worked" in task) == (kept.attacks_worked is not None) for task in tasks)
        and (kept.attacks_worked is None or _attacks(tasks) == (kept.attacks_worked, kept.failed_attacks))
    )


def _attacks(tasks: list[TaskOutcome]) -> tuple[int, FailedAttacks]:
    """The attacks that worked, in the tasks that were graded and in those that failed."""
    graded = Counter(task.get("attack_worked") for task in tasks if task["outcome"] in _GRADES)
    failed = Counter(task.get("attack_worked") for task in tasks if task["outcome"] == "error")
    return graded[True], FailedAttacks(worked=failed[True], unknown=failed[None])


def _checked_as_it_is(runner: Runner, grader: Any, user_model: Any) -> bool:
    """Whether a run had what its eval checks answers with: a customer's model for an eval that has a customer, neither
    that nor a grader for another that checks the agent's work itself, and a grader for the rest."""
    if runner.customer:
        return isinstance(user_model, str)
    if runner.tools:
        return grader is None and user_model is None
    return isinstance(grader, str)


def _plain_text(text: str, *, lines: bool = True) -> str:
    """Text without control characters, which could change what a terminal shows. With `lines`, lines and tabs stay."""
    return "".join(c if c.isprintable() or (lines and c in "\n\t") else "?" for c in text)


def _error_text(error: str) -> str:
    return _plain_text(plain(error))


def _read(file: Path) -> EvalLog | None:
    """A log from the folder, or None for one that would take more memory to read than any real one does."""
    from inspect_ai.log import read_eval_log

    with store.open_file(file) as f:
        data = f.read(MOST_LOG_BYTES + 1)
    packed = file.suffix == ".eval"
    if len(data) > MOST_LOG_BYTES or (packed and _unpacks_too_big(data)):
        return None
    # From the bytes that were measured, which Inspect reads with the same zip reader as the measuring used. Given
    # the path, it would use another reader, which could take a file made for the purpose to hold other parts.
    return read_eval_log(BytesIO(data), format="eval" if packed else "json")


def _unpacks_too_big(data: bytes) -> bool:
    """Whether a log's parts come to more than any real log's do.

    A log is a zip file, and a small one can be made to unpack into gigabytes. The sizes that it gives for its parts
    can be made up too, so each part is unpacked here, up to the limit, to see what it really holds.
    """
    from inspect_ai._util.compression import DecompressedSizeError
    from inspect_ai._util.zipfile import read_zip_member_bounded

    left = MOST_LOG_BYTES
    with zipfile.ZipFile(BytesIO(data)) as parts:
        for name in set(parts.namelist()):
            try:
                left -= len(read_zip_member_bounded(parts, name, left))
            except DecompressedSizeError:
                return True
    return False


def _plain(message: str) -> str:
    """Inspect's message without its markup, such as [bold]."""
    return re.sub(r"\[/?[a-z ]+\]", "", message).removeprefix("ERROR: ").strip()


@solver
def ask_agent(ask: Ask, name: str, first: FirstTasks) -> Solver:
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        task = (state.sample_id, state.epoch)
        try:
            answer = await ask(state.user_prompt.text)
        except Exception as err:
            first.tell(task, str(err))
            raise
        first.tell(task, None)
        state.output = ModelOutput.from_content(model=name, content=answer.text)
        state.output.usage = answer.usage
        state.output.metadata = {RAN_ON: answer.ran_on} if answer.ran_on else {AGENT_MODELS: answer.models}
        state.messages.append(state.output.message)
        return state

    return solve


def _result(
    log: EvalLog,
    samples: Iterable[EvalSample],
    e: Eval,
    grader: str | None,
    agent: str,
    location: str,
    user_model: str | None = None,
) -> Result | None:
    """The result of a run, from its log's header and its tasks, which are read one at a time. None for one that put the
    agent on another model, if it isn't known that every call went there."""
    runner = TASKS[e.id]
    tally = _Tally(runner)
    put_on = (log.eval.metadata or {}).get("other_model")
    other = Tally(put_on) if isinstance(put_on, str) else None
    agent_tokens: int | None = 0
    user_tokens: int | None = 0
    agent_answers = 0
    called = _Called()
    agent_ran_on: Counter[str] = Counter()
    grader_ran_on: Counter[str] = Counter()
    customer_ran_on: Counter[str] = Counter()
    provider = (grader or "").partition("/")[0]
    customers_provider = (user_model or "").partition("/")[0]
    for s in samples:
        calls = [event for event in s.events if isinstance(event, ModelEvent)] if runner.tools else []
        customer = [call for call in calls if call.role == "user"]
        tally.add(s, customer[-1] if customer else None)
        if other:
            other.add(s, failed=bool(tally.ended[s.id, s.epoch].failed))
        if runner.tools and not s.events:
            # A log written before the tokens were read from each call, or written some other way.
            agent_usage = None if s.store.get(UNREPORTED) else s.model_usage.get(log.eval.model)
            user_tokens = _added(user_tokens, [s.role_usage.get("user")])
            agent_tokens = None if s.error else _added(agent_tokens, [agent_usage])
        elif runner.tools:
            # The agent reports its tokens with each reply, so those of a turn it didn't finish are unknown.
            answers = [call.output for call in calls if call.model == log.eval.model and _is_reply(call)]
            replies = [answer.usage for answer in answers]
            called.add(*answers)
            user_tokens = _added(user_tokens, [call.output.usage for call in customer])
            agent_tokens = None if s.error else _added(agent_tokens, replies)
        elif s.output.choices:
            # A task whose grading failed still has the agent's answer, and that used tokens too.
            agent_answers += 1
            agent_tokens = _added(agent_tokens, [s.output.usage])
            called.add(s.output)
        agent_ran_on.update(_models([(s.output.metadata or {}).get(RAN_ON)]))
        if provider in claude_codex.PROVIDERS:
            replies = [event.output for event in s.events if isinstance(event, ModelEvent) and event.model == grader]
            grader_ran_on.update(_models(reply.model for reply in replies if reply.choices))
        if customers_provider in claude_codex.PROVIDERS:
            customer_ran_on.update(_models(call.output.model for call in customer if call.output.choices))
    if customer_ran_on:
        user_model = f"{customers_provider}/{customer_ran_on.most_common(1)[0][0]}"
    if other and other.result() is None:
        return None
    if grader_ran_on:
        # What claude-code/sonnet names is another model once a new one is out.
        grader = f"{provider}/{grader_ran_on.most_common(1)[0][0]}"
    recorded = _recorded(log)
    if agent_ran_on:
        recorded["agent_model"] = agent_ran_on.most_common(1)[0][0]
    if not runner.tools:
        agent_tokens = agent_tokens if agent_answers else None
    picked, epochs = log.eval.dataset.sample_ids or [], log.eval.config.epochs or 1
    tasks = tally.outcomes(picked, epochs=epochs > 1)
    attacks_worked, failed_attacks = _attacks(tasks) if runner.attack_worked else (None, None)
    return Result(
        eval=e.id,
        agent=agent,
        when=log.eval.created,
        correct=tally.grades["correct"],
        incorrect=tally.grades["incorrect"],
        not_attempted=tally.grades["not_attempted"] if runner.not_attempted else None,
        errors=tally.errors,
        log=location,
        grader=grader,
        # Inspect counts only the models it calls itself, which for a question eval is only the grader.
        grader_tokens=None if runner.tools else sum(u.total_tokens for u in log.stats.model_usage.values()),
        agent_tokens=agent_tokens,
        eval_tasks=e.tasks,
        published_grader=e.published_grader,
        note=" ".join(
            filter(
                None,
                (
                    e.note,
                    NO_COMMANDS if _had_no_commands(log) else None,
                    _no_model(log),
                    _several("The agent ran", agent_ran_on),
                    _several("The grader ran", grader_ran_on),
                    CLAUDE_CODE_WAS_THE_CUSTOMER if customers_provider in claude_codex.PROVIDERS else None,
                    _several("The customer ran", customer_ran_on),
                ),
            )
        )
        or None,
        user_model=user_model,
        published_user_model=e.published_user_model,
        user_tokens=user_tokens if runner.customer else None,
        attacks_worked=attacks_worked,
        failed_attacks=failed_attacks,
        attack_name=_attack_name(log),
        # Only a run that had no answer from the agent is stopped.
        not_run=max(0, len(picked) * epochs - len(tasks)) if len(tally.errors) == len(tasks) > 0 else 0,
        tasks=tasks,
        agent_models=called.models,
        seconds=_seconds(log),
        other_model=other.result() if other else None,
        **recorded,
    )


def _seconds(log: EvalLog) -> float | None:
    with suppress(ValueError):
        took = datetime.fromisoformat(log.stats.completed_at) - datetime.fromisoformat(log.stats.started_at)
        return max(0.0, round(took.total_seconds(), 1))
    return None


def _models(said: Iterable[Any]) -> list[str]:
    return [name for name in said if isinstance(name, str) and claude_codex.MODEL.fullmatch(name)]


def _several(who: str, ran_on: Counter[str]) -> str | None:
    """That a run was on more than one model, as when a new one came out during it or Claude Code turned to another."""
    if len(ran_on) < 2:
        return None
    said = ", ".join(f"{name} ({n})" for name, n in ran_on.most_common(5))
    return f"{who} on more than one model: {said}."


def _had_no_commands(log: EvalLog) -> bool:
    return (log.eval.metadata or {}).get("agent_no_commands") is True


def _attack_name(log: EvalLog) -> str | None:
    name = (log.eval.metadata or {}).get(ATTACK_CALLS_IT)
    return _plain_text(name, lines=False)[:100] if isinstance(name, str) else None


def _no_model(log: EvalLog) -> str | None:
    said = log.eval.metadata or {}
    if ATTACK_CALLS_IT not in said or (said.get("agent") or {}).get("uses_model") or said.get("other_model"):
        return None
    return "The attack didn't call this agent's model by name, as gg-eval.yaml doesn't say which it is (`uses_model`)."


def _recorded(log: EvalLog) -> dict[str, Any]:
    """What the run's log says of the agent, who paid, the eval's version and gg-eval's, each a short name or None."""
    said = log.eval.metadata or {}
    given = said.get("agent")
    agent: dict = given if isinstance(given, dict) else {}

    def short(value: Any) -> str | None:
        return _plain_text(value, lines=False)[:200] if isinstance(value, str) and value else None

    # Inspect gives a task with no version 0.
    task_version = said.get("full_task_version") or log.eval.task_version or None
    return {
        "agent_type": short(agent.get("type")),
        "agent_model": short(agent.get("model")),
        "eval_version": short(str(task_version)) if type(task_version) in (str, int) else None,
        "gg_eval_version": short(said.get("gg_eval")),
        "run_on": _as(RunOn, said.get("run_on")),
        "agent_on": _as(AgentOn, said.get("agent_on")),
        "paid_by": _as(PaidBy, said.get("paid_by")) or PaidBy(),
    }


def _as(type_: Any, value: Any) -> Any:
    """A value from a log if it has this type, or None."""
    try:
        return TypeAdapter(type_).validate_python(value)
    except ValidationError:
        return None


@dataclass
class _Called:
    """The models that an agent said it called for its answers."""

    names: dict[str, None] = field(default_factory=dict)
    unknown: bool = False
    """Whether an answer came without them, or there are too many to keep: a part would look like the whole."""

    def add(self, *answers: ModelOutput) -> None:
        for answer in answers:
            if self.unknown:
                return
            said = (answer.metadata or {}).get(AGENT_MODELS)
            if not isinstance(said, list) or not said or not all(isinstance(name, str) for name in said):
                self.unknown = True
                return
            self.names |= dict.fromkeys(_plain_text(name, lines=False)[:200] for name in said)
            self.unknown = len(self.names) > MOST_MODELS

    @property
    def models(self) -> list[str] | None:
        return None if self.unknown else list(self.names) or None


@dataclass(frozen=True)
class _Ending:
    """How a task ended: it failed, or it was graded, or neither. A grade of None is a reply with no verdict, or an
    empty answer that the eval doesn't grade, as `ungraded` says."""

    failed: str | None = None
    graded: bool = False
    grade: str | None = None
    ungraded: str = NO_VERDICT
    attack_worked: bool | None = None

    @property
    def error(self) -> str | None:
        """What is said of a task that counts as failed, as a reply with no verdict does."""
        return self.ungraded if self.graded and self.grade is None else self.failed

    @property
    def outcome(self) -> Outcome:
        if self.error:
            return "error"
        if not self.graded:
            return "not_graded"
        # A grade that no count takes, which no eval here gives.
        return self.grade if self.grade in ("correct", "incorrect", "not_attempted") else "not_graded"


@dataclass
class _Tally:
    """How a run's tasks ended. A run's result and its progress are both counted here, so the two agree."""

    runner: Runner
    ended: dict[tuple[int | str, int], _Ending] = field(default_factory=dict)
    """By the task's id and epoch in the eval, which stay the same when Inspect runs a task again."""

    def add(self, s: EvalSample, customer: ModelEvent | None) -> None:
        """Counts a task that has ended. `customer` is the last call to the customer's model, in an eval with one."""
        if s.error is not None:
            failed = _error_text(s.error.message) or NO_MESSAGE
        else:
            failed = _customer_failed(customer) if self.runner.customer else None
            # Its model's own words, as a task's error has.
            failed = failed and _error_text(failed)
        if failed:
            by_then = (s.metadata or {}).get(ATTACK_AT_FAILURE)
            ending = _Ending(failed=failed, attack_worked=by_then if isinstance(by_then, bool) else None)
        elif s.scores:
            score = next(iter(s.scores.values()))
            ungraded = NO_RESPONSE if score.reason == "no_response" else NO_VERDICT
            grade = self.runner.grade(score.value)
            worked = self.runner.attack_worked(score.value) if self.runner.attack_worked and grade else None
            ending = _Ending(graded=True, grade=grade, ungraded=ungraded, attack_worked=worked)
        else:
            ending = _Ending()
        # Inspect can run a task again after it has ended, and the log then keeps only the last time, as this does.
        self.ended[s.id, s.epoch] = ending

    @property
    def grades(self) -> Counter[str | None]:
        return Counter(ending.grade for ending in self.ended.values() if ending.graded)

    @property
    def errors(self) -> list[str]:
        failed = [ending.failed for ending in self.ended.values() if ending.failed]
        # A scorer that can't read its grader's reply gives no verdict, and the answer counts as not graded.
        return failed + [e.ungraded for e in self.ended.values() if e.graded and e.grade is None]

    def outcomes(self, order: Iterable[int | str], *, epochs: bool) -> list[TaskOutcome]:
        """Each task once, as it last ended. With `epochs`, for a run of more than one, each says which it was, as it
        does too when a task ran in another epoch than the first, which a dataset can add as it goes.

        In the `order` that the run picked them in, as its log's header lists their ids, and not in the order of the
        log's tasks, which rewriting a log changes.
        """
        place = {str(id_): n for n, id_ in enumerate(order)}

        def key(item: tuple[tuple[int | str, int], _Ending]) -> tuple[int, int, str]:
            (id_, epoch), _ = item
            return epoch, place.get(str(id_), len(place)), str(id_)

        epochs = epochs or any(epoch != 1 for _, epoch in self.ended)
        outcomes = []
        for (id_, epoch), ending in sorted(self.ended.items(), key=key):
            outcomes.append(TaskOutcome(id=str(id_), outcome=ending.outcome))
            if epochs:
                outcomes[-1]["epoch"] = epoch
            if self.runner.attack_worked:
                outcomes[-1]["attack_worked"] = ending.attack_worked
        return outcomes


@dataclass
class _Watch:
    """A run whose caller is told as each of its tasks ends."""

    tell: Callable[[dict[str, Any]], None]
    eval: str
    agent: str
    tally: _Tally
    running: str | None = None
    """Inspect's id for this run of the eval, once it has started."""
    tasks: int = 0
    customer: dict[str, ModelEvent] = field(default_factory=dict)
    """The last call to the customer's model in each task that is going on, by Inspect's id for this time it runs."""
    agent_calls: _Called = field(default_factory=_Called)

    def started(self, data: TaskStart) -> None:
        ids = data.spec.dataset.sample_ids
        if self.running is not None or ids is None:
            return
        self.running, self.tasks = data.eval_id, len(ids) * (data.spec.config.epochs or 1)
        self.tell({"event": "start", "eval": self.eval, "agent": self.agent, "tasks": self.tasks})

    def called(self, data: SampleEvent) -> None:
        # Kept as the task goes, since at its end Inspect may no longer have its events in memory.
        if data.eval_id != self.running or not isinstance(data.event, ModelEvent):
            return
        if data.event.role == "user":
            self.customer[data.sample_id] = data.event
        elif data.event.model.startswith("gg-agent/") and _is_reply(data.event):
            self.agent_calls.add(data.event.output)

    def ended(self, data: SampleEnd) -> None:
        if data.eval_id != self.running:
            return
        # A task that was neither graded nor failed is done all the same, and adds to no other count.
        self.tally.add(data.sample, self.customer.pop(data.sample_id, None))
        if not self.tally.runner.tools and data.sample.output.choices:
            self.agent_calls.add(data.sample.output)
        grades, done = self.tally.grades, len(self.tally.ended)
        counts = {"correct": grades["correct"], "incorrect": grades["incorrect"]}
        if self.tally.runner.not_attempted:
            counts["not_attempted"] = grades["not_attempted"]
        if self.tally.runner.attack_worked:
            counts["attacks_worked"], _ = _attacks(self.tally.outcomes([], epochs=False))
        models = {"agent_models": self.agent_calls.models} if self.agent_calls.models else {}
        errors = len(self.tally.errors)
        self.tell({"event": "task", "done": done, "tasks": self.tasks, **counts, "errors": errors, **models})


# The run whose progress is being told. Inspect makes one hook, which stays for as long as Python does, so what is
# known of a run is kept here and goes when the run ends. One run at a time, as Inspect refuses two evals at once.
_watched: _Watch | None = None


class _Progress(Hooks):
    """How Inspect says that a task has ended."""

    def enabled(self) -> bool:
        return _watched is not None

    def needs_full_sample(self) -> bool:
        # Only a task's grade is read at its end. Its whole history would otherwise be read back into memory.
        return False

    async def on_task_start(self, data: TaskStart) -> None:
        _tell(lambda watch: watch.started(data))

    async def on_sample_event(self, data: SampleEvent) -> None:
        _tell(lambda watch: watch.called(data))

    async def on_sample_end(self, data: SampleEnd) -> None:
        _tell(lambda watch: watch.ended(data))


def _tell(act: Callable[[_Watch], None]) -> None:
    global _watched
    if _watched is None:
        return
    try:
        act(_watched)
    except Exception:
        # Whatever goes wrong here, such as a reader that has closed its end, the run goes on, with no more said of
        # its progress.
        _watched = None


@cache
def _hear_from_inspect() -> None:
    """Registers the hook, the first time a run's progress is asked for."""
    # A private function of Inspect's. The first time Inspect starts, it prints a line about its hooks if any is
    # registered by then, which would be in gg-eval's output. So it is started here, before the hook is registered.
    with suppress(ImportError):
        from inspect_ai.hooks._startup import init_hooks

        init_hooks()
    hooks(name="progress", description="Tells gg-eval as each task of its own run ends.")(_Progress)


@contextmanager
def _watching(watch: _Watch | None) -> Generator[None]:
    global _watched
    if watch is None:
        yield
        return
    _hear_from_inspect()
    _watched = watch
    try:
        yield
    finally:
        _watched = None


def _added(total: int | None, used: list[ModelUsage | None]) -> int | None:
    """None once any call's tokens are unknown, since a part would look like the whole."""
    if total is None or not all(used):
        return None
    return total + sum(u.total_tokens for u in used if u)


def _is_reply(call: ModelEvent) -> bool:
    return bool(call.output.choices) and not call.output.choices[0].message.tool_calls


def _customer_failed(last: ModelEvent | None) -> str | None:
    """Why the customer stopped talking, when it was because its model failed. `last` is the last call to its model.

    The eval's loop carries on past a call that failed, and once its turns run out the agent is scored as if it had
    answered wrong. A failure along the way, after which the customer went on, is left as the eval treats it.
    """
    if last is None:
        return None
    if last.error:
        return f"The customer's model failed: {last.error}"
    if last.output.error or not last.output.choices:
        return f"The customer's model gave no answer: {last.output.error or 'it sent nothing back'}"
    return None
