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
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gg_eval import claude_codex
from gg_eval.agents import Agent, AgentError, ClaudeCodeAgent, CommandAgent, HttpAgent, home_of
from gg_eval.suggest import cache_folder

CANT_REMEMBER = (
    "gg-eval can't remember your answer for this folder, as the system doesn't say when it was made, so it asks each"
    " time."
)


class Replaced(AgentError):
    """Another folder is where the agreed one was."""


class NotAgreed(Exception):
    """`own` is whether the agent's command or address is still to be agreed to, and `folder` whether its folder is."""

    def __init__(self, agent: Agent, at: "_Folders", *, own: bool, folder: bool) -> None:
        self.shown = (_shown(agent, at) if own else {}) | ({"code_from": str(at.repo)} if folder else {})
        """What a person has to see before they agree, and what says that they agreed to exactly that."""
        if folder and at.outside:
            self.shown["also_from"] = str(at.outside)
        if not at.lasting and (folder or isinstance(agent, CommandAgent)):
            self.shown["remembered"] = False
        self.shown["agree"] = _asked(_own(agent, at) if own else None, at.code if folder else None)
        folders = [at.repo, *([at.outside] if at.outside else [])]
        runs = f"runs code from {' and '.join(_plain(each.name or str(each)) for each in folders)} on this computer"
        paths = "\n".join(f"  {_plain(str(each))}" for each in folders)
        lasts = "gg-eval asks once for each folder." if at.lasting else CANT_REMEMBER
        if not own:
            self.question = f"Running this agent {runs}.\n\n{paths}\n\n{lasts} "
            # The option is for the folder of --repo alone.
            option = f"--agree {self.shown['agree']}" if at.outside else "--agree-folder."
            super().__init__(f"{self.question}If you agree, add {option}")
            return
        if isinstance(agent, CommandAgent):
            self.question = (
                f"{agent.name} starts a command that you haven't agreed to in this repository. For each question, it"
                f" would run in the folder {_ascii(self.shown['folder'])}:\n\n  {_ascii(shlex.join(agent.command))}\n\n"
            )
            if folder:
                self.question += (
                    f"Running this agent {runs}, which you agree to for the folder's other agents too:\n\n{paths}\n\n"
                )
            if not at.lasting:
                self.question += f"{CANT_REMEMBER} "
        else:
            assert isinstance(agent, HttpAgent)
            where = "on this computer" if agent.is_here else "which isn't on this computer"
            sent = f", and your {' and '.join(agent.variables)} with each" if agent.variables else ""
            self.question = (
                f"{agent.name} answers at {agent.address}, {where}. Your questions, and those of evals, would be sent"
                f" there{sent}. "
            )
        super().__init__(f"{self.question}If you agree, add --agree {self.shown['agree']}")


class _Folders:
    """The folders that an agent's code is in, as they are now."""

    def __init__(self, agent: Agent, repo: Path, home: Path | None) -> None:
        """`home` is what `runs_in` gave for a command. Fails if the agent's folder isn't there: it could be made
        after the question, which wouldn't have named it."""
        runs_there = not isinstance(agent, HttpAgent | ClaudeCodeAgent)
        # A command starts there whatever its link leads to since.
        self._given = repo, home or (home_of(agent, repo) if runs_there else repo)
        self.repo, self.home = self._real()
        # A command can't be set to run outside.
        self.outside = None if self.home.is_relative_to(self.repo) else self.home
        self.which = self._which()
        self.lasting = all(made is not None for *_, made in self.which)
        """Whether the system says enough of them to tell them from others that take their place later."""
        self.code = _code(["folder", *self.which])

    def _real(self) -> tuple[Path, Path]:
        repo, home = self._given
        return repo.resolve(), home.resolve()

    def _which(self) -> list[list[str | int | None]]:
        return [_which(self.repo), *([_which(self.outside)] if self.outside else [])]

    def check(self) -> None:
        """Fails if an agent would be started in other folders by now."""
        with suppress(OSError, RuntimeError):
            if self._real() == (self.repo, self.home) and self._which() == self.which:
                return
        [name, path] = [_plain(said) for said in (self.repo.name or str(self.repo), str(self.repo))]
        raise Replaced(
            f"{name} isn't the folder that you agreed to any more, or its agent's folder leads elsewhere now, so"
            f" gg-eval didn't start the agent there:\n\n  {path}\n\nStart again to be asked about what is there now."
        )


@dataclass(frozen=True)
class Agreed:
    home: Path | None
    """Where to start a command."""
    still: Callable[[], None]
    """To call right before each start. Fails if another folder has taken the place of the one that was agreed to."""


def check(agent: Agent, repo: Path, agree: str | None, *, agree_folder: bool = False) -> Agreed:
    """Fails unless the user agreed to what this agent does, now or before. `agree` is from NotAgreed, and is only for
    what was shown then: gg-eval.yaml can have changed since. `agree_folder` is for the code in `repo`, whatever it is,
    and never for a command, an address, or a folder that a link leads out to."""
    home = agent.runs_in(repo) if isinstance(agent, CommandAgent) else None
    at = _Folders(agent, repo, home)
    if agree_folder:
        _keep(_folder(at), at)
    own = _own(agent, at) if isinstance(agent, CommandAgent | HttpAgent) else None
    # An address has nothing to do with the folder.
    own_is_for = at if isinstance(agent, CommandAgent) else None
    # A command is asked about with its folder, or alone when that was agreed to.
    could = [[own, at.code], [own]] if own else [[at.code]]
    now = next((these for these in could if _asked(own, at.code if at.code in these else None) == agree), [])
    for one in now:
        _keep(one, own_is_for if one == own else at)
    if at.code in now:
        _keep(_folder(at), at)
    ask_folder = not ((agree_folder and not at.outside) or at.code in now or folder_agreed(at))
    if own is None:
        if not _runs_code(agent):
            if agree is not None and not now:
                raise AgentError(f"{agent.name} needs no agreement here. Leave out --agree.")
        elif ask_folder or (agree is not None and not now):
            raise NotAgreed(agent, at, own=False, folder=True)
        return Agreed(home, at.check)
    # A server on this computer can be anything that listens there, so a key isn't sent to one unasked either.
    needed = isinstance(agent, CommandAgent) or (
        isinstance(agent, HttpAgent) and (not agent.is_here or bool(agent.variables))
    )
    if own not in now and (agree is not None or (needed and not _kept(own, own_is_for))):
        # A command says what it runs, so it needs no second yes for the folder. When it asks, it asks for both.
        raise NotAgreed(agent, at, own=True, folder=isinstance(agent, CommandAgent) and ask_folder)
    return Agreed(home, at.check)


def keep(agent: CommandAgent | HttpAgent, repo: Path, home: Path | None) -> None:
    """Remembers it. `home` is what `runs_in` gave for a command."""
    at = _Folders(agent, repo, home)
    _keep(_own(agent, at), at if isinstance(agent, CommandAgent) else None)


def folder_agreed(at: _Folders) -> bool:
    return _kept(at.code, at)


def _runs_code(agent: Agent) -> bool:
    """Whether it runs code that is in the folder. Claude Code can run the scripts of its skills, and what CLAUDE.md
    says to, where it can run commands at all."""
    return not isinstance(agent, ClaudeCodeAgent) or claude_codex.agents_can_run_commands()


def _shown(agent: Agent, at: _Folders) -> dict[str, Any]:
    if isinstance(agent, CommandAgent):
        return {"command": agent.command, "folder": at.home.relative_to(at.repo).as_posix()}
    assert isinstance(agent, HttpAgent)
    return {"address": agent.address, "variables": agent.variables}


def _asked(own: str | None, folder: str | None) -> str | None:
    """What says that a person agreed to one question."""
    return _code([own, folder]) if own else folder


def _own(agent: Agent, at: _Folders) -> str:
    # The same command is another program in another repository. An address is the same from each.
    return _code([_shown(agent, at), at.which[0] if isinstance(agent, CommandAgent) else None])


def _folder(at: _Folders) -> str:
    """The repository's own, without what a link leads out to."""
    return _code(["folder", at.which[0]])


def _which(folder: Path) -> list[str | int | None]:
    """What tells a folder from any other, one that has taken its place since too. One inside it, or a git worktree of
    it, is another: what is in there can be someone else's."""
    real = folder.resolve()
    found = real.stat()
    return [str(real), found.st_dev, found.st_ino, _made(real, found)]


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


def _is_there(one: str) -> bool:
    # What can't be read says nothing, and Python before 3.14 raises for it.
    with suppress(OSError):
        return _place(one).is_file()
    return False


def _kept(one: str, at: _Folders | None) -> bool:
    return (at is None or at.lasting) and _is_there(one)


def _keep(one: str, at: _Folders | None) -> None:
    """`at` is what it is only for, if anything. Not kept where another folder could pass for that one later."""
    if at and not at.lasting:
        return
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
