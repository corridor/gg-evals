"""Runs one eval on one agent with Inspect."""

import math
import re
import zipfile
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from inspect_ai import Task, task_with
from inspect_ai import eval as inspect_eval
from inspect_ai._util.error import PrerequisiteError
from inspect_ai.event import ModelEvent
from inspect_ai.log import EvalLog, EvalSample
from inspect_ai.model import ModelOutput
from inspect_ai.scorer import CORRECT, INCORRECT
from inspect_ai.solver import Generate, Solver, TaskState, solver

from gg_eval import gg_login, store
from gg_eval.agent_model import UNREPORTED, agent_model
from gg_eval.agents import Agent, Ask, ClaudeCodeAgent, cant_take_tools, load_agent
from gg_eval.catalog import Eval, load_catalog

# The same tasks every time, so that two runs of a few tasks can be compared.
SAMPLE_SEED = 1

# Used when no grader is named: the first whose CLI is connected. Every ChatGPT plan with Codex has gpt-6.1-terra.
GRADERS = {"claude": "gg-login/claude-sonnet-5-5", "codex": "gg-login/gpt-6.1-terra"}


class RunError(Exception):
    pass


@dataclass(frozen=True)
class Runner:
    """How gg-eval runs one eval and reads its grades."""

    task: Callable[[str | None], Task]
    """Takes the grader's name, for an eval whose own task has to be given it."""
    grade: Callable[[Any], str | None]
    """Whether a score's value means correct, incorrect or not_attempted, or None when it has no verdict."""
    not_attempted: bool = False
    """Whether not attempted is one of its grades."""
    customer: bool = False
    """Whether a model plays a customer, who talks with the agent while the agent uses the eval's own tools. Such an
    eval checks the agent's work itself, without a grader."""


def _simpleqa_verified(_grader: str | None) -> Task:
    from inspect_evals.simpleqa.dataset import SIMPLEQA_VERIFIED_FIELDS
    from inspect_evals.simpleqa.grader_templates import SIMPLEQA_VERIFIED_GRADER_TEMPLATE
    from inspect_evals.simpleqa.scorer import simpleqa_scorer
    from inspect_evals.utils.huggingface import hf_dataset

    return Task(
        name="simpleqa_verified",
        # Inspect Evals' own task uses someone else's copy, made before Google corrected a question.
        dataset=hf_dataset(
            path="google/simpleqa-verified",
            revision="0dc97e0d28d8233463e005cdc4475cc2a13ba2dc",
            split="eval",
            sample_fields=SIMPLEQA_VERIFIED_FIELDS,
        ),
        # The paper's grading. Inspect's default gives the grader a tool, which gg-login can't do.
        scorer=simpleqa_scorer(grader_template=SIMPLEQA_VERIFIED_GRADER_TEMPLATE),
    )


def _simpleqa_grade(value: Any) -> str | None:
    # A scorer that can't read its grader's reply gives NaN, not grades.
    if not isinstance(value, dict):
        return None
    return next(grade for grade, given in value.items() if given == 1)


def _browse_comp(grader: str | None) -> Task:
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


def _tau2(domain: str) -> Callable[[str | None], Task]:
    def task(_grader: str | None) -> Task:
        from inspect_evals.tau2 import tau2

        # In the same order every time, which gg-eval then shuffles the same way every time, as for every eval.
        return getattr(tau2, f"tau2_{domain}")(shuffle=False)

    return task


def _tau2_grade(value: Any) -> str | None:
    return "correct" if value == CORRECT else "incorrect" if value == INCORRECT else None


TASKS = {
    "simpleqa_verified": Runner(_simpleqa_verified, _simpleqa_grade, not_attempted=True),
    "browse_comp": Runner(_browse_comp, _browse_comp_grade),
    **{f"tau2_{d}": Runner(_tau2(d), _tau2_grade, customer=True) for d in ("retail", "airline", "telecom", "banking")},
}

# The logs of a full run of the largest eval here are a few megabytes.
MOST_LOG_BYTES = 200_000_000

NO_VERDICT = "The grader's reply had no verdict."

GG_LOGIN_CANT_BE_THE_CUSTOMER = (
    "gg-login can't play the customer: Claude Code and Codex take one message and give back text, and the customer"
    " needs a system prompt, a conversation of many turns and, in some of these evals, tools of its own."
)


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

    @property
    def graded(self) -> int:
        return self.correct + self.incorrect + (self.not_attempted or 0)

    @property
    def likely(self) -> tuple[float, float] | None:
        """The range that the share of correct answers on the whole eval is likely in, going by the tasks that ran.

        A Wilson interval at 95%, so that 7 of 10 doesn't look the same as 70 of 100.
        """
        if not self.graded:
            return None
        z, n, share = 1.96, self.graded, self.correct / self.graded
        middle = share + z * z / (2 * n)
        spread = z * math.sqrt(share * (1 - share) / n + z * z / (4 * n * n))
        low, high = (middle - spread) / (1 + z * z / n), (middle + spread) / (1 + z * z / n)
        # The ends are exact, which the arithmetic above only nearly is.
        return (0.0 if self.correct == 0 else max(0.0, low)), (1.0 if self.correct == n else min(1.0, high))

    @property
    def full_run_tokens(self) -> int | None:
        """What every task would take at this run's rate, or None when there is nothing to go by."""
        if self.errors or not 0 < self.graded < self.eval_tasks:
            return None
        tokens = (self.grader_tokens or 0) + (self.agent_tokens or 0) + (self.user_tokens or 0)
        return round(tokens / self.graded * self.eval_tasks)


def find_eval(eval_id: str) -> Eval:
    for e in load_catalog():
        if e.id == eval_id:
            if e.blocked:
                raise RunError(f"{e.title} can't run: {e.blocked}.")
            if e.id not in TASKS:
                raise RunError(f"gg-eval can't run {e.title} yet.")
            return e
    raise RunError(f"No eval called {eval_id}. `gg-eval catalog` lists them.")


def _connected_grader(e: Eval) -> str:
    key = f"To grade with an API key instead, add --grader {e.published_grader or 'PROVIDER/MODEL'}"
    try:
        connected = gg_login.connected()
    except gg_login.GgLoginError as err:
        raise RunError(f"{err}\n\n{key}") from None
    if not connected:
        raise RunError(f"gg-login can't find Claude Code or Codex. Install one, sign in, then restart it.\n\n{key}")
    return GRADERS[connected[0]]


def run(
    eval_id: str,
    agent_name: str,
    *,
    repo: Path,
    grader: str | None,
    limit: int | None,
    user_model: str | None = None,
) -> Result:
    """With no grader named, whatever the user has connected does the grading."""
    e = find_eval(eval_id)
    runner = TASKS[e.id]
    agent = load_agent(repo, agent_name)
    if runner.customer:
        user_model = _check_customer(e, agent, grader, user_model)
        assert not isinstance(agent, ClaudeCodeAgent)
        model, api = agent_model(agent.name, agent.with_tools_launch(repo))
        # Always bound: with no customer of its own, the eval would have the agent play its own customer.
        roles, solver_, cleanup = {"user": user_model}, None, api.end
    else:
        if user_model is not None:
            raise RunError(f"{e.title} has no customer for a model to play. Leave out --user-model.")
        if isinstance(agent, ClaudeCodeAgent):
            gg_login.check("claude")
        if grader is None:
            grader = _connected_grader(e)
        elif grader.startswith("gg-login/"):
            gg_login.check(gg_login.cli_for(grader.removeprefix("gg-login/")))
        model, roles, solver_, cleanup = None, {"grader": grader}, ask_agent(agent.connect(repo), agent.name), None
    try:
        task = runner.task(grader)
        [log] = inspect_eval(
            task_with(task, cleanup=cleanup) if cleanup else task,
            model=model,
            model_roles=roles,
            solver=solver_,
            limit=limit,
            sample_shuffle=SAMPLE_SEED,
            max_samples=4,
            fail_on_error=False,
            log_dir=str(store.folder(repo, "logs")),
            display="none",
            metadata={"agent": agent.model_dump(), "eval": e.id, "grader": grader, "user_model": user_model},
        )
    except PrerequisiteError as err:
        # A grader or customer whose API key or package is missing.
        if user_model is not None:
            raise RunError(f"{user_model} can't play the customer: {_plain(str(err.message))}") from None
        raise RunError(f"{grader} can't grade: {_plain(str(err.message))}") from None
    if log.status != "success":
        raise RunError(f"The run failed: {log.error.message if log.error else log.status}")
    # As a path of this system: on Windows, Inspect joins the file's name on with a `/`.
    return _result(log, e, grader, agent.name, str(Path(log.location)), user_model)


def _check_customer(e: Eval, agent: Agent, grader: str | None, user_model: str | None) -> str:
    """The model that plays the customer, once it's clear that the agent can take the eval's tools."""
    if grader is not None:
        raise RunError(f"{e.title} checks the agent's work itself, without a grader. Leave out --grader.")
    if problem := cant_take_tools(agent):
        raise RunError(f"{e.title} hands the agent its own tools. {problem} See the README for how.")
    if user_model is None or user_model.startswith("gg-login/"):
        published = e.published_user_model or "PROVIDER/MODEL"
        raise RunError(
            f"{e.title} needs a model to play the customer, one you have an API key for: --user-model PROVIDER/MODEL."
            f" The published results used {published}. The customer's tokens are billed to your API key."
            f"\n\n{GG_LOGIN_CANT_BE_THE_CUSTOMER}"
        )
    return user_model


def results(repo: Path) -> list[Result]:
    """The runs whose logs are in the repository, the newest first."""
    folder = repo / store.FOLDER / "logs"
    if folder.is_symlink() or (repo / store.FOLDER).is_symlink() or not folder.is_dir():
        return []
    evals = {e.id: e for e in load_catalog()}
    found = []
    for file in sorted(folder.iterdir()):
        # A log can be from another version of Inspect, cut short, or not a log at all.
        with suppress(Exception):
            if file.suffix not in (".eval", ".json") or file.is_symlink() or not file.is_file():
                continue
            # Inspect's own listing gives an address that a `#` or `%` in a folder's name breaks.
            log = _read(file)
            if log is None:
                continue
            said = log.eval.metadata or {}
            # Before the eval's id was recorded, there was the task's name, which Inspect Evals starts with its own.
            e = evals.get(str(said.get("eval") or log.eval.task.rpartition("/")[2]))
            roles = log.eval.model_roles or {}
            grader = said.get("grader") or getattr(roles.get("grader"), "model", None)
            user_model = said.get("user_model") or getattr(roles.get("user"), "model", None)
            name = (said.get("agent") or {}).get("name")
            if not (e and e.id in TASKS and log.status == "success" and isinstance(name, str)):
                continue
            if not (isinstance(user_model, str) if TASKS[e.id].customer else isinstance(grader, str)):
                continue
            result = _result(log, e, grader, name, str(file), user_model)
            # A log's time is to the second, so runs within one second go by when their files were written.
            found.append(((log.eval.created, file.stat().st_mtime_ns), result))
    return [result for _, result in sorted(found, key=lambda pair: pair[0], reverse=True)]


def _read(file: Path) -> EvalLog | None:
    """A log from the folder, or None for one that would take more memory to read than any real one does."""
    from inspect_ai.log import read_eval_log

    with file.open("rb") as f:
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
def ask_agent(ask: Ask, name: str) -> Solver:
    async def solve(state: TaskState, generate: Generate) -> TaskState:
        answer = await ask(state.user_prompt.text)
        state.output = ModelOutput.from_content(model=name, content=answer.text)
        state.output.usage = answer.usage
        state.messages.append(state.output.message)
        return state

    return solve


def _result(
    log: EvalLog, e: Eval, grader: str | None, agent: str, location: str, user_model: str | None = None
) -> Result:
    samples = log.samples or []
    runner = TASKS[e.id]
    errors = [s.error.message for s in samples if s.error]
    if runner.customer:
        failed = {id(s): reason for s in samples if not s.error and (reason := _customer_failed(s))}
        errors += failed.values()
        samples_graded = [s for s in samples if not s.error and id(s) not in failed]
    else:
        samples_graded = [s for s in samples if not s.error]
    grades = Counter(runner.grade(next(iter(s.scores.values())).value) for s in samples_graded if s.scores)
    if runner.customer:
        # The agent is Inspect's model here, and its tokens are counted as any model's are.
        unreported = any(s.store.get(UNREPORTED) for s in samples)
        used = [s.model_usage[log.eval.model].total_tokens for s in samples if log.eval.model in s.model_usage]
        agent_tokens = None if unreported else sum(used)
        grader_tokens = None
        user_usage = log.stats.role_usage.get("user")
        user_tokens = user_usage.total_tokens if user_usage else 0
    else:
        # A task whose grading failed still has the agent's answer, and that used tokens too.
        agent_usage = [s.output.usage for s in samples if s.output.choices]
        agent_tokens = sum(u.total_tokens for u in agent_usage if u) if agent_usage and all(agent_usage) else None
        # Inspect counts only the models it calls itself, which here is the grader.
        grader_tokens = sum(usage.total_tokens for usage in log.stats.model_usage.values())
        user_tokens = None
    return Result(
        eval=e.id,
        agent=agent,
        when=log.eval.created,
        correct=grades["correct"],
        incorrect=grades["incorrect"],
        not_attempted=grades["not_attempted"] if runner.not_attempted else None,
        # A scorer that can't read its grader's reply gives no verdict, and the answer counts as not graded.
        errors=errors + [NO_VERDICT] * grades[None],
        log=location,
        grader=grader,
        grader_tokens=grader_tokens,
        agent_tokens=agent_tokens,
        eval_tasks=e.tasks,
        published_grader=e.published_grader,
        note=e.note,
        user_model=user_model,
        published_user_model=e.published_user_model,
        user_tokens=user_tokens,
    )


def _customer_failed(sample: EvalSample) -> str | None:
    """Why the customer stopped talking, when it was because its model failed.

    The eval's loop carries on past a call that failed, and once its turns run out the agent is scored as if it had
    answered wrong.
    """
    calls = [event for event in sample.events if isinstance(event, ModelEvent) and event.role == "user"]
    if calls and calls[-1].error:
        return f"The customer's model failed: {calls[-1].error}"
    return None
