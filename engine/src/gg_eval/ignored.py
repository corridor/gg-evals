"""What a repository's own ignore files leave out: data, builds and environments that aren't its code.

They are read here, without git: a repository can come from anyone, and its config can name programs for git to run.
"""

import os
import re
import stat
import warnings
from pathlib import Path

from pathspec.patterns.gitignore.spec import GitIgnoreSpecPattern

# Longer than any list of patterns that someone wrote.
LONGEST_RULES = 1_000_000
LONGEST_PATTERN = 1_000

# The `*`s in a pattern, a whole `**` as one. Each more makes a name that nearly fits take pathspec about 50 times as
# long: with 4 of them it's 0.1 seconds for a name of 250 characters, and with 6 over 20.
MOST_STARS = 4

Rules = list[tuple[Path, list[tuple[bool, GitIgnoreSpecPattern]]]]
"""Each folder with patterns, and its patterns, each with whether it's only for folders. The first that fits decides."""


def rules_above(repo: Path) -> Rules | None:
    """The rules a folder is under from the repository it's part of, or None if it isn't in one.

    None too when that repository ignores the folder: it was chosen all the same.
    """
    inside = [repo]
    while not _is_top(inside[-1]):
        if inside[-1] == inside[-1].parent:
            return None
        inside.append(inside[-1].parent)
    rules: Rules | None = None
    for folder, within in zip(inside[:0:-1], inside[-2::-1], strict=True):
        rules = rules_in(folder, rules)
        if ignores(rules, within, True):
            return None
    return rules


def rules_in(folder: Path, above: Rules | None) -> Rules | None:
    """The rules for what is in a folder, given those above it. A repository inside another has only its own."""
    if _is_top(folder):
        above = _read(folder, ".git", "info", "exclude")
    return None if above is None else _read(folder, ".gitignore") + above


def ignores(rules: Rules | None, path: Path, is_folder: bool) -> bool:
    """Whether a file or folder is left out, given that the folders it's in aren't."""
    for folder, patterns in rules or []:
        name = path.relative_to(folder).as_posix()
        for only_folders, pattern in patterns:
            if (is_folder or not only_folders) and (fits := pattern.match_file(name)):
                # pathspec marks a match that is only of a folder that the path is in.
                if not fits.match.groupdict().get("ps_d"):
                    return bool(pattern.include)
    return False


def _is_top(folder: Path) -> bool:
    return os.path.lexists(folder / ".git")


def _read(folder: Path, *names: str) -> Rules:
    """The patterns in a file, the last first. None when it can't be read, or is reached by a link."""
    path, patterns = folder, []
    try:
        for path in (folder.joinpath(*names[: n + 1]) for n in range(len(names))):
            if path.is_symlink() or path.is_junction():
                return []
        # Reading something else, such as a pipe, could wait forever.
        if not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > LONGEST_RULES:
            return []
        lines = path.read_bytes().decode("utf-8-sig", "surrogateescape").split("\n")
    except (OSError, ValueError):
        return []
    for line in reversed(lines):
        # Without its slash at the end, which pathspec would take to mean what is in the folder.
        bare = line.rstrip("\r").rstrip(" ")
        only_folders = bare.endswith("/")
        if len(bare) > LONGEST_PATTERN or re.sub(r"(^!?|/)\*\*(?=/|$)", r"\1*", bare).count("*") > MOST_STARS:
            continue
        try:
            with warnings.catch_warnings(action="ignore"):
                pattern = GitIgnoreSpecPattern(bare[:-1] if only_folders else line.rstrip("\r"))
        except Exception:
            # Git passes over a line that isn't a pattern, too.
            continue
        if pattern.include is not None:
            patterns.append((only_folders, pattern))
    return [(folder, patterns)]
