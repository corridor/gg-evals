"""Ends what started.py started, also once gg-eval itself is gone, which can be killed without a word.

Run as a program, it gets a process id, and standard input that closes when gg-eval ends. On macOS and Linux only: on
Windows the desktop app ends the whole tree under gg-eval.
"""

import os
import signal
import sys
from contextlib import suppress

import psutil


def found(pid: int) -> psutil.Process | None:
    with suppress(psutil.Error):
        return psutil.Process(pid)
    return None


def end_under(program: psutil.Process | None) -> None:
    """Ends all that is under a program while it runs, also what has a process group of its own by now."""
    with suppress(psutil.Error):
        # psutil doesn't take another program with the same id for this one.
        for started in program.children(recursive=True) if program else []:
            with suppress(psutil.Error):
                started.kill()


def end_group(pid: int, program: psutil.Process | None) -> None:
    """Ends a program and its group, whether or not the program itself still runs."""
    # No new program gets the id of a group that still has something in it, so one with it means that the group is gone.
    if sys.platform != "win32" and ((program and program.is_running()) or not psutil.pid_exists(pid)):
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)


if __name__ == "__main__":
    pid = int(sys.argv[1])
    program = found(pid)
    while os.read(0, 4096):
        pass
    end_under(program)
    end_group(pid, program)
