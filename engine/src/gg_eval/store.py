"""Where gg-eval keeps what it writes in a user's repository."""

from contextlib import suppress
from pathlib import Path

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
