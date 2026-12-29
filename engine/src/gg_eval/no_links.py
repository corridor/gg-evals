"""Reads and writes in a trial's folder without going through a link that an agent left there.

The agent can write to some of its folders while its container runs, and what it hands in can be a link too. One that
leads out of the trial's folder would have something of the user's read, or written over. So each folder is opened from
the one it is in, never through a link, which holds even when one is put there meanwhile. Windows has no way to do that,
and there links are looked for first.

It uses the standard library alone, since harbor_agent.py runs it, where Harbor is installed and gg-eval isn't.
"""

import errno
import os
import shutil
import stat
import sys
import tempfile
import uuid
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

TRIES = 10
"""How often what the agent puts in the way is moved aside before this gives up."""


def fresh(trial: Path) -> tempfile.TemporaryDirectory:
    """A folder for a while, which no container has. In the trial's, where the key is taken out of all that is left."""
    return tempfile.TemporaryDirectory(dir=trial, prefix=".gg-eval-", ignore_cleanup_errors=True)


def put_in(trial: Path, folder: Path, made: Path, *, gone: Iterable[str] = (), as_made: bool = False) -> None:
    """Moves everything in `made` to a folder of the trial's, in the place of what has the same name there, and takes
    `gone` away from it. What isn't a folder on the way there, such as a link, makes way for one. With `as_made`, the
    folder gets the permissions of `made`."""
    inside = folder.relative_to(trial).parts
    if ".." in inside:
        raise ValueError(f"{folder} isn't in {trial}.")
    mode = stat.S_IMODE(made.stat().st_mode)
    # A container's folder can be closed to its owner.
    made.chmod(0o700)
    names = sorted(path.name for path in made.iterdir())
    with fresh(trial) as old:
        if sys.platform == "win32":
            _put_in_by_path(trial, inside, made, names, gone, Path(old))
            return
        opened = [os.open(path, os.O_RDONLY | os.O_DIRECTORY) for path in (trial, made, old)]
        try:
            into, source, aside = opened
            for name in inside:
                into = _folder(name, into, aside)
                opened.append(into)
            if as_made:
                os.fchmod(into, 0o700)
            for name in gone:
                _move(name, into, aside, uuid.uuid4().hex)
            for name in names:
                _move_over(name, source, into, aside)
            if as_made:
                os.fchmod(into, mode)
        finally:
            for one in opened:
                os.close(one)


if sys.platform != "win32":

    def _folder(name: str, parent: int, aside: int) -> int:
        for _ in range(TRIES):
            with suppress(FileExistsError):
                os.mkdir(name, dir_fd=parent)
            try:
                return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            except OSError as err:
                if err.errno not in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
                    raise
                _move(name, parent, aside, uuid.uuid4().hex)
        raise OSError(f"Something else is put in the place of {name}.")

    def _move_over(name: str, source: int, target: int, aside: int) -> None:
        for _ in range(TRIES):
            _move(name, target, aside, uuid.uuid4().hex)
            try:
                return _move(name, source, target, name)
            except OSError as err:
                if err.errno not in (errno.EEXIST, errno.ENOTEMPTY, errno.EISDIR, errno.ENOTDIR):
                    raise
        raise OSError(f"Something else is put in the place of {name}.")

    def _move(name: str, source: int, target: int, called: str) -> None:
        """Moves a file, a folder, or a link itself, if it is there."""
        folder, mode = None, 0
        with suppress(OSError):
            folder = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=source)
        try:
            if folder is not None:
                # One that can't be written to can't be moved either.
                mode = stat.S_IMODE(os.fstat(folder).st_mode)
                os.fchmod(folder, mode | 0o700)
            with suppress(FileNotFoundError):
                os.rename(name, called, src_dir_fd=source, dst_dir_fd=target)
            if folder is not None:
                os.fchmod(folder, mode)
        finally:
            if folder is not None:
                os.close(folder)


def _put_in_by_path(
    trial: Path, inside: tuple[str, ...], made: Path, names: list[str], gone: Iterable[str], old: Path
) -> None:
    into = trial
    for name in inside:
        into = into / name
        if os.path.lexists(into) and (into.is_symlink() or into.is_junction() or not into.is_dir()):
            into.rename(old / uuid.uuid4().hex)
        into.mkdir(exist_ok=True)
    for name in [*gone, *names]:
        if os.path.lexists(into / name):
            (into / name).rename(old / uuid.uuid4().hex)
    for name in names:
        (made / name).rename(into / name)


def copy_sessions(logs: Path, to: Path) -> None:
    """Copies the session files of Claude Code that Harbor reads out of the agent's folder."""
    walk = os.fwalk(logs) if hasattr(os, "fwalk") else ((*found, None) for found in os.walk(logs))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    for root, _, files, folder in walk:
        inside = Path(root).relative_to(logs)
        if inside.parts[:2] != ("sessions", "projects"):
            continue
        for name in files:
            path = Path(root, name)
            if not name.endswith(".jsonl") or path.is_symlink():
                continue
            opened = path if folder is None else name
            with suppress(OSError), os.fdopen(os.open(opened, flags, dir_fd=folder), "rb") as f:
                if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    (to / inside).mkdir(parents=True, exist_ok=True)
                    with (to / inside / name).open("wb") as copy:
                        shutil.copyfileobj(f, copy)
