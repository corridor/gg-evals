"""Stops a run whose first tasks all failed with the same error in how the agent is set up, such as a missing API key.

A run that goes on is as it would have been: the same tasks, in the same order, run and graded the same way.
"""

import math

import anyio
from inspect_ai.util import EarlyStop

from gg_eval.failures import why

TASKS_AT_ONCE = 4
"""The tasks that a run has going at once, and so how many have to fail before the rest aren't started."""
HOLD_S = 60
"""How long the next task may wait to hear how the first ones end. One can end without its agent being asked."""


class FirstTasks:
    """What Inspect asks before it starts each task, as its EarlyStopping."""

    def __init__(self, agent: str) -> None:
        self.agent = agent
        self.started = 0
        self.failed: dict[object, str] = {}
        """What is wrong with the agent's setup, by the task that it ended."""
        self.fine = False
        """Whether the agent has answered, or failed in another way or for another reason."""
        self.heard = anyio.Event()

    def tell(self, task: object, error: str | None) -> None:
        """`error` is None once the agent has answered anything. Only the first that is said of a task counts."""
        if self.fine or task in self.failed:
            return
        failure = why(error, self.agent) if error else None
        if failure and failure.setup and {*self.failed.values()} <= {failure.reason}:
            self.failed[task] = failure.reason
        else:
            self.fine = True
        self.heard.set()
        self.heard = anyio.Event()

    @property
    def stopped(self) -> bool:
        return not self.fine and len(self.failed) >= TASKS_AT_ONCE

    async def start_task(self, task: object, samples: object, epochs: int) -> str:
        return "gg-eval"

    async def schedule_sample(self, id: str | int, epoch: int) -> EarlyStop | None:
        with anyio.move_on_after(HOLD_S if self.failed else math.inf):
            while not self.fine and 0 < len(self.failed) < min(TASKS_AT_ONCE, self.started):
                await self.heard.wait()
        if self.stopped:
            return EarlyStop(id=id, epoch=epoch, reason=next(iter(self.failed.values())))
        self.started += 1
        return None

    async def complete_sample(self, id: str | int, epoch: int, scores: object) -> None:
        pass

    async def complete_task(self) -> dict:
        return {}
