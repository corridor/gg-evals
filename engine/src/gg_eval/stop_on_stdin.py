"""Stops a command as Ctrl-C does once `stop` is written to its standard input, or its standard input ends.

Windows has no signal that one program can send another to ask it to stop, and a pipe also ends when the program that
holds it is gone. It uses the standard library alone, since harbor_agent.py runs it too, where Harbor is installed and
gg-eval isn't.
"""

import _thread
import io
import os
import signal
import sys
import threading


def stop_on_stdin() -> None:
    """From the main thread, which is the one that is interrupted."""
    asked = os.dup(0)
    # What this runs in turn gets an empty input in its place: on Windows, a program that is given a pipe that another
    # is waiting to read from can hang as it starts. A question to the user gets no answer, rather than none coming.
    nowhere = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nowhere, 0)
    os.close(nowhere)
    sys.stdin = io.StringIO("")
    threading.Thread(target=_listen, args=(asked,), daemon=True).start()


def _listen(asked: int) -> None:
    said, stopped = b"", False
    while chunk := _read(asked):
        said = (said + chunk)[-1024:]
        if b"stop" in said and not stopped:
            stopped = True
            _interrupt()
    # Whoever started this may be gone. What it still has to do goes on, with what it says going nowhere, since writing
    # to where nobody reads would fail and cut that short.
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 1)
    os.dup2(nowhere, 2)
    os.close(nowhere)
    if not stopped:
        _interrupt()


def _read(asked: int) -> bytes:
    try:
        return os.read(asked, 1024)
    except OSError:
        return b""


def _interrupt() -> None:
    # Once, as one Ctrl-C does. A second would cut short the clean-up that the first began.
    if sys.platform == "win32":
        # An asyncio event loop there wakes for it, and a wait of a second ends by itself.
        _thread.interrupt_main()
    else:
        # A signal to the main thread itself, which wakes it from whatever it waits on.
        signal.pthread_kill(threading.main_thread().ident or 0, signal.SIGINT)
