"""Stands in for `docker` in the tests. The JSON file that GG_TEST_DOCKER names says how it answers:

stopped: whether `docker info` fails, as with no engine running
no_compose: whether `docker compose version` fails
platform: what `docker version` says the engine runs, such as linux/arm64
memory: the bytes of memory that `docker info` says it has
cpus: how many CPUs it says it has
podman: whether it is Podman's `command` by that name, or Docker's with Podman as its `engine`
projects: {kind: [[compose project, id]]} for what `docker container|network|volume ls` lists until it is removed
later: the same, listed from the second time on that the kind is; stuck: ids that can't be removed
unanswered: whether `ls` fails, as with an engine that hangs
images: {image: platform} of those that are here already
no_image: what `docker pull` says of an image it can't download; pull_wait: whether a pull goes on until it is ended
record: where to add each command, one to a line, and, at record.names, the names in the last one's environment. A
    container that something else made is in record.made, and a pull writes its process id to record.pulling
"""

import json
import os
import sys
import time
from pathlib import Path

plan = json.loads(Path(os.environ["GG_TEST_DOCKER"]).read_text(encoding="utf-8"))
args = sys.argv[1:]
with open(plan["record"], "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
Path(plan["record"] + ".names").write_text(json.dumps(sorted(os.environ)), encoding="utf-8")

if args == ["--version"]:
    print("podman version 5.8.1" if plan.get("podman") == "command" else "Docker version 29.1.3, build f52814d")
    sys.exit()
if args[0] == "info":
    if plan.get("stopped"):
        sys.exit(1)
    print(plan.get("memory", 16 * 2**30), plan.get("cpus", 16))
if args[:2] == ["compose", "version"]:
    sys.exit(1 if plan.get("no_compose") else 0)
if args[0] == "version" and "Components" in args[-1]:
    if plan.get("podman") == "command":
        sys.exit(1)
    print("Podman Engine Conmon" if plan.get("podman") else "Engine containerd runc docker-init")
elif args[0] == "version":
    print(plan.get("platform", "linux/amd64"))
elif args[1] == "ls":
    if plan.get("unanswered"):
        sys.exit(1)
    before = [json.loads(line) for line in Path(plan["record"]).read_text(encoding="utf-8").splitlines()][:-1]
    removed = {found for asked in before if asked[1:2] == ["rm"] for found in asked} - set(plan.get("stuck", []))
    listed = plan.get("projects", {}).get(args[0], [])
    if any(asked[:2] == args[:2] for asked in before):
        listed = listed + plan.get("later", {}).get(args[0], [])
    made = Path(plan["record"] + ".made")
    if args[0] == "container" and made.exists():
        listed = listed + [made.read_text(encoding="utf-8").split()]
    for project, found in listed:
        if found not in removed:
            print(project, found)
elif args[1] == "rm":
    sys.exit(1 if set(args) & set(plan.get("stuck", [])) else 0)
elif args[:2] == ["image", "inspect"]:
    if args[-1] not in plan.get("images", {}):
        sys.exit(1)
    print(plan["images"][args[-1]])
elif args[0] == "pull":
    Path(plan["record"] + ".pulling").write_text(str(os.getpid()), encoding="utf-8")
    while plan.get("pull_wait"):
        time.sleep(0.1)
    if plan.get("no_image"):
        print(plan["no_image"], file=sys.stderr)
        sys.exit(1)
