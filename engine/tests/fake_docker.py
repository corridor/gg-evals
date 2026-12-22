"""Stands in for `docker` in the tests. The JSON file that GG_TEST_DOCKER names says how it answers:

stopped: whether `docker info` fails, as with no engine running
no_compose: whether `docker compose version` fails
platform: what `docker version` says the engine runs, such as linux/arm64
memory: the bytes of memory that `docker info` says it has
cpus: how many CPUs it says it has
projects: {kind: [[compose project, id]]} for what `docker container|network|volume ls` lists
record: where to add each command, one to a line, and, at record.names, the names in the last one's environment
"""

import json
import os
import sys
from pathlib import Path

plan = json.loads(Path(os.environ["GG_TEST_DOCKER"]).read_text(encoding="utf-8"))
args = sys.argv[1:]
with open(plan["record"], "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
Path(plan["record"] + ".names").write_text(json.dumps(sorted(os.environ)), encoding="utf-8")

if args[0] == "info":
    if plan.get("stopped"):
        sys.exit(1)
    print(plan.get("memory", 16 * 2**30), plan.get("cpus", 16))
if args[:2] == ["compose", "version"]:
    sys.exit(1 if plan.get("no_compose") else 0)
if args[0] == "version":
    print(plan.get("platform", "linux/amd64"))
elif args[1] == "ls":
    for project, found in plan.get("projects", {}).get(args[0], []):
        print(project, found)
