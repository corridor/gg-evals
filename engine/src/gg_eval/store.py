"""Where gg-eval keeps what it writes: in a user's repository, and in the user's own cache folder."""

import os
import stat
import sys
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

FOLDER = ".gg-eval"


class StoreError(Exception):
    pass


def folder(repo: Path, name: str) -> Path:
    """A folder for logs and the like, which hold an eval's questions or what a model said about the user's code.

    Git is told to leave it out, so that none of it ends up in the user's commits.
    """
    top = repo / FOLDER
    for part in (top, top / name):
        # A repository from someone else could have a link here, to have gg-eval write somewhere else.
        if part.is_symlink() or (part.exists() and not part.is_dir()):
            raise StoreError(
                f"{part.relative_to(repo).as_posix()} isn't a folder, so gg-eval can't keep anything there."
            )
        try:
            part.mkdir(exist_ok=True)
            # In each of them, since the user may have written the first one's .gitignore themselves.
            with suppress(FileExistsError), (part / ".gitignore").open("x", encoding="utf-8") as f:
                f.write("*\n")
        except OSError as err:
            raise StoreError(f"gg-eval can't write to {part.relative_to(repo).as_posix()}: {err.strerror}.") from None
    return top / name


def open_file(file: Path) -> BinaryIO:
    """A file, opened to read, that is the one that was there when it was looked at, and not a link.

    A repository can come from anyone, and a file checked first and opened after could be swapped for a link in
    between, to have gg-eval read something else. Raises OSError for a link, or for anything but a file.
    """
    seen = file.lstat()
    if not stat.S_ISREG(seen.st_mode):
        raise OSError(f"{file.name} isn't a file.")
    # O_NOFOLLOW, where there is one, turns down a link put there since. Windows has none, and the file it opened
    # is checked to be the one that was looked at.
    fd = os.open(file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (seen.st_dev, seen.st_ino):
            raise OSError(f"{file.name} changed as it was opened.")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def cache_folder(name: str) -> Path:
    """A folder in the user's own cache, for what can be made again, outside any repository."""
    if given := os.environ.get("XDG_CACHE_HOME"):
        base = Path(given)
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path.home() / ".cache"
    return base / "gg-eval" / name
