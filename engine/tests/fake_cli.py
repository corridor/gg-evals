"""Stands in for `claude` and `codex`: tells the test what it was given, and does what the test answers.

python fake_cli.py PORT NAME ARGS...
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


def main() -> None:
    port, name, *args = sys.argv[1:]
    here = Path.cwd()
    seen = {
        "cli": name,
        "args": args,
        "env": dict(os.environ),
        "folder": str(here),
        "files": {p.relative_to(here).as_posix(): p.read_text("utf-8") for p in here.rglob("*") if p.is_file()},
        "prompt": sys.stdin.buffer.read().decode("utf-8"),
        "pid": os.getpid(),
    }
    with socket.create_connection(("127.0.0.1", int(port))) as test, test.makefile("rw", encoding="utf-8") as talk:
        print(json.dumps(seen), file=talk, flush=True)
        do = json.loads(talk.readline())
        if do.get("deaf"):
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
        # One in its own process group, as Claude Code runs its commands, and one whose parent has gone.
        starts = (
            "import subprocess, sys; nowhere = subprocess.DEVNULL;"
            "print(subprocess.Popen(sys.argv[1:], start_new_session=True, stdout=nowhere, stderr=nowhere).pid)"
        )
        children = []
        if do.get("children"):
            children = [
                subprocess.Popen(sleep).pid,
                subprocess.Popen(sleep, start_new_session=True).pid,
                int(subprocess.run([sys.executable, "-c", starts, *sleep], capture_output=True, text=True).stdout),
            ]
        print(json.dumps(children), file=talk, flush=True)
    sys.stderr.write(do.get("stderr", ""))
    sys.stdout.buffer.write(do.get("out", "").encode("utf-8"))
    sys.stdout.buffer.flush()
    if do.get("hang"):
        time.sleep(120)
    sys.exit(do.get("code", 0))


main()
