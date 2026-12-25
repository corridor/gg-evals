"""Takes the API key out of the files in a Harbor job's folder, which Harbor's own clean-up after each task misses some
of: job.log, and every file when Harbor is stopped before it gets that far.

It uses the standard library alone, since harbor_agent.py runs it too, where Harbor is installed and gg-eval isn't.
"""

import os
import stat
import tempfile
from collections.abc import Generator
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

CHUNK_BYTES = 1 << 20
# A container can leave a file of any size that isn't text, which is read no further than this.
MOST_BINARY_BYTES = 50_000_000
# Harbor's own are far fewer. A folder that holds more is left as it is, and said to be.
MOST_FILES = 100_000


def hide_key(folder: Path, key: str, name: str = "ANTHROPIC_API_KEY") -> list[Path]:
    """Replaces the key in the folder's text files with its name, and returns the files it may still be in.

    Those are files that hold it and aren't text, large ones that aren't text, ones that couldn't be read or written,
    folders that couldn't be read, and any past the first MOST_FILES. One that can't be changed doesn't stop the rest.
    No link is followed.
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
        for file in sorted(files):
            seen += 1
            if seen > MOST_FILES:
                return [*left, Path(root)]
            path = Path(root, file)
            try:
                hidden = _hide_in(path, secret, f"[{name}]".encode())
            except Exception:
                hidden = False
            if not hidden:
                left.append(path)
    return left


def _hide_in(path: Path, secret: bytes, shown: bytes) -> bool:
    """Whether the key is known not to be in the file any longer."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            # A link, a pipe or a device, which a task's container could have made.
            return True
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as f:
            holds = _holds(f, secret)
            if holds is not True:
                return holds is False
            f.seek(0)
            return _write_without(f, secret, shown, path, stat.S_IMODE(info.st_mode))
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _holds(f: BinaryIO, secret: bytes) -> bool | None:
    """Whether a text file holds the key, or None for one that isn't text and holds it or is too large to tell."""
    text, found, read = True, False, 0
    before = b""
    while chunk := f.read(CHUNK_BYTES):
        read += len(chunk)
        text = text and b"\0" not in chunk
        found = found or secret in before + chunk
        if not text and (found or read > MOST_BINARY_BYTES):
            return None
        # A key can start in one chunk and end in the next.
        before = (before + chunk)[1 - len(secret) :]
    return found


def _write_without(f: BinaryIO, secret: bytes, shown: bytes, path: Path, mode: int) -> bool:
    # Written beside it and put in its place, so a hard link out of the folder is never written through.
    written = None
    try:
        handle, written = tempfile.mkstemp(dir=path.parent, prefix=".gg-eval-")
        with os.fdopen(handle, "wb") as out:
            out.writelines(_without(f, secret, shown))
        os.chmod(written, mode)
        # Windows doesn't replace a file that is open.
        f.close()
        os.replace(written, path)
    except OSError:
        if written:
            with suppress(OSError):
                os.unlink(written)
        return False
    return True


def _without(f: BinaryIO, secret: bytes, shown: bytes) -> Generator[bytes]:
    rest = b""
    while chunk := f.read(CHUNK_BYTES):
        *whole, rest = (rest + chunk).split(secret)
        for part in whole:
            yield part
            yield shown
        # What could be the start of a key waits for the next chunk.
        sure = max(0, len(rest) - len(secret) + 1)
        yield rest[:sure]
        rest = rest[sure:]
    yield rest
