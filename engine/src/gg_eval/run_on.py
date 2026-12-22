"""The rule for an eval that could look adversarial to a model's provider: no part of it runs on a Claude or ChatGPT
subscription, which the provider could suspend for it. The user chooses API keys or this computer before each run."""

from typing import Literal, TypedDict

from pydantic import ConfigDict, with_config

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
    e: Eval, agent: Agent, run_on: RunOn | None, agent_on: AgentOn | None, *, agent_not_on_subscription: bool
) -> AgentOn | None:
    """Fails, before anything else is looked at, unless the user chose what the eval needs. Gives what a Claude Code
    agent runs on."""
    if e.could_look_adversarial is None:
        if run_on or agent_not_on_subscription:
            raise RunOnError(
                f"{e.title} can run on a subscription, so leave out --run-on and --agent-not-on-subscription."
            )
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
        return agent_on or "api-key"
    if not agent_not_on_subscription:
        raise RunOnError(
            f"{agent.name} chooses its model in its own code, so gg-eval can't check that it isn't on a Claude or "
            "ChatGPT subscription. Look for yourself, then add --agent-not-on-subscription."
        )
    return agent_on


def check_payers(e: Eval, run_on: RunOn | None, paid_by: PaidBy) -> None:
    """Fails if a part of the run would be paid for by what the eval may not run on."""
    if e.could_look_adversarial is None:
        return
    for part, instead in _INSTEAD.items():
        payer = paid_by.get(part)
        if payer == "plan":
            raise RunOnError(
                f"The {part}'s model is, or can be, on a Claude or ChatGPT subscription, which gg-eval never runs "
                f"{e.title} on. {instead}"
            )
        if run_on == "local" and payer not in (None, "local"):
            raise RunOnError(f"The {part}'s model isn't on this computer, so it can't be used with --run-on local.")


_INSTEAD = {
    "agent": "Use --agent-on api-key.",
    "grader": "Choose another with --grader.",
    "customer": "Choose another with --user-model.",
}
