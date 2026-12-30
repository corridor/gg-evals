"""What the user agreed to have evals do: start a command, or send their questions, and with which keys, to an
address. Kept in the user's own folder and not in the repository, where someone else could have put it."""

import hashlib
import json
import shlex
from contextlib import suppress
from pathlib import Path
from typing import Any

from gg_eval.agents import CommandAgent, HttpAgent
from gg_eval.suggest import cache_folder


class NotAgreed(Exception):
    def __init__(self, agent: CommandAgent | HttpAgent, repo: Path) -> None:
        self.shown = _shown(agent, repo) | {"agree": _agreement(agent, repo)}
        """What a person has to see before they agree, and what says that they agreed to exactly that."""
        if isinstance(agent, CommandAgent):
            what = (
                f"{agent.name} starts a command that you haven't agreed to in this repository. For each question, it"
                f" would run in the folder {_plain(self.shown['folder'])}:\n\n  {_plain(shlex.join(agent.command))}\n\n"
            )
        else:
            where = "on this computer" if agent.is_here else "which isn't on this computer"
            sent = f", and your {' and '.join(agent.variables)} with each" if agent.variables else ""
            what = f"{agent.name} answers at {agent.address}, {where}. The eval's questions would be sent there{sent}. "
        super().__init__(f"{what}If you agree, add --agree {self.shown['agree']}")


def check(agent: CommandAgent | HttpAgent, repo: Path, agree: str | None) -> None:
    """Fails unless the user agreed to what this agent does, now or before. `agree` is from NotAgreed, and is only for
    what was shown then: gg-eval.yaml can have changed since."""
    # A server on this computer can be anything that listens there, so a key isn't sent to one unasked either.
    needed = isinstance(agent, CommandAgent) or not agent.is_here or agent.variables
    if agree == _agreement(agent, repo):
        keep(agent, repo)
    elif agree is not None or (needed and not _place(agent, repo).is_file()):
        raise NotAgreed(agent, repo)


def keep(agent: CommandAgent | HttpAgent, repo: Path) -> None:
    # It only saves asking again, so it doesn't matter if it can't be kept.
    with suppress(OSError):
        _place(agent, repo).parent.mkdir(parents=True, exist_ok=True)
        _place(agent, repo).touch()


def _shown(agent: CommandAgent | HttpAgent, repo: Path) -> dict[str, Any]:
    if isinstance(agent, CommandAgent):
        # Where a link leads, and not only its name.
        folder = agent.runs_in(repo).relative_to(repo.resolve())
        return {"command": agent.command, "folder": folder.as_posix()}
    return {"address": agent.address, "variables": agent.variables}


def _agreement(agent: CommandAgent | HttpAgent, repo: Path) -> str:
    # The same command is another program in another repository. An address is the same from each.
    where = str(repo.resolve()) if isinstance(agent, CommandAgent) else None
    return hashlib.sha256(json.dumps([_shown(agent, repo), where]).encode()).hexdigest()[:32]


def _place(agent: CommandAgent | HttpAgent, repo: Path) -> Path:
    return cache_folder("agreed") / _agreement(agent, repo)


def _plain(text: str) -> str:
    """With any character written out that could look like another, or like nothing."""
    return "".join(c if " " <= c <= "~" else c.encode("unicode_escape").decode() for c in text)
