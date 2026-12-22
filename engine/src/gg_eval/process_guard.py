"""Runs one command for claude_codex.py, and ends it with everything it started when gg-eval says so or is gone.

It gets a line of JSON on standard input, with the command, its folder, its environment and what it reads. gg-eval then
keeps standard input open for as long as it wants the command. That closes however gg-eval ends, even when it is killed
and can't end anything itself. The command writes straight to this process's output, and its folder is deleted after.
"""

import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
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
    # Whether the command ended by itself, from whichever says so first.
    ended: queue.SimpleQueue[bool] = queue.SimpleQueue()
    if sys.platform == "win32":
        # Ctrl+C reaches every program in the console. gg-eval's own ending is what counts here.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    else:
        signal.signal(signal.SIGTERM, lambda *_: ended.put(False))
    try:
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
    except OSError as err:
        print(f"It couldn't start: {err.strerror}", file=sys.stderr, flush=True)
        shutil.rmtree(folder, ignore_errors=True)
        return 1

    def wait() -> None:
        command.wait()
        ended.put(True)

    def listen() -> None:
        while os.read(0, 4096):
            pass
        ended.put(False)

    for work in (wait, listen, lambda: _give(command, job["prompt"])):
        threading.Thread(target=work, daemon=True).start()
    started = set() if ended.get() else _stop(command)
    # And what was left running by a shell that has ended, which is under no one, but still in the folder.
    started |= _running_in(folder)
    for process in started:
        with suppress(psutil.Error):
            process.kill()
    command.kill()
    _kill_group(command)
    psutil.wait_procs(started, timeout=GRACE_S)
    code = command.wait()
    shutil.rmtree(folder, ignore_errors=True)
    return code if 0 <= code < 256 else 1


def _job() -> dict | None:
    line = b""
    while not line.endswith(b"\n"):
        if not (chunk := os.read(0, 1 << 16)):
            return None
        line += chunk
    return json.loads(line)


def _give(command: subprocess.Popen, prompt: str) -> None:
    assert command.stdin is not None
    # The command may end without reading it all.
    with suppress(OSError):
        with command.stdin as stdin:
            stdin.write(prompt.encode("utf-8", errors="replace"))


def _stop(command: subprocess.Popen) -> set[psutil.Process]:
    """Asks the command to end, gives it a while to, and returns what it had started."""
    # Read while the command still runs: Claude Code gives each shell command a process group of its own, so what they
    # are under is all that ties them to it.
    started = _started_by(command)
    command.terminate()
    with suppress(subprocess.TimeoutExpired):
        command.wait(GRACE_S)
    return started | _started_by(command)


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


def _kill_group(command: subprocess.Popen) -> None:
    if sys.platform != "win32":
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(command.pid, signal.SIGKILL)


if __name__ == "__main__":
    # Without waiting for the thread that listens, which may never hear anything.
    os._exit(main())
