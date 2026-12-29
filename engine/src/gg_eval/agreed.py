"""The addresses on other computers that the user agreed to have evals' questions sent to, and with which keys. Kept in
the user's own folder and not in the repository, where someone else could have put one."""

import hashlib
import json
from contextlib import suppress
from pathlib import Path

from gg_eval.agents import HttpAgent
from gg_eval.suggest import cache_folder


class NotAgreed(Exception):
    def __init__(self, agent: HttpAgent) -> None:
        self.address, self.variables = agent.address, agent.variables
        sent = f", and your {' and '.join(self.variables)} with each" if self.variables else ""
        super().__init__(
            f"{agent.name} answers at {self.address}, which isn't on this computer. The eval's questions would be sent"
            f" there{sent}. If you agree, add --send-to {self.address}"
        )


def check(agent: HttpAgent, send_to: str | None) -> None:
    """Fails unless the user agreed to this address with these keys, now or before."""
    if agent.is_here:
        return
    if send_to == agent.address:
        keep(agent)
    elif send_to is not None or not _place(agent).is_file():
        raise NotAgreed(agent)


def keep(agent: HttpAgent) -> None:
    # It only saves asking again, so it doesn't matter if it can't be kept.
    with suppress(OSError):
        _place(agent).parent.mkdir(parents=True, exist_ok=True)
        _place(agent).touch()


def _place(agent: HttpAgent) -> Path:
    # Another path can be someone else's, as at a shared gateway.
    said = json.dumps([agent.address, agent.variables])
    return cache_folder("agreed") / hashlib.sha256(said.encode()).hexdigest()
