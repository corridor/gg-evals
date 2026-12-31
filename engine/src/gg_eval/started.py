"""What an agent started, kept hold of from its start, so that all of it can be ended also once the agent itself has
ended, as a program such as npx may leave another running that answers in its place."""

import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

import anyio
import psutil
from anyio.abc import Process

from gg_eval import end_started

CREATE_SUSPENDED = 0x4


async def start(command: list[str], **options: Any) -> "Started":
    """Starts a program with a process group of its own, or on Windows a job, which all that it starts is in too."""
    if sys.platform != "win32":
        return Started(await anyio.open_process(command, start_new_session=True, **options))
    # Not running before it is in its job, or what it starts first wouldn't be.
    process = await anyio.open_process(command, creationflags=CREATE_SUSPENDED, **options)
    try:
        return Started(process)
    except psutil.Error as err:
        process.kill()
        raise OSError(0, "Windows didn't let it run") from err


class Started:
    def __init__(self, process: Process) -> None:
        self.process = process
        self.program = end_started.found(process.pid)
        self.job = _job_with(process.pid) if sys.platform == "win32" else None
        # Its own group isn't reached by a signal to gg-eval's, which is how the desktop app stops a run.
        self.watch = _watch(process.pid) if sys.platform != "win32" else None

    def kill_what_it_started(self) -> None:
        end_started.end_under(self.program)

    def kill(self) -> None:
        self.kill_what_it_started()
        if sys.platform == "win32":
            _end_job(self.job)
        else:
            end_started.end_group(self.process.pid, self.program)
        if self.process.returncode is None:
            with suppress(ProcessLookupError):
                self.process.kill()

    def let_go(self) -> None:
        if sys.platform == "win32":
            _close_job(self.job)
            self.job = None
        if self.watch and self.watch.stdin:
            # Before its input closes, which would have it end what the program left running.
            self.watch.kill()
            self.watch.wait()
            self.watch.stdin.close()
            self.watch = None


def _watch(pid: int) -> subprocess.Popen[bytes] | None:
    # Without gg-eval's environment, which can have keys in it.
    with suppress(OSError):
        return subprocess.Popen(
            [sys.executable, "-I", end_started.__file__, str(pid)],
            env={},
            cwd=Path(sys.prefix),
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    return None


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    PROCESS_TERMINATE, PROCESS_SET_QUOTA = 0x1, 0x100

    def _job_with(pid: int) -> int | None:
        """A job with a program that is suspended, which then runs. None if Windows doesn't make one, and then only what
        psutil finds under the program is ended with it."""
        job = _kernel.CreateJobObjectW(None, None)
        process = _kernel.OpenProcess(PROCESS_TERMINATE | PROCESS_SET_QUOTA, False, pid)
        put = job and process and _kernel.AssignProcessToJobObject(job, process)
        if process:
            _kernel.CloseHandle(process)
        if not put:
            _close_job(job)
            job = None
        psutil.Process(pid).resume()
        return job

    def _end_job(job: int | None) -> None:
        if job:
            _kernel.TerminateJobObject(job, 1)

    def _close_job(job: int | None) -> None:
        if job:
            _kernel.CloseHandle(job)
