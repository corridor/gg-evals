"""Stops a run whose first tasks all failed with the same error in how the agent is set up, such as a missing API key.

A run that goes on is as it would have been: the same tasks, in the same order, run and graded the same way.
"""

import math
from collections.abc import Callable

import anyio
from inspect_ai.util import EarlyStop

from gg_eval.agents import AgentError
from gg_eval.failures import why

TASKS_AT_ONCE = 4
"""The tasks that a run has going at once, and so how many have to fail before the rest aren't started."""
HOLD_S = 60
"""How long the next task may wait to hear how the first ones end. One can end without its agent being asked."""


class FirstTasks:
    """What Inspect asks before it starts each task, as its EarlyStopping."""

    def __init__(self, agent: str) -> None:
        self.agent = agent
        self.first: set[tuple[str | int, int]] = set()
        """The tasks that decide it, each by its id and epoch. What is said of any other doesn't count."""
        self.failed: dict[tuple[str | int, int], str] = {}
        """What is wrong with the agent's setup, by the task that it ended."""
        # Of what is said here, at most one of these is ever set, and it stays: Inspect has started the rest by then, or
        # left them out.
        self.stopped = False
        self.replaced: AgentError | None = None
        """What stopped it when another folder has taken the place of the one that the user agreed to run code from."""
        self.goes_on = False
        """Whether the agent has answered, or failed in another way or for another reason, or wasn't heard in time."""
        self.heard = anyio.Event()

    def tell(self, task: tuple[str | int, int], error: str | None) -> None:
        """`error` is None once the agent has answered anything. Only the first that is said of a task counts."""
        if self.stopped or self.goes_on or task not in self.first or task in self.failed:
            return
        failure = why(error, self.agent) if error else None
        if failure and failure.setup and {*self.failed.values()} <= {failure.reason}:
            self.failed[task] = failure.reason
            self.stopped = len(self.failed) == TASKS_AT_ONCE
        else:
            self.goes_on = True
        self.heard.set()
        self.heard = anyio.Event()

    def stop_if(self, still: Callable[[], None]) -> Callable[[], None]:
        """`still`, which also stops the run when it fails."""

        def checked() -> None:
            try:
                still()
            except AgentError as err:
                self.replaced, self.stopped = err, True
                self.heard.set()
                raise

        return checked

    async def start_task(self, task: object, samples: object, epochs: int) -> str:
        return "gg-eval"

    async def schedule_sample(self, id: str | int, epoch: int) -> EarlyStop | None:
        with anyio.move_on_after(HOLD_S if self.failed else math.inf) as waited:
            while not (self.stopped or self.goes_on) and 0 < len(self.failed) < len(self.first):
                await self.heard.wait()
        if self.stopped:
            reason = str(self.replaced) if self.replaced else next(iter(self.failed.values()))
            return EarlyStop(id=id, epoch=epoch, reason=reason)
        if waited.cancelled_caught:
            self.goes_on = True
            self.heard.set()
        if len(self.first) < TASKS_AT_ONCE:
            self.first.add((id, epoch))
        return None

    async def complete_sample(self, id: str | int, epoch: int, scores: object) -> None:
        pass

    async def complete_task(self) -> dict:
        return {}
