"""Takes the API key out of the files in a Harbor job's folder, which Harbor's own clean-up after each task misses some
of: job.log, and every file when Harbor is stopped before it gets that far.

It uses the standard library alone, since harbor_agent.py runs it too, where Harbor is installed and gg-eval isn't.
"""

import os
import stat
import tempfile
from contextlib import suppress
from pathlib import Path

SHOWN = b"[ANTHROPIC_API_KEY]"
# Harbor's own files are far smaller. A folder that holds more is left as it is, and said to be.
MOST_BYTES = 50_000_000
MOST_FILES = 100_000


def hide_key(folder: Path, key: str) -> list[Path]:
    """Replaces the key in the folder's text files, and returns the files it may still be in.

    Those are files too large to read, ones that aren't text, ones that couldn't be read or written, folders that
    couldn't be read, and any past the first MOST_FILES. One that can't be changed doesn't stop the rest. No link is
    followed.
    """
    secret = key.strip().encode()
    if len(secret) < 8:
        # Short enough to turn up by chance, and too short to be a key.
        return []
    left: list[Path] = []
    seen = 0

    def unread(error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            left.append(Path(error.filename or folder))

    for root, _, files in os.walk(folder, onerror=unread):
        for name in sorted(files):
            seen += 1
            if seen > MOST_FILES:
                return [*left, Path(root)]
            path = Path(root, name)
            try:
                hidden = _hide_in(path, secret)
            except Exception:
                hidden = False
            if not hidden:
                left.append(path)
    return left


def _hide_in(path: Path, secret: bytes) -> bool:
    """Whether the key is known not to be in the file any longer."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            # A link, a pipe or a device, which a task's container could have made.
            return True
        if info.st_size > MOST_BYTES:
            return False
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as f:
            data = f.read(MOST_BYTES + 1)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if secret not in data:
        return True
    if len(data) > MOST_BYTES or b"\0" in data:
        return False
    # Written beside it and put in its place, so a hard link out of the folder is never written through.
    written = None
    try:
        handle, written = tempfile.mkstemp(dir=path.parent, prefix=".gg-eval-")
        with os.fdopen(handle, "wb") as f:
            f.write(data.replace(secret, SHOWN))
        os.chmod(written, stat.S_IMODE(info.st_mode))
        os.replace(written, path)
    except OSError:
        if written:
            with suppress(OSError):
                os.unlink(written)
        return False
    return True
