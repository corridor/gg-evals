"""What the user agreed to have evals and `gg-eval try` do: run the code of a folder, start a command, or send
questions, and with which keys, to an address. Kept in the user's own folder and not in the repository, where someone
else could have put it."""

import ctypes
import hashlib
import json
import os
import shlex
import struct
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

from gg_eval import claude_codex
from gg_eval.agents import Agent, ClaudeCodeAgent, CommandAgent, HttpAgent
from gg_eval.suggest import cache_folder


class NotAgreed(Exception):
    """`own` is whether the agent's command or address is still to be agreed to, and `folder` whether its folder is."""

    def __init__(self, agent: Agent, repo: Path, home: Path | None, *, own: bool, folder: bool) -> None:
        real = str(repo.resolve())
        self.shown = (_shown(agent, repo, home) if own else {}) | ({"code_from": real} if folder else {})
        """What a person has to see before they agree, and what says that they agreed to exactly that."""
        self.shown["agree"] = _asked(agent, _own(agent, repo, home) if own else None, _folder(repo) if folder else None)
        runs = f"runs code from {_plain(repo.resolve().name or real)} on this computer"
        if not own:
            self.question = f"Running this agent {runs}.\n\n  {_plain(real)}\n\ngg-eval asks once for each folder. "
            super().__init__(f"{self.question}If you agree, add --agree-folder.")
            return
        if isinstance(agent, CommandAgent):
            self.question = (
                f"{agent.name} starts a command that you haven't agreed to in this repository. For each question, it"
                f" would run in the folder {_ascii(self.shown['folder'])}:\n\n  {_ascii(shlex.join(agent.command))}\n\n"
            )
            if folder:
                self.question += (
                    f"Running this agent {runs}, which you agree to for the folder's other agents too:\n\n"
                    f"  {_plain(real)}\n\n"
                )
        else:
            assert isinstance(agent, HttpAgent)
            where = "on this computer" if agent.is_here else "which isn't on this computer"
            sent = f", and your {' and '.join(agent.variables)} with each" if agent.variables else ""
            self.question = (
                f"{agent.name} answers at {agent.address}, {where}. Your questions, and those of evals, would be sent"
                f" there{sent}. "
            )
        super().__init__(f"{self.question}If you agree, add --agree {self.shown['agree']}")


def check(agent: Agent, repo: Path, agree: str | None, *, agree_folder: bool = False) -> Path | None:
    """The folder to start a command in, which is the one that was agreed to. Fails unless the user agreed to what this
    agent does, now or before. `agree` is from NotAgreed, and is only for what was shown then: gg-eval.yaml can have
    changed since. `agree_folder` is for the folder's code, whatever it is, and never for a command or an address."""
    home = agent.runs_in(repo) if isinstance(agent, CommandAgent) else None
    folder = _folder(repo)
    if agree_folder:
        _keep(folder)
    own = _own(agent, repo, home) if isinstance(agent, CommandAgent | HttpAgent) else None
    # A command is asked about with its folder, or alone when that was agreed to.
    could = [[own, folder], [own]] if own else [[folder]]
    now = next((these for these in could if _asked(agent, own, folder if folder in these else None) == agree), [])
    for one in now:
        _keep(one)
    ask_folder = not (agree_folder or folder in now or folder_agreed(repo))
    if own is None:
        if _runs_code(agent) and (ask_folder or (agree is not None and not now)):
            raise NotAgreed(agent, repo, home, own=False, folder=True)
        return home
    # A server on this computer can be anything that listens there, so a key isn't sent to one unasked either.
    needed = isinstance(agent, CommandAgent) or (
        isinstance(agent, HttpAgent) and (not agent.is_here or bool(agent.variables))
    )
    if own not in now and (agree is not None or (needed and not _place(own).is_file())):
        # A command says what it runs, so it needs no second yes for the folder. When it asks, it asks for both.
        raise NotAgreed(agent, repo, home, own=True, folder=isinstance(agent, CommandAgent) and ask_folder)
    return home


def asks(agent: Agent, repo: Path) -> NotAgreed | None:
    """What a run would stop for. Starts nothing, and remembers nothing."""
    try:
        check(agent, repo, None)
    except NotAgreed as err:
        return err


def keep(agent: CommandAgent | HttpAgent, repo: Path, home: Path | None) -> None:
    """Remembers it. `home` is what `runs_in` gave for a command."""
    _keep(_own(agent, repo, home))


def folder_agreed(repo: Path) -> bool:
    return _place(_folder(repo)).is_file()


def _runs_code(agent: Agent) -> bool:
    """Whether it runs code that is in the folder. Claude Code can run the scripts of its skills, and what CLAUDE.md
    says to, where it can run commands at all."""
    return not isinstance(agent, ClaudeCodeAgent) or claude_codex.agents_can_run_commands()


def _shown(agent: Agent, repo: Path, home: Path | None) -> dict[str, Any]:
    if isinstance(agent, CommandAgent):
        assert home
        return {"command": agent.command, "folder": home.relative_to(repo.resolve()).as_posix()}
    assert isinstance(agent, HttpAgent)
    return {"address": agent.address, "variables": agent.variables}


def _asked(agent: Agent, own: str | None, folder: str | None) -> str:
    """What says that a person agreed to one question. A yes to the folder is kept for all of its agents, but the answer
    is only to the question about this one, so it's asked again when gg-eval.yaml has another under the name by then."""
    if own:
        return _code([own, folder])
    # Not the model, which a run can choose.
    return _code([folder, agent.model_dump(mode="json", exclude={"model", "about"})])


def _own(agent: Agent, repo: Path, home: Path | None) -> str:
    # The same command is another program in another repository. An address is the same from each.
    where = _which(repo) if isinstance(agent, CommandAgent) else None
    return _code([_shown(agent, repo, home), where])


def _folder(repo: Path) -> str:
    return _code(["folder", _which(repo)])


def _which(folder: Path) -> list[str | int | None]:
    """What tells a folder from any other, one that has taken its place since too. One inside it, or a git worktree of
    it, is another: what is in there can be someone else's."""
    real = folder.resolve()
    found = real.stat()
    return [str(real), found.st_ino, _made(real, found)]


def _made(folder: Path, found: os.stat_result) -> str | None:
    """When the folder was made, if the system says."""
    if sys.platform != "linux":
        made = getattr(found, "st_birthtime", None)
        return None if made is None else str(made)
    # Python doesn't say it there before 3.15, and a new folder often gets the number of one that was just removed.
    with suppress(OSError, AttributeError):
        told = ctypes.create_string_buffer(256)
        at_cwd, birth_time = -100, 0x800
        if ctypes.CDLL(None).statx(at_cwd, os.fsencode(folder), 0, birth_time, told) == 0:
            [has] = struct.unpack_from("I", told, 0)
            seconds, rest = struct.unpack_from("qI", told, 80)
            return f"{seconds}.{rest}" if has & birth_time else None
    return None


def _code(of: list[Any]) -> str:
    return hashlib.sha256(json.dumps(of).encode()).hexdigest()[:32]


def _place(one: str) -> Path:
    return cache_folder("agreed") / one


def _keep(one: str) -> None:
    # It only saves asking again, so it doesn't matter if it can't be kept.
    with suppress(OSError):
        _place(one).parent.mkdir(parents=True, exist_ok=True)
        _place(one).touch()


def _ascii(text: str) -> str:
    """With any character written out that could look like another, or like nothing."""
    return "".join(c if " " <= c <= "~" else c.encode("unicode_escape").decode() for c in text)


def _plain(path: str) -> str:
    """With any character written out that doesn't show. The rest can be the person's own language."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in path)
