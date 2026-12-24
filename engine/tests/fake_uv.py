"""Stands in for `uv tool run ...` in the tests: for `harbor download ...`, which it answers with a copy of the made-up
tasks, and for `python harbor_agent.py run ...`, for which it writes a job folder as Harbor does.

The JSON file that GG_TEST_HARBOR names says what to do:

    dataset: the folder of tasks to download; download_exit: the exit code of a download that fails
    record: where to write the arguments and environment it was given, and at record.download those of a download
    no_network_exit: the exit code of harbor_no_network.py, whose arguments and environment go to record.no-network
    say: what to print, as Harbor prints its progress
    trials: [{task, reward, type, message, tokens, version, files}], each a finished trial, of the tasks in order, with
        {path: text} to write in its own folder; task_ms: how long to take before each one's result
    running: tasks whose trials started and have no result yet
    finish: whether the job finishes, as Harbor marks it
    exit: its exit code
    files: {path: text} to write in the job folder; links: {path: target} to make there
    wait: whether to wait for `stop` on standard input, or its end, as a long run would; after either it writes
        record.stopped, waits teardown_s, and writes record.torn-down
    ignore_stop: whether to go on waiting after it
    orphan: [seconds, compose project, id] of a container that a program it leaves running makes after that long, as
        `docker compose up` does. That program's process id is at record.orphan
"""

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

FIXTURES = Path(__file__).with_name("fixtures") / "harbor"

plan = json.loads(Path(os.environ["GG_TEST_HARBOR"]).read_text(encoding="utf-8"))
args = sys.argv[1:]
if "harbor" in args:
    given = {"args": args, "names": sorted(os.environ)}
    Path(plan["record"] + ".download").write_text(json.dumps(given), encoding="utf-8")
    print("Harbor is downloading.", flush=True)
    if plan.get("download_exit"):
        sys.exit(plan["download_exit"])
    named, folder = args[args.index("download") + 1], args[args.index("--output-dir") + 1]
    shutil.copytree(plan["dataset"], Path(folder, named.partition("@")[0].rpartition("/")[2]))
    sys.exit()

if args[-1].endswith("harbor_no_network.py"):
    given = {"args": args, "names": sorted(os.environ), "platform": os.environ.get("DOCKER_DEFAULT_PLATFORM")}
    Path(plan["record"] + ".no-network").write_text(json.dumps(given), encoding="utf-8")
    if plan.get("no_network_wait"):
        time.sleep(600)
    sys.exit(plan.get("no_network_exit", 0))

staged = os.environ.get("GG_EVAL_CLAUDE_FILES")
docker = json.loads(Path(os.environ["GG_TEST_DOCKER"]).read_text(encoding="utf-8"))["record"]
asked = [json.loads(line) for line in Path(docker).read_text(encoding="utf-8").splitlines()]
record = {
    "args": args,
    "cwd": os.getcwd(),
    "env": {
        name: os.environ.get(name)
        for name in (
            "HARBOR_TELEMETRY",
            "ANTHROPIC_API_KEY",
            "GG_EVAL_CLAUDE_FILES",
            "PATH",
            "DOCKER_DEFAULT_PLATFORM",
            "PYTHONUTF8",
            "PYTHON_DOTENV_DISABLED",
        )
    },
    "names": sorted(os.environ),
    "pulled": [command[-1] for command in asked if command[0] == "pull"],
    "launcher": Path(args[args.index("python") + 1]).read_text(encoding="utf-8"),
    "beside_launcher": sorted(path.name for path in Path(args[args.index("python") + 1]).parent.iterdir()),
    "staged": {
        path.relative_to(staged).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(Path(staged).rglob("*"))
        if path.is_file()
    }
    if staged
    else None,
}
Path(plan["record"]).write_text(json.dumps(record), encoding="utf-8")
print(plan.get("say", "Harbor is running."), flush=True)


def value(flag: str) -> str:
    return args[args.index(flag) + 1]


job = Path(value("--jobs-dir")) / value("--job-name")
job.mkdir(parents=True, exist_ok=True)
(job / "config.json").write_text("{}", encoding="utf-8")
template = json.loads((FIXTURES / "trial-result.json").read_text(encoding="utf-8"))
finished = json.loads((FIXTURES / "job-result.json").read_text(encoding="utf-8"))
finished["started_at"] = datetime.now().isoformat()
finished["finished_at"] = None
(job / "result.json").write_text(json.dumps(finished), encoding="utf-8")

for n, task in enumerate(plan.get("running", [])):
    (job / f"{task}__run{n:04d}").mkdir()

if plan.get("orphan"):
    seconds, *made = plan["orphan"]
    code = "import sys, time; time.sleep(float(sys.argv[1])); open(sys.argv[2], 'w').write(sys.argv[3])"
    # Out of Harbor's process group, as the Docker command's plugins are.
    own = None if sys.platform == "win32" else 0
    command = [sys.executable, "-c", code, str(seconds), docker + ".made", " ".join(made)]
    left = subprocess.Popen(command, process_group=own)
    Path(plan["record"] + ".orphan").write_text(str(left.pid), encoding="utf-8")

included = [args[i + 1] for i, arg in enumerate(args) if arg == "--include-task-name"]
for n, trial in enumerate(plan.get("trials", [])):
    task = trial.get("task") or included[n]
    name = f"{task[:32]}__{n:07d}"
    result = json.loads(json.dumps(template))
    result |= {"task_name": f"terminal-bench/{task}", "trial_name": name}
    result["agent_info"]["version"] = trial.get("version", "2.1.140")
    tokens = trial.get("tokens")
    result["agent_result"] = (
        None
        if tokens is None
        else {"n_input_tokens": tokens[0], "n_cache_tokens": tokens[1], "n_output_tokens": tokens[2], "cost_usd": 0.01}
    )
    reward = trial.get("reward")
    result["verifier_result"] = None if reward is None else {"rewards": {"reward": reward}}
    if trial.get("type"):
        result["exception_info"] |= {"exception_type": trial["type"], "exception_message": trial.get("message", "")}
    else:
        result["exception_info"] = None
    (job / name).mkdir()
    for path, text in trial.get("files", {}).items():
        (job / name / path).parent.mkdir(parents=True, exist_ok=True)
        (job / name / path).write_text(text, encoding="utf-8")
    time.sleep(plan.get("task_ms", 0) / 1000)
    (job / name / "result.json").write_text(json.dumps(result), encoding="utf-8")

for name, text in plan.get("files", {}).items():
    (job / name).parent.mkdir(parents=True, exist_ok=True)
    (job / name).write_bytes(text.encode("latin-1"))
for name, target in plan.get("links", {}).items():
    (job / name).symlink_to(target)


def stopped(how: str) -> None:
    """Asked to stop once, as Harbor is on Ctrl-C: it removes its containers, which takes a while, and exits."""
    with open(plan["record"] + ".stopped", "a", encoding="utf-8") as f:
        f.write(f"{how}\n")
    if plan.get("ignore_stop"):
        while True:
            time.sleep(0.1)
    time.sleep(plan.get("teardown_s", 0))
    Path(plan["record"] + ".torn-down").write_text("", encoding="utf-8")
    sys.exit(130)


if plan.get("wait"):
    (job / "started").write_text("", encoding="utf-8")
    for line in sys.stdin:
        if line.strip() == "stop":
            stopped("stop")
    stopped("gone")

if plan.get("finish", True):
    finished["finished_at"] = finished["started_at"]
    (job / "result.json").write_text(json.dumps(finished), encoding="utf-8")
sys.exit(plan.get("exit", 0))
