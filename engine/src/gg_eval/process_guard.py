"""Runs one command for claude_codex.py, and ends it when gg-eval says so or is gone.

It gets a line of JSON on standard input, with the command, its folder, its environment and what it reads. gg-eval then
keeps standard input open for as long as it wants the command. That closes however gg-eval ends, even when it is killed
and can't end anything itself. The command writes straight to this process's output. In a job that `talks`, the command
reads whatever else comes on standard input too.

What the command started ends with it: its process group, whatever works in its folder and, when the command is stopped
rather than ending by itself, everything under it. Something that has left all of these isn't found. The folder is
deleted after, unless this process is killed too.
"""

import json
import os
import queue
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

import psutil

GRACE_S = 2
"""How long the command has to end by itself once it is asked to, and then what it started to be gone."""


def main() -> int:
    job = _job()
    if job is None:
        return 1
    folder = Path(job["folder"])
    try:
        return _run(job, folder)
    except OSError as err:
        print(f"It couldn't start: {err.strerror}", file=sys.stderr, flush=True)
        return 1
    finally:
        delete(folder)


def _run(job: dict, folder: Path) -> int:
    # Has something in it once the command is to be stopped.
    asked: list[bool] = []
    if sys.platform == "win32":
        # Ctrl+C reaches every program in the console. gg-eval's own ending is what counts here.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    else:
        signal.signal(signal.SIGTERM, lambda *_: asked.append(True))
    command = subprocess.Popen(
        job["command"],
        # Only a .cmd file on Windows comes as one string. See claude_codex._command_line.
        shell=isinstance(job["command"], str),
        cwd=folder,
        env=job["env"],
        stdin=subprocess.PIPE,
        # A process group of its own, to end what it leaves behind.
        start_new_session=True,
    )

    more: queue.Queue[bytes] | None = queue.Queue() if job.get("talks") else None

    def listen() -> None:
        while chunk := os.read(0, 4096):
            # Not written from here: a command that doesn't read would keep this from hearing that gg-eval is gone.
            if more is not None:
                more.put(chunk)
        asked.append(True)

    started: set[psutil.Process] = set()
    try:
        for work in (listen, lambda: _give(command, job["prompt"], more)):
            threading.Thread(target=work, daemon=True).start()
        while not asked and not _has_ended(command):
            time.sleep(0.02)
        if asked:
            started = _stop(command)
    finally:
        # Also when something above failed, so that the command never outlives this process.
        code = _end(command, folder, started)
    return code if 0 <= code < 256 else 1


def _job() -> dict | None:
    line = b""
    while not line.endswith(b"\n"):
        if not (chunk := os.read(0, 1 << 16)):
            return None
        line += chunk
    return json.loads(line)


def _give(command: subprocess.Popen, prompt: str, more: queue.Queue[bytes] | None) -> None:
    assert command.stdin is not None
    # The command may end without reading it all.
    with suppress(OSError):
        with command.stdin as stdin:
            stdin.write(prompt.encode("utf-8", errors="replace"))
            while more is not None:
                stdin.flush()
                stdin.write(more.get())


def _has_ended(command: subprocess.Popen) -> bool:
    """Whether the command has ended, without collecting its exit code where that would free its process id.

    Until it is collected, no other process can have that id, or the group's, which is the same.
    """
    if sys.platform == "win32":
        return command.poll() is not None
    try:
        return psutil.Process(command.pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def _stop(command: subprocess.Popen) -> set[psutil.Process]:
    """Asks the command to end, gives it a while to, and returns what it had started."""
    # Read while the command still runs: Claude Code gives each shell command a process group of its own, so what they
    # are under is all that ties them to it.
    started = _started_by(command)
    # Not command.terminate(), which can collect its exit code.
    with suppress(psutil.Error):
        psutil.Process(command.pid).terminate()
    end = time.monotonic() + GRACE_S
    while not _has_ended(command) and time.monotonic() < end:
        time.sleep(0.02)
    return started | _started_by(command)


def _end(command: subprocess.Popen, folder: Path, started: set[psutil.Process]) -> int:
    """Ends whatever is left, and gives the command's exit code."""
    try:
        # What was left running by a shell that has ended is under no one, but still in the folder.
        started = started | _running_in(folder)
        for process in started:
            # psutil doesn't signal another process that has got the same id since.
            with suppress(psutil.Error):
                process.kill()
    finally:
        if sys.platform == "win32":
            command.kill()
        else:
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(command.pid, signal.SIGKILL)
        code = command.wait()
    psutil.wait_procs(started, timeout=GRACE_S)
    return code


def _started_by(command: subprocess.Popen) -> set[psutil.Process]:
    try:
        return set(psutil.Process(command.pid).children(recursive=True))
    except psutil.Error:
        return set()


def _running_in(folder: Path) -> set[psutil.Process]:
    found = set()
    for process in psutil.process_iter():
        with suppress(psutil.Error, OSError):
            if process.pid != os.getpid() and Path(process.cwd()).is_relative_to(folder):
                found.add(process)
    return found


def delete(folder: Path) -> None:
    """Deletes a folder, with the folders in it that can't be written to, and on Windows such files."""
    if folder.is_symlink() or folder.is_junction():
        # Put in the folder's place by what ran in it. Only the link goes, and nothing where it leads is touched.
        with suppress(OSError):
            folder.unlink() if folder.is_symlink() else folder.rmdir()
        return
    _let_write(folder)
    for here, folders, files in os.walk(folder):
        # Before os.walk goes into them. Never through a link, which can lead anywhere.
        for name in [*folders, *(files if sys.platform == "win32" else [])]:
            _let_write(Path(here, name))
    shutil.rmtree(folder, ignore_errors=True)


def _let_write(path: Path) -> None:
    with suppress(OSError):
        if not path.is_symlink() and not path.is_junction():
            path.chmod(stat.S_IRWXU)


if __name__ == "__main__":
    # Without waiting for the thread that listens, which may never hear anything.
    os._exit(main())
