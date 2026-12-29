"""The rule for an eval that could look adversarial to a model's provider: no part of it runs on a Claude or ChatGPT
subscription, which the provider could suspend for it. The user chooses API keys or this computer before each run."""

import re
from typing import Literal, TypedDict

from pydantic import ConfigDict, with_config

from gg_eval import claude_codex, models
from gg_eval.agents import Agent, ClaudeCodeAgent
from gg_eval.catalog import Eval
from gg_eval.models import Payer

RunOn = Literal["api-key", "local"]
AgentOn = Literal["sign-in", "api-key"]
"""What a Claude Code agent runs on: Claude Code's own sign-in, or the user's ANTHROPIC_API_KEY."""


@with_config(ConfigDict(extra="forbid", strict=True))
class PaidBy(TypedDict, total=False):
    """Who paid for each part of a run, without the parts it didn't have or that gg-eval can't tell."""

    agent: Payer
    grader: Payer
    customer: Payer


class RunOnError(Exception):
    pass


def check_choice(
    e: Eval, agent: Agent, run_on: RunOn | None, agent_on: AgentOn | None, *, agent_checked: bool
) -> AgentOn | None:
    """Fails, before anything else is looked at, unless the user chose what the eval needs. Gives what a Claude Code
    agent runs on."""
    if e.could_look_adversarial is None:
        if run_on or agent_checked:
            raise RunOnError(f"{e.title} can run on a subscription, so leave out --run-on and --agent-checked.")
        return agent_on
    if run_on is None:
        raise RunOnError(
            f"{e.title} could look adversarial, so gg-eval never runs it on a Claude or ChatGPT subscription. "
            f"{e.could_look_adversarial}\n\nAdd --run-on api-key to run it on API keys, or --run-on local to run it on "
            "models on this computer."
        )
    if isinstance(agent, ClaudeCodeAgent):
        if run_on == "local":
            raise RunOnError(
                f"{agent.name} is a Claude Code agent, which can't use a model on this computer. Use --run-on api-key."
            )
        if agent_on == "sign-in":
            raise RunOnError(
                f"{agent.name} can't run {e.title} on Claude Code's own sign-in, which can be a Claude subscription's "
                "and can change while the eval runs. Use --agent-on api-key."
            )
        return "api-key"
    if not agent_checked:
        uses = "no Claude or ChatGPT subscription"
        if run_on == "local":
            uses = "only models on this computer, and none that passes a Claude or ChatGPT subscription on"
        raise RunOnError(
            f"{agent.name} chooses its model in its own code, so gg-eval can't check which. Look for yourself that it "
            f"uses {uses}, then add --agent-checked."
        )
    return agent_on


def check_model(e: Eval, run_on: RunOn | None, part: Literal["grader", "customer", "agent"], name: str) -> None:
    """Fails if this model is, or can be, on what the eval may not run on."""
    if e.could_look_adversarial is None:
        return
    option = {"grader": "--grader", "customer": "--user-model", "agent": "--agent-model"}[part]
    another = f"Choose another with {option}."
    if why := on_a_subscription(name):
        raise RunOnError(
            f"{name} can't be the {part} of {e.title}, which gg-eval never runs on a subscription. {why} {another}"
        )
    if run_on == "local" and models.payer(name) != "local":
        raise RunOnError(f"{name} isn't on this computer, so it can't be the {part} with --run-on local. {another}")


def on_a_subscription(name: str) -> str | None:
    """Why a model is on a Claude or ChatGPT subscription, or could be without gg-eval being able to tell. None if it
    can't be."""
    if own := claude_codex.own_model(name):
        title = claude_codex.CLIS[own[0]].title
        return f"It uses {title}'s own sign-in, which can be a subscription's and can change while the eval runs."
    if models.payer(name) == "plan":
        return "What it would sign in with is, or can be, the token of a Claude subscription."
    provider, _, model = name.partition("/")
    if variable := models.other_address(provider, model):
        return (
            f"{variable} gives it another address than its provider's own, and what answers there can pass questions "
            "on to a subscription."
        )
    if provider in models.OWN_ADDRESS or models.cloud_of(provider, model) or models.loaded_by_inspect(provider):
        return None
    if provider not in SERVED:
        return f"gg-eval doesn't know where {provider} sends its questions, and that can be to a subscription."
    service, _, rest = model.partition("/")
    # The desktop app puts `my-` before the name that the user gave a server.
    parts = [service.removeprefix("my-") if provider in models.SERVICES else service, *rest.split("/")]
    if any(PLAN_MODEL.match(part) for part in parts):
        return (
            "Its name is that of a Claude or ChatGPT model, as in programs that offer a subscription as a server of "
            "models, and gg-eval can't tell what a server passes on."
        )
    return None


SERVED = ("ollama", "openai-api", "openai-api-completions", *models.RUNS_HERE)
"""Where a server that anyone can run answers."""
# At the start of a name. OpenAI has open models too, which are called gpt-oss.
PLAN_MODEL = re.compile(
    r"claude|chatgpt|codex|gpt-(?!oss)|(?:sonnet|opus|haiku)(?![a-z])|o[134](?![a-z0-9])", re.IGNORECASE
)
