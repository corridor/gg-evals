"""Tells when the server of a model on this computer has stopped.

Inspect asks a server that it can't reach again and again without end, with up to half an hour in between, so a run
would wait for one that is gone and say nothing.
"""

import socket
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any, NoReturn
from urllib.parse import urlsplit

import anyio
import anyio.to_thread
from inspect_ai.model import Model, ModelOutput

from gg_eval import models

GONE_AFTER_S = 30
"""How long a server can refuse to be reached, as while it starts again. One that is slow, or that loads a model,
doesn't refuse."""


class Watched(Model):
    """A model on this computer. `gone` is given its server's host and port once that has stopped, and raises. It is
    also called once `over` is set, which ends every question that is waiting, as when another found that out."""

    def __init__(self, asked: Model, gone: Callable[[str], NoReturn], over: anyio.Event) -> None:
        super().__init__(asked.api, asked.config, asked.model_args)
        self.gone, self.over = gone, over
        self.url = address_of(asked)
        self.failures = 0

    def should_retry(self, ex: BaseException) -> bool:
        """What Inspect asks each time that the model didn't answer."""
        self.failures += 1
        return super().should_retry(ex)

    async def generate(self, *args: Any, **kwargs: Any) -> ModelOutput:
        said: ModelOutput | None = None
        failed: Exception | None = None
        gone = False

        async def watch() -> None:
            nonlocal gone
            await self._until_gone()
            gone = True
            both.cancel_scope.cancel()

        async with anyio.create_task_group() as both:
            both.start_soon(watch)
            # Kept, as a task group would put it in another.
            try:
                said = await super().generate(*args, **kwargs)
            except Exception as err:
                failed = err
            both.cancel_scope.cancel()
        if said is not None:
            return said
        if gone or failed is None:
            self.gone(models.where(self.url))
        raise failed

    async def _until_gone(self) -> None:
        # Only once a question has failed: each look waits in line at a server that takes one at a time, and a full line
        # can refuse.
        seen, since = self.failures, None
        while True:
            with anyio.move_on_after(GONE_AFTER_S / 10):
                await self.over.wait()
                return
            if since is None and self.failures == seen:
                continue
            seen = self.failures
            if not await anyio.to_thread.run_sync(_refuses, self.url, abandon_on_cancel=True):
                since = None
            elif time.monotonic() - (since := since or time.monotonic()) >= GONE_AFTER_S:
                return


def is_here(model: Model) -> bool:
    return models.is_here(address_of(model))


def address_of(model: Model) -> str:
    """Where it is asked, which its library can have from a variable of its own."""
    with suppress(Exception):
        return model.api._client_endpoint() or ""
    return model.api.base_url or ""


def _refuses(url: str) -> bool:
    at = urlsplit(url)
    try:
        socket.create_connection((at.hostname, at.port or (443 if at.scheme == "https" else 80)), timeout=5).close()
    except ConnectionRefusedError:
        return True
    except OSError:
        pass
    return False
