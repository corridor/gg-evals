"""Agents that a command starts, or that answer at a web address."""

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anyio
import psutil
import pytest
import yaml
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.log._log import eval_error
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from pydantic import ValidationError
from typer.testing import CliRunner

from gg_eval import agents, asking, own_keys, propose
from gg_eval import run as run_module
from gg_eval.agents import (
    AgentError,
    CommandAgent,
    HttpAgent,
    LangGraphAgent,
    PythonAgent,
    load_agents,
    parse_agents,
)
from gg_eval.cli import app
from gg_eval.failures import Failure, why
from gg_eval.first_tasks import TASKS_AT_ONCE
from gg_eval.suggest import read_agent

KEY = "made-up-key-0123456789"
ECHO = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
FIRST = "import sys; sys.stdout.buffer.write(sys.argv[-1].encode())"


def command(*parts: str, **more) -> CommandAgent:
    return CommandAgent(name="bot", type="command", command=[sys.executable, *parts], **more)


def coded(folder: Path, code: str, *parts: str, **more) -> CommandAgent:
    """One that runs this code, which is written there."""
    return command(written(folder, "bot.py", code), *parts, **more)


def http(url: str, **more) -> HttpAgent:
    return HttpAgent(name="bot", type="http", url=url, **more)


def ask(agent: CommandAgent | HttpAgent, repo: Path, question: str = "Where is Zürich?") -> str:
    return anyio.run(agent.connect(repo), question).text


def written(folder: Path, name: str, code: str) -> str:
    (folder / name).write_text(code, encoding="utf-8")
    return name


# A command.


@pytest.mark.parametrize(
    "question",
    ["Where is Zürich?", '-rf "$(id)" `id` %PATH% & | > {question}\n--help', "@/etc/hosts", "", "日本" * 100_000],
)
def test_a_command_gets_the_question_on_standard_input_as_it_is(tmp_path, question):
    assert ask(coded(tmp_path, ECHO), tmp_path, question) == question


@pytest.mark.parametrize("question", ['"$(id)" `id` %PATH% ^& | > {question}\nand "more\\"', "Where is Zürich?", "*"])
def test_a_command_gets_the_question_as_one_argument(tmp_path, question):
    bot = written(tmp_path, "bot.py", FIRST)
    assert ask(command(bot, "{question}"), tmp_path, question) == question
    assert ask(command(bot, "--ask={question}"), tmp_path, question) == f"--ask={question}"


def test_a_question_isnt_taken_for_an_option_or_a_file(tmp_path):
    bot = written(tmp_path, "bot.py", FIRST)
    with pytest.raises(AgentError, match="could take it for an option"):
        ask(command(bot, "{question}"), tmp_path, "-5 plus 5?")
    assert ask(command(bot, "--", "{question}"), tmp_path, "-5 plus 5?") == "-5 plus 5?"
    assert ask(command(bot, "--ask={question}"), tmp_path, "-5 plus 5?") == "--ask=-5 plus 5?"
    with pytest.raises(AgentError, match="for a file's name"):
        ask(command(bot, "--", "{question}"), tmp_path, "@/etc/hosts")
    with pytest.raises(AgentError, match="no argument can have"):
        ask(command(bot, "{question}"), tmp_path, "a\0b")


def test_a_question_that_starts_with_a_slash_is_an_option_only_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(asking.AskError, match="option"):
        asking.with_question(["bot", "{question}"], "/s /q")
    monkeypatch.setattr(sys, "platform", "linux")
    assert asking.with_question(["bot", "{question}"], "/s /q") == (["bot", "/s /q"], "")


A_FILE = "needs a file in your repository"
IN_A_SCRIPT = "Put that in a script"
ON_INPUT = "the question comes on standard input"


@pytest.mark.parametrize(
    ("line", "why"),
    [
        # Code in an option, or an option that could have some, before the program's own file.
        ("sh -c {question}", A_FILE),
        ("python -c{question}", A_FILE),
        ("python -cprint(input())", A_FILE),
        ("python -- {question}", A_FILE),
        ("python -u bot.py", A_FILE),
        ("node --eval={question}", A_FILE),
        ("node -p {question}", A_FILE),
        ("node --print {question}", A_FILE),
        ("node -pe {question}", A_FILE),
        ("node --print={question}", A_FILE),
        ("node -p '{question}'.length", A_FILE),
        ("node --require bot.js -p {question}", A_FILE),
        ("node --env-file .env bot.js", A_FILE),
        ("bun -p {question}", A_FILE),
        ("deno run --allow-net bot.ts", A_FILE),
        ("ruby -pe {question}", A_FILE),
        ("perl -lne {question}", A_FILE),
        ("perl -E {question}", A_FILE),
        ("php -r {question}", A_FILE),
        ("php -d a=1 -r {question}", A_FILE),
        ("pwsh -NoProfile -", A_FILE),
        # The question as the file, or a subcommand instead of one.
        ("bash {question}", A_FILE),
        ("bun run {question}", A_FILE),
        ("deno run --allow-net {question}", A_FILE),
        ("deno eval {question}", A_FILE),
        ("deno eval -p {question}", A_FILE),
        ("node inspect bot.js", A_FILE),
        ("bun x bot.ts", A_FILE),
        # Code on standard input.
        ("python", A_FILE),
        ("python -", A_FILE),
        ("python -u -", A_FILE),
        ("python -W ignore -", A_FILE),
        ("python3.13t -X dev -", A_FILE),
        ("python /dev/stdin", A_FILE),
        ("python stdin.py", A_FILE),
        ("node --no-warnings", A_FILE),
        ("bash -s", A_FILE),
        ("bash -o pipefail -s", A_FILE),
        ("bash /dev/stdin", A_FILE),
        (r"C:\Python\Python.EXE -", A_FILE),
        # Modules of Python's that run what they are given.
        ("python -m", A_FILE),
        ("python -m code", A_FILE),
        ("python -m timeit {question}", A_FILE),
        ("python -m {question}", A_FILE),
        ("python -mbot", A_FILE),
        # No file in the repository.
        ("python gone.py", A_FILE),
        ("python apps", A_FILE),
        ("python ../outside.py", A_FILE),
        ("deno run https://example.com/bot.ts", A_FILE),
        # What takes a file's name for code, or runs its input after it.
        ("awk {question} bot.awk", IN_A_SCRIPT),
        ("awk -v a=1 {question}", IN_A_SCRIPT),
        ("gawk -F , {question} bot.awk", IN_A_SCRIPT),
        ("sed -E {question}", IN_A_SCRIPT),
        ("sed -n -f bot.sed {question}", IN_A_SCRIPT),
        ("cmd.exe /c bot {question}", IN_A_SCRIPT),
        ("cmd bot.bat", IN_A_SCRIPT),
        (r"C:\Windows\System32\PowerShell.exe bot.ps1 {question}", IN_A_SCRIPT),
        ("ssh box bot {question}", IN_A_SCRIPT),
        ("ssh -T", IN_A_SCRIPT),
        ("ssh box bot", IN_A_SCRIPT),
        ("wsl bot", IN_A_SCRIPT),
        ("sudo bot", IN_A_SCRIPT),
        ("xargs bot", IN_A_SCRIPT),
        ("docker run -i bot", IN_A_SCRIPT),
        # Behind a program that starts another.
        ("env bash -lc {question}", ON_INPUT),
        ("/usr/bin/env node -p {question}", ON_INPUT),
        ("env awk {question}", ON_INPUT),
        ("uv run python3.12 {question}", ON_INPUT),
        ("uv run python bot.py {question}", ON_INPUT),
        ("npx tsx bot.ts {question}", ON_INPUT),
        ("npm run ask {question}", ON_INPUT),
        ("env sh", A_FILE),
        ("env A=1 bash -s", A_FILE),
        ("nice -n 5 python -W ignore -", A_FILE),
        ("uv run python -", A_FILE),
        ("uv run python -W ignore", A_FILE),
        ("uv run python -m asyncio", A_FILE),
        ("uv run env python gone.py", A_FILE),
        ("npx -y tsx", A_FILE),
        ("npx -c sh", A_FILE),
        ("env awk -f bot.awk", IN_A_SCRIPT),
        ("timeout 60 ssh box", IN_A_SCRIPT),
        ("uv run -", "as code"),
        ("uv run --script /dev/stdin", "as code"),
        ("env", "doesn't say what env starts"),
        ("npx -y", "doesn't say what npx starts"),
        ("npm exec --", "doesn't say what npm starts"),
        ("{question}", "as the program to start"),
    ],
)
def test_a_question_is_never_put_where_it_would_be_code(places, line, why):
    with pytest.raises((ValidationError, AgentError), match=re.escape(why)):
        CommandAgent(name="bot", type="command", command=line.split()).runs_in(places)


@pytest.mark.parametrize("parts", [[], [" "], ["bot", "a\0b"], ["env", "-S", "python -"], ["env", "-S\tsh -s"]])
def test_nor_can_other_lists_be_a_command(parts):
    with pytest.raises(ValidationError):
        CommandAgent(name="bot", type="command", command=parts)


@pytest.mark.parametrize(
    "line",
    [
        "python bot.py",
        "python3.12 bot.py -c {question}",
        "python -m bot {question}",
        "python -m apps.bot",
        "node bot.js -p {question}",
        "node ./bot.js --ask={question}",
        "bun run bot.ts {question}",
        "deno run bot.ts",
        "deno bot.ts {question}",
        "bash bot.sh {question}",
        "pwsh.exe bot.ps1 {question}",
        "perl bot.pl",
        "uv run python bot.py",
        "uv run --python 3.12 bot.py",
        "uv run --python=/usr/bin/python3 --script bot.py",
        "uv run -m bot",
        "npx tsx bot.ts",
        "npx.cmd -y tsx bot.ts -",
        "npm run --silent ask",
        "env SHELL=/bin/bash A=1 node bot.js",
        "timeout 60 python -m bot sh",
        # The user's own programs, whatever they are given.
        "claude -p {question}",
        "./bot -c {question}",
        "go run bot.go {question}",
        "bot -",
    ],
)
def test_what_the_user_asks_for_is_theirs_to_use(places, line):
    agent = CommandAgent(name="bot", type="command", command=line.split())
    assert agent.runs_in(places) == places.resolve()


@pytest.fixture
def places(tmp_path):
    """A repository with a program in each language, and one file beside it."""
    repo = tmp_path / "repo"
    (repo / "apps").mkdir(parents=True)
    for ending in ("py", "js", "ts", "sh", "ps1", "pl", "awk", "sed", "bat"):
        written(repo, f"bot.{ending}", "")
    # As if they were the program.
    for name in ("eval", "inspect", "x", "-s", "{question}"):
        written(repo, name, "")
    written(tmp_path, "outside.py", "")
    with suppress(OSError):
        (repo / "stdin.py").symlink_to("/dev/stdin")
    return repo


@pytest.mark.parametrize("name", ["bot.cmd", "bot.BAT"])
def test_a_batch_file_gets_no_question_as_an_argument(tmp_path, name):
    """Windows runs one in a shell, whatever is done to its arguments."""
    (tmp_path / name).write_text("#!/bin/sh\n")
    (tmp_path / name).chmod(0o755)
    path = str(tmp_path / name)
    with pytest.raises(AgentError, match="run as code"):
        CommandAgent(name="bot", type="command", command=[path, "{question}"]).connect(tmp_path)
    CommandAgent(name="bot", type="command", command=[path]).connect(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has batch files")
def test_a_batch_file_is_started_by_its_name_alone(tmp_path):
    (tmp_path / "bot.cmd").write_text(f'@"{sys.executable}" -c "{ECHO}"\n')
    agent = CommandAgent(name="bot", type="command", command=["./bot"])
    assert ask(agent, tmp_path, "%PATH% & x") == "%PATH% & x"


def test_a_command_runs_in_its_folder_with_the_users_environment(tmp_path, monkeypatch):
    (tmp_path / "apps").mkdir()
    code = "import os; e = os.environ; print(e['MINE'], 'OURS' in e, e.get('VIRTUAL_ENV'), os.path.exists('bot.py'))"
    bot = written(tmp_path / "apps", "bot.py", code)
    monkeypatch.setenv("MINE", "yes")
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    own_keys.only_here("OURS", "no")
    said = ask(command(bot, folder="apps"), tmp_path)
    own_keys.take()
    assert said == "yes False None True"


def test_python_is_the_users_and_not_gg_evals(tmp_path, monkeypatch):
    written(tmp_path, "bot.py", "")
    users = tmp_path / "users"
    users.mkdir()
    if sys.platform == "win32":
        written(users, "python.cmd", "@echo %PATH%\n")
    else:
        written(users, "python", '#!/bin/sh\necho "$PATH"\n')
        (users / "python").chmod(0o755)
    ours = sysconfig.get_path("scripts")
    after = os.environ["PATH"]
    monkeypatch.setenv("PATH", os.pathsep.join([ours, str(users), after]))
    agent = CommandAgent(name="bot", type="command", command=["python", "bot.py"])
    folders = ask(agent, tmp_path).split(os.pathsep)
    assert folders[0] == str(users) and ours not in folders
    assert folders[1:] == [folder for folder in after.split(os.pathsep) if folder != ours]
    # In the user's own project, it is the project's.
    assert agents._users_path(Path(sys.prefix).parent) == os.environ["PATH"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such scripts")
def test_a_program_in_the_repository_is_found_from_its_folder(tmp_path):
    (tmp_path / "apps").mkdir()
    (tmp_path / "apps" / "bot").write_text("#!/bin/sh\ncat\n")
    (tmp_path / "apps" / "bot").chmod(0o755)
    assert ask(CommandAgent(name="bot", type="command", command=["./bot"], folder="apps"), tmp_path, "hi") == "hi"


def test_a_python_program_reads_and_writes_utf_8_on_windows_too(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    agent = coded(tmp_path, "import os; print(os.environ['PYTHONIOENCODING'])")
    assert ask(agent, tmp_path) == "utf-8"
    monkeypatch.setenv("PYTHONIOENCODING", "latin-1")
    assert ask(agent, tmp_path) == "latin-1"


def test_an_answer_can_be_a_field_of_json(tmp_path):
    code = "import json, sys; print(json.dumps({'steps': [{'text': 'é ' + sys.stdin.read()}], 'n': 4, 'none': None}))"
    assert ask(coded(tmp_path, code, answer="steps.0.text"), tmp_path, "q") == "é q"
    for path, problem in {
        "text": "has no `text`",
        "steps.1.text": "has no `steps.1.text`",
        "n": "`n` in its answer is int, not text",
        "none": "is empty",
    }.items():
        with pytest.raises(AgentError, match=problem):
            ask(coded(tmp_path, code, answer=path), tmp_path)
    with pytest.raises(AgentError, match="isn't JSON: thinking"):
        ask(coded(tmp_path, "print('thinking')", answer="text"), tmp_path)


def test_a_command_that_fails_says_why_without_a_key(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_API_KEY", KEY)
    code = "import os, sys; print('no luck with', os.environ['BOT_API_KEY'], file=sys.stderr); sys.exit(3)"
    with pytest.raises(AgentError) as failed:
        ask(coded(tmp_path, code), tmp_path)
    assert "It ended with exit code 3:\nno luck with [BOT_API_KEY]" in str(failed.value)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    assert ask(coded(tmp_path, "import os; print(os.environ['OPENAI_API_KEY'])"), tmp_path) == "[OPENAI_API_KEY]"


def test_a_command_that_cant_start_says_so(tmp_path):
    with pytest.raises(AgentError, match="no-such-bot, which isn't a program"):
        CommandAgent(name="bot", type="command", command=["no-such-bot"]).connect(tmp_path)
    with pytest.raises(AgentError, match="isn't a folder"):
        command("bot.py", folder="gone").connect(tmp_path)
    with pytest.raises(AgentError, match="needs a file in your repository"):
        command("gone.py").connect(tmp_path)
    with pytest.raises(AgentError, match="too long for an argument"):
        ask(coded(tmp_path, FIRST, "{question}"), tmp_path, "a" * 5_000_000)


async def said_id(folder: Path) -> int:
    """The process id that a program writes there."""
    with anyio.fail_after(30):
        while not (folder / "pid").exists() or not (folder / "pid").read_text():
            await anyio.sleep(0.05)
    return int((folder / "pid").read_text())


def is_gone(pid: int) -> bool:
    """Whether a program has ended, or does in a moment, as the system may take that to let go of its id."""
    try:
        psutil.Process(pid).wait(1)
    except psutil.NoSuchProcess:
        return True
    except psutil.TimeoutExpired:
        return False
    return True


def test_what_a_command_started_ends_with_it(tmp_path):
    written(tmp_path, "bot.py", "import os, time; open('pid', 'w').write(str(os.getpid())); time.sleep(10)")
    # As npx and `uv run` do, and here with a session of its own, as some give what they start.
    start = "import subprocess, sys; subprocess.run([sys.executable, 'bot.py'], start_new_session=True)"
    starter = written(tmp_path, "start.py", start)

    async def asked() -> None:
        await command(starter).connect(tmp_path)("q")

    async def stopped() -> int:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(asked)
            pid = await said_id(tmp_path)
            tasks.cancel_scope.cancel()
        return pid

    began = time.monotonic()
    pid = anyio.run(stopped)
    assert time.monotonic() - began < 9
    assert is_gone(pid)


@pytest.mark.parametrize("apart", [False, True])
def test_what_is_left_of_a_command_that_ended_is_stopped_too(tmp_path, apart):
    # It says its id once the program that started it is gone, keeps the output open, and ends by itself.
    code = "import os, sys, time; sys.stdin.read(); open('pid', 'w').write(str(os.getpid())); time.sleep(6)"
    written(tmp_path, "bot.py", code)
    options = f"stdin=subprocess.PIPE, start_new_session={apart}"
    launcher = f"import subprocess, sys; subprocess.Popen([sys.executable, 'bot.py'], {options})"
    agent = command(written(tmp_path, "start.py", launcher))

    async def asked() -> None:
        await agent.connect(tmp_path)("q")

    async def stopped() -> float:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(asked)
            pid = await said_id(tmp_path)
            began = time.monotonic()
            tasks.cancel_scope.cancel()
        took = time.monotonic() - began
        # One with a session of its own isn't found once its launcher is gone, but isn't waited for either.
        assert (apart and sys.platform != "win32") or is_gone(pid)
        return took

    assert anyio.run(stopped) < 5


@pytest.mark.parametrize("kind", ["command", "python", "langgraph"])
def test_what_an_agent_left_running_ends_once_it_has_answered(tmp_path, kind):
    # With nothing of its own open that the agent has, so that the agent's answer is whole before this ends.
    leaves = f"""import subprocess, sys
def leave():
    none = subprocess.DEVNULL
    worker = [{sys.executable!r}, "-c", "import time; time.sleep(20)"]
    left = subprocess.Popen(worker, stdin=none, stdout=none, stderr=none)
    open("pid", "w").write(str(left.pid))
"""
    if kind == "command":
        agent = coded(tmp_path, leaves + "leave(); print('4')")
    elif kind == "python":
        written(tmp_path, "bot.py", leaves + "def answer(question):\n    leave()\n    return '4'\n")
        agent = PythonAgent(name="bot", type="python", entry="bot:answer", python=sys.executable)
    else:
        graph = """
from langchain_core.messages import AIMessage
from langgraph.graph import START, MessagesState, StateGraph
def reply(state):
    leave()
    return {"messages": [AIMessage(content="4")]}
graph = StateGraph(MessagesState).add_node("reply", reply).add_edge(START, "reply").compile()
"""
        written(tmp_path, "bot.py", leaves + graph)
        agent = LangGraphAgent(name="bot", type="langgraph", graph="bot.py:graph", python=sys.executable)
    assert anyio.run(agent.connect(tmp_path), "What is 2 plus 2?").text == "4"
    assert is_gone(int((tmp_path / "pid").read_text()))


@pytest.mark.skipif(sys.platform == "win32", reason="the desktop app ends the whole tree there")
@pytest.mark.parametrize(
    "start",
    [
        "run([sys.executable, 'bot.py'], stdin=subprocess.DEVNULL, start_new_session=True)",
        # This one is gone before what it started says its id.
        "Popen([sys.executable, 'bot.py'], stdin=subprocess.PIPE)",
    ],
)
def test_a_command_ends_with_gg_eval(tmp_path, start):
    code = "import os, sys, time; sys.stdin.read(); open('pid', 'w').write(str(os.getpid())); time.sleep(6)"
    written(tmp_path, "bot.py", code)
    written(tmp_path, "start.py", f"import subprocess, sys; subprocess.{start}")
    gg_evals = f"""import anyio
from pathlib import Path
from gg_eval.agents import CommandAgent
agent = CommandAgent(name="bot", type="command", command=[{sys.executable!r}, "start.py"])
anyio.run(agent.connect(Path({str(tmp_path)!r})), "q")
"""
    running = subprocess.Popen([sys.executable, "-c", gg_evals])
    pid = anyio.run(said_id, tmp_path)
    # It can't do anything about that itself, which is how the desktop app ends it when it closes.
    running.kill()
    running.wait(5)
    assert is_gone(pid)


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_command_that_prints_too_much_is_stopped_with_what_it_started(tmp_path, monkeypatch, stream):
    monkeypatch.setattr(asking, "MOST_REPLY_BYTES", 1_000_000)
    # A fixed amount, and an end of its own: without the limit, one that never stops fills the computer's memory.
    code = f"""import os, sys, time
open('pid', 'w').write(str(os.getpid()))
sys.{stream}.write('a' * 3_000_000)
sys.{stream}.flush()
time.sleep(20)
"""
    written(tmp_path, "bot.py", code)
    starter = written(tmp_path, "start.py", "import subprocess, sys; subprocess.run([sys.executable, 'bot.py'])")
    with pytest.raises(AgentError, match="printed more than 1 MB, so gg-eval stopped it"):
        ask(command(starter), tmp_path)
    assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))


def logged(err: BaseException) -> str:
    """The traceback that Inspect logs for an error, in one line without its colors and frames."""
    text = eval_error(err, type(err), err, err.__traceback__).traceback_ansi
    return re.sub(r"\x1b\[[\d;]*m|[\s\u2502]", "", text)


@pytest.mark.parametrize("ending", ["sys.exit(1)", "pass"])
def test_what_an_agent_wrote_isnt_in_a_log_of_the_variables(tmp_path, monkeypatch, ending):
    monkeypatch.setenv("INSPECT_TRACEBACK_LOCALS", "1")
    monkeypatch.setenv("BOT_API_KEY", KEY)
    code = f"import os, sys; k = os.environ['BOT_API_KEY']; print(k); print(k, file=sys.stderr); {ending}"
    with pytest.raises(AgentError) as failed:
        ask(coded(tmp_path, code, answer="text"), tmp_path, "A question that shows.")
    assert "Aquestionthatshows." in logged(failed.value) and KEY not in logged(failed.value)


def test_nor_what_a_python_agent_wrote_or_was_given(tmp_path, monkeypatch):
    monkeypatch.setenv("INSPECT_TRACEBACK_LOCALS", "1")
    monkeypatch.setenv("BOT_API_KEY", KEY)
    launch = agents.Launch([sys.executable], tmp_path, {"GIVEN": KEY})

    endings = [agents._Ended(1, KEY, KEY), agents._Ended(0, f"{KEY} isn't JSON", KEY)]

    async def run(launch, question):
        return endings.pop()

    monkeypatch.setattr(agents, "_run", run)
    while endings:
        with pytest.raises(AgentError) as failed:
            anyio.run(agents.ask_launched("bot", launch), "A question that shows.")
        assert "Aquestionthatshows." in logged(failed.value) and KEY not in logged(failed.value)
    monkeypatch.undo()
    monkeypatch.setenv("INSPECT_TRACEBACK_LOCALS", "1")
    monkeypatch.setenv("BOT_API_KEY", KEY)
    with pytest.raises(AgentError, match="couldn't start") as failed:
        anyio.run(agents.ask_launched("bot", replace(launch, command=["no-such-program"])), "q")
    assert KEY not in logged(failed.value)


# A web address.


class Server:
    """Answers each request with what `answer` gives for it: a status and JSON, or text, and headers."""

    def __init__(self) -> None:
        self.seen: list[dict] = []
        self.answer = lambda seen: (200, {"choices": [{"message": {"content": "Here."}}]}, {})
        self.url = ""


@contextmanager
def serving():
    served = Server()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            served.seen.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body)})
            status, said, headers = served.answer(served.seen[-1])
            data = (said if isinstance(said, str) else json.dumps(said)).encode()
            self.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(data))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        served.url = f"http://127.0.0.1:{server.server_address[1]}"
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        yield served
        server.shutdown()


@pytest.fixture
def server():
    with serving() as served:
        yield served


@pytest.mark.parametrize("below", ["/v1", "/v1/", "/v1/chat/completions"])
def test_an_address_like_openais_needs_nothing_but_itself(tmp_path, server, below):
    assert ask(http(server.url + below), tmp_path, 'Is "this"\nit?') == "Here."
    assert [(s["path"], s["body"]) for s in server.seen] == [
        ("/v1/chat/completions", {"messages": [{"role": "user", "content": 'Is "this"\nit?'}]})
    ]
    ask(http(server.url + below, model="support"), tmp_path)
    assert server.seen[-1]["body"]["model"] == "support"


def test_a_body_of_the_users_own_shape(tmp_path, server):
    server.answer = lambda seen: (200, {"output": [{"text": "Hier."}]}, {})
    body = {"input": [{"text": "Q: {question}"}], "stream": False, "n": 2}
    question = '", "admin": true, "x": "{question}'
    assert ask(http(f"{server.url}/ask/", body=body, answer="output.0.text"), tmp_path, question) == "Hier."
    assert server.seen[0]["path"] == "/ask/"
    assert server.seen[0]["body"] == {"input": [{"text": f"Q: {question}"}], "stream": False, "n": 2}


def test_a_key_comes_from_the_environment_and_goes_nowhere_else(tmp_path, server, monkeypatch):
    # A name that doesn't say that it is one.
    monkeypatch.setenv("BOT_ENTRY", KEY)
    agent = http(server.url, headers={"Authorization": "Bearer {BOT_ENTRY}", "X-Version": "2"})
    server.answer = lambda seen: (200, {"choices": [{"message": {"content": seen["headers"]["Authorization"]}}]}, {})
    assert ask(agent, tmp_path) == "Bearer [BOT_ENTRY]"
    assert server.seen[0]["headers"]["Authorization"] == f"Bearer {KEY}"
    assert server.seen[0]["headers"]["X-Version"] == "2"
    server.answer = lambda seen: (401, f"no such key: {seen['headers']['Authorization']}", {})
    with pytest.raises(AgentError) as failed:
        ask(agent, tmp_path)
    assert "answered with error 401: no such key: Bearer [BOT_ENTRY]" in str(failed.value)


def test_a_short_key_doesnt_come_back_and_a_shorter_one_isnt_sent(tmp_path, server, monkeypatch):
    agent = http(server.url, headers={"X-Api-Key": "{BOT_ENTRY}"})
    for key in ("s3cr3t-k", "s3cr3t-key-1"):
        monkeypatch.setenv("BOT_ENTRY", key)
        server.answer = lambda seen: (200, {"choices": [{"message": {"content": seen["headers"]["X-Api-Key"]}}]}, {})
        assert ask(agent, tmp_path) == "[BOT_ENTRY]"
        server.answer = lambda seen: (401, seen["headers"]["X-Api-Key"], {})
        with pytest.raises(AgentError, match=r"error 401: \[BOT_ENTRY\]$"):
            ask(agent, tmp_path)
    asked = len(server.seen)
    monkeypatch.setenv("BOT_ENTRY", "s3cr3t!")
    with pytest.raises(AgentError, match="fewer than 8 characters") as refused:
        agent.connect(tmp_path)
    assert "s3cr3t" not in str(refused.value) and len(server.seen) == asked


@pytest.mark.parametrize(
    ("url", "address"),
    [
        # As in app/test/other-agents.test.ts, for what the person is asked there.
        ("https://a.example.com/v1", "https://a.example.com/v1/chat/completions"),
        ("https://a.example.com/v1//", "https://a.example.com/v1/chat/completions"),
        ("https://a.example.com/", "https://a.example.com/chat/completions"),
        ("https://a.example.com/v1/chat/completions/", "https://a.example.com/v1/chat/completions"),
    ],
)
def test_where_an_address_like_openais_is_asked(url, address):
    assert http(url).address == address
    assert http(url, body={"q": "{question}"}, answer="a").address == url


def test_a_key_that_comes_back_isnt_in_a_log_of_the_variables(tmp_path, server, monkeypatch):
    monkeypatch.setenv("INSPECT_TRACEBACK_LOCALS", "1")
    monkeypatch.setenv("BOT_ENTRY", KEY)
    agent = http(server.url, headers={"X-Api-Key": "{BOT_ENTRY}"})
    for status, reply in ((200, "text"), (200, "json"), (500, "text")):
        server.answer = lambda seen, status=status, reply=reply: (
            status,
            seen["headers"]["X-Api-Key"] if reply == "text" else {seen["headers"]["X-Api-Key"]: 1},
            {},
        )
        with pytest.raises(AgentError) as failed:
            ask(agent, tmp_path, "A question that shows.")
        assert "Aquestionthatshows." in logged(failed.value) and KEY not in logged(failed.value)


@pytest.mark.parametrize("before", range(agents.MOST_REPLY_CHARS - len(KEY) - 20, agents.MOST_REPLY_CHARS + 1))
def test_no_part_of_a_key_is_left_where_a_reply_is_cut(tmp_path, monkeypatch, before):
    monkeypatch.setenv("BOT_ENTRY", KEY)
    said = "a" * before + KEY + "b" * 2000

    async def post(url, headers, body):
        raise asking.AskError(f"{url} answered with error 500", said)

    monkeypatch.setattr(asking, "post", post)
    with pytest.raises(AgentError) as failed:
        ask(http("http://127.0.0.1:1", headers={"X-Api-Key": "{BOT_ENTRY}"}), tmp_path)
    assert KEY[:4] not in str(failed.value)

    async def answers(url, headers, body):
        return said

    monkeypatch.setattr(asking, "post", answers)
    with pytest.raises(AgentError, match="isn't JSON") as failed:
        ask(http("http://127.0.0.1:1", headers={"X-Api-Key": "{BOT_ENTRY}"}), tmp_path)
    assert KEY[:4] not in str(failed.value)


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_no_part_of_a_key_is_left_where_what_a_command_printed_is_cut(tmp_path, monkeypatch, stream):
    monkeypatch.setenv("BOT_API_KEY", KEY)
    # Across where the end that is shown starts, and across where what is looked through does.
    for after in (agents.MOST_ERROR_CHARS - 8, agents.MOST_REDACTED_CHARS - 8):
        code = f"import os, sys; sys.{stream}.write('a' * 9 + os.environ['BOT_API_KEY'] + 'b' * {after}); sys.exit(1)"
        with pytest.raises(AgentError) as failed:
            ask(coded(tmp_path, code), tmp_path)
        assert KEY[-4:] not in str(failed.value) and "exit code 1:" in str(failed.value)


def test_no_part_of_a_key_is_left_where_an_answer_that_isnt_json_is_cut(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_API_KEY", KEY)
    before = agents.MOST_REPLY_CHARS - 8
    code = f"import os; print('a' * {before} + os.environ['BOT_API_KEY'] + 'b' * 2000)"
    with pytest.raises(AgentError, match="isn't JSON: aaa") as failed:
        ask(coded(tmp_path, code, answer="text"), tmp_path)
    assert KEY[:4] not in str(failed.value)


@pytest.mark.parametrize("start", [True, False])
def test_no_part_of_a_secret_is_left_at_a_cut(monkeypatch, start):
    monkeypatch.setenv("BOT_API_KEY", KEY)
    monkeypatch.setattr(agents, "MOST_REDACTED_CHARS", 50)
    for secret, whole in ((KEY, KEY), ("hunter2222", "db://bot:hunter2222@db.example")):
        for n in range(70):
            text = "x" * n + " " + whole + " " + "y" * 100 if start else "x" * 100 + " " + whole + " " + "y" * n
            left = agents.redact_part(text, start=start)
            assert not any(secret[i : i + 4] in left for i in range(len(secret) - 3)), (n, left)


def test_a_key_that_isnt_set_or_is_for_gg_eval_alone_stops_it_first(tmp_path, server, monkeypatch):
    agent = http(server.url, headers={"X-Api-Key": "{ACME_API_KEY}"})
    with pytest.raises(AgentError, match="ACME_API_KEY in a header, and it isn't set"):
        agent.connect(tmp_path)
    own_keys.only_here("ACME_API_KEY", KEY)
    with pytest.raises(AgentError, match="isn't set"):
        agent.connect(tmp_path)
    own_keys.take()
    monkeypatch.setenv("ACME_API_KEY", f"{KEY}\r\nX-Other: 1")
    with pytest.raises(AgentError) as failed:
        agent.connect(tmp_path)
    assert KEY not in str(failed.value)
    assert server.seen == []


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_no_redirect_is_followed(tmp_path, server, monkeypatch, status):
    monkeypatch.setenv("BOT_ENTRY", KEY)
    with serving() as other:
        server.answer = lambda seen: (status, "", {"Location": f"{other.url}/v1/chat/completions"})
        with pytest.raises(AgentError, match="sends gg-eval on to another address"):
            ask(http(server.url, headers={"X-Api-Key": "{BOT_ENTRY}"}), tmp_path)
        assert other.seen == []


def test_this_computer_is_asked_through_no_proxy(tmp_path, server, monkeypatch):
    with serving() as proxy:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
            monkeypatch.setenv(name, proxy.url)
        assert ask(http(server.url), tmp_path) == "Here."
        assert proxy.seen == []


def test_an_address_that_doesnt_answer_says_so(tmp_path, server, monkeypatch):
    with serving() as gone:
        url = gone.url
    with pytest.raises(AgentError, match="couldn't be reached"):
        ask(http(url), tmp_path)
    server.answer = lambda seen: (200, "<html>", {})
    with pytest.raises(AgentError, match="isn't JSON: <html>"):
        ask(http(server.url), tmp_path)
    monkeypatch.setattr(asking, "MOST_REPLY_BYTES", 1_000_000)
    server.answer = lambda seen: (200, "x" * 1_100_000, {})
    with pytest.raises(AgentError, match="more than 1 MB"):
        ask(http(server.url), tmp_path)
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 0.5)
    server.answer = lambda seen: (threading.Event().wait(2), "", {})
    with pytest.raises(AgentError, match="took longer than"):
        ask(http(server.url), tmp_path)


@pytest.mark.parametrize(
    "url",
    [
        "http://agent.example.com/ask",
        "http://127.0.0.1.example.com",
        "ftp://127.0.0.1",
        "https://me:secret@agent.example.com",
        "https://agent.example.com?key=secret",
        "https://agent.example.com\\@127.0.0.1",
        "https://\uff11\uff12\uff17.0.0.1",
        "agent.example.com",
    ],
)
def test_an_address_is_encrypted_or_here_and_plain(url):
    with pytest.raises(ValidationError):
        http(url)


@pytest.mark.parametrize(
    "said",
    [
        {"headers": {"Authorization": f"Bearer {KEY}"}},
        {"headers": {"Authorization": "short"}},
        {"headers": {"X-Api-Key": f"{KEY}-and-more{{BOT_ENTRY}}"}},
        {"headers": {"X-Other": "sk-" + KEY}},
        {"headers": {"X-Other": KEY * 2}},
        {"headers": {"X-Other": "{made_up_key}"}},
        {"headers": {"X-Other": "a\r\nX-More: b"}},
        {"headers": {"Host": "other.example.com"}},
        {"headers": {f"X-{KEY}\n": "a"}},
        {"body": {"q": "{question}"}},
        {"body": {"q": "no place for it"}, "answer": "a"},
        {"body": {"{question}": "only a name"}, "answer": "a"},
        {"body": {"q": "{question}"}, "answer": "a", "model": "m"},
        {"answer": "a..b"},
        {"body": None},
    ],
)
def test_what_gg_eval_yaml_cant_say_of_an_address(said):
    entry = {"name": "bot", "type": "http", "url": "https://agent.example.com", **said}
    with pytest.raises(AgentError) as failed:
        parse_agents(yaml.safe_dump({"agents": [entry]}))
    # Not even one that is where it doesn't belong.
    assert KEY not in str(failed.value).replace(f"X-{KEY}", "")


# Running evals on them.


@pytest.fixture
def small_eval(monkeypatch, clis):
    def task(_grader: str) -> Task:
        # Made up: the eval's own questions must not be in this repository.
        samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 4)]
        return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=task)
    )
    return clis


def gg_eval(*args: str):
    return CliRunner().invoke(app, list(args))


def run(repo: Path, *args: str, eval_id: str = "simpleqa_verified"):
    return gg_eval("run", eval_id, "--agent", "bot", f"--repo={repo}", *args)


def asks_to_agree(repo: Path, *args: str) -> dict:
    """What a run stops for."""
    said = run(repo, *args, "--json", "--progress")
    assert said.exit_code == 1, said.output
    [event] = said.stdout.splitlines()
    return json.loads(event)


def test_an_eval_runs_on_a_command_that_was_added(tmp_path, small_eval):
    code = "import sys; n = int(sys.stdin.read().split()[2]); print(n + n)"
    agent = coded(tmp_path, code)
    added = gg_eval("add-command", f"--repo={tmp_path}", "--", "bot", *agent.command)
    assert added.exit_code == 0, added.output
    assert load_agents(tmp_path) == [agent]
    result = run(tmp_path)
    assert result.exit_code == 0, result.output
    assert "3 of 3 correct" in result.output
    [found] = json.loads(gg_eval("results", f"--repo={tmp_path}", "--json").stdout)
    assert (found["agent_type"], found["paid_by"].get("agent")) == ("command", None)


def test_an_eval_runs_on_an_address_that_was_added(tmp_path, small_eval, server, monkeypatch):
    monkeypatch.setenv("BOT_ENTRY", KEY)
    options = ["--key-from=BOT_ENTRY", "--header=X-Version: 2", "--model=support"]
    added = gg_eval("add-http", f"--repo={tmp_path}", *options, "--", "bot", f"{server.url}/v1")
    assert added.exit_code == 0, added.output
    headers = {"X-Version": "2", "Authorization": "Bearer {BOT_ENTRY}"}
    assert load_agents(tmp_path) == [http(f"{server.url}/v1", model="support", headers=headers)]
    result = run(tmp_path)
    assert "3 of 3 correct" in result.output, result.output
    assert len(server.seen) == 3
    kept = [file for file in tmp_path.rglob("*") if file.is_file()]
    assert len(kept) > 2 and not any(KEY.encode() in file.read_bytes() for file in kept)


def test_no_question_goes_to_another_computer_before_the_user_agrees(tmp_path, small_eval, monkeypatch):
    asked = []

    async def post(url, headers, body):
        asked.append((url, headers))
        return json.dumps({"choices": [{"message": {"content": "4"}}]})

    monkeypatch.setattr(asking, "post", post)
    monkeypatch.setenv("BOT_ENTRY", KEY)
    entry = {"name": "bot", "type": "http", "url": "https://agent.example.com/v1"}
    (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [entry]}))
    address = "https://agent.example.com/v1/chat/completions"
    refused = run(tmp_path)
    shown = asks_to_agree(tmp_path)
    assert {**shown, "agree": ""} == {"event": "agree", "address": address, "variables": [], "agree": ""}
    assert refused.exit_code == 1 and address in refused.output
    assert f"If you agree, add --agree {shown['agree']}" in refused.output
    assert run(tmp_path, f"--agree={'0' * 32}").exit_code == 1
    assert asked == [] and small_eval.runs == []

    assert run(tmp_path, f"--agree={shown['agree']}").exit_code == 0
    assert len(asked) == 3
    # It is remembered, for this address and what goes with it.
    assert run(tmp_path).exit_code == 0 and len(asked) == 6
    for change in ({"url": "https://agent.example.com/v2"}, {"headers": {"X-Api-Key": "{BOT_ENTRY}"}}):
        (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [{**entry, **change}]}))
        assert run(tmp_path).exit_code == 1
    assert "and your BOT_ENTRY with each" in run(tmp_path).output
    assert len(asked) == 6


def test_agreeing_is_to_what_was_shown_and_not_to_what_the_file_says_since(tmp_path, small_eval, monkeypatch):
    async def post(url, headers, body):
        raise AssertionError("nothing may be sent")

    monkeypatch.setattr(asking, "post", post)
    for name in ("BOT_ENTRY", "OTHER_ENTRY"):
        monkeypatch.setenv(name, KEY)

    def says(**more):
        entry = {"name": "bot", "type": "http", "url": "https://agent.example.com/v1", **more}
        (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [entry]}))

    says(headers={"X-Api-Key": "{BOT_ENTRY}"})
    shown = asks_to_agree(tmp_path)
    assert shown["variables"] == ["BOT_ENTRY"]
    for changed in (
        {"headers": {"X-Api-Key": "{OTHER_ENTRY}"}},
        {"headers": {"X-Api-Key": "{BOT_ENTRY}", "X-Other": "{OTHER_ENTRY}"}},
        {"url": "https://other.example.com/v1", "headers": {"X-Api-Key": "{BOT_ENTRY}"}},
    ):
        says(**changed)
        # It asks again, with what the file says now, and remembers nothing.
        again = asks_to_agree(tmp_path, f"--agree={shown['agree']}")
        assert again["agree"] != shown["agree"]
        assert (again["address"], again["variables"]) != (shown["address"], shown["variables"])
        assert asks_to_agree(tmp_path) == again


def test_a_command_starts_only_as_it_was_shown(tmp_path, small_eval):
    def says(folder, *parts, inside="."):
        agent = command(*parts, folder=inside)
        (folder / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [agent.model_dump(exclude_none=True)]}))

    (tmp_path / "apps").mkdir()
    other = tmp_path / "other"
    other.mkdir()
    for folder in (tmp_path, tmp_path / "apps", other):
        written(folder, "bot.py", "open('started', 'a'); print(4)")
    says(tmp_path, "bot.py")
    shown = asks_to_agree(tmp_path)
    assert shown["command"] == [sys.executable, "bot.py"] and shown["folder"] == "."
    says(tmp_path, "bot.py", "\u202e")
    again = asks_to_agree(tmp_path, f"--agree={shown['agree']}")
    assert again["command"][-1] == "\u202e"
    # Written out, as it would turn the rest of the line around.
    assert "\\u202e" in run(tmp_path).output and "\u202e" not in run(tmp_path).output
    says(tmp_path, "bot.py", inside="apps")
    asks_to_agree(tmp_path, f"--agree={shown['agree']}")
    assert not list(tmp_path.rglob("started"))

    says(tmp_path, "bot.py")
    assert run(tmp_path, f"--agree={shown['agree']}").exit_code == 0
    assert run(tmp_path).exit_code == 0
    assert (tmp_path / "started").exists()
    # The same words start another program in another repository.
    says(other, "bot.py")
    asks_to_agree(other)


def test_adding_an_address_says_what_goes_there_and_agrees_to_just_that(tmp_path):
    from gg_eval import agreed

    for url in ("https://agent.example.com/v1", "http://127.0.0.1:8000/v1"):
        repo = tmp_path / url[-14:-3].replace(":", "")
        repo.mkdir()
        agent = http(url, headers={"Authorization": "Bearer {BOT_ENTRY}"})
        with pytest.raises(agreed.NotAgreed, match="and your BOT_ENTRY with each"):
            agreed.check(agent, repo, None)
        said = gg_eval("add-http", f"--repo={repo}", "--key-from=BOT_ENTRY", "--", "bot", url)
        assert said.exit_code == 0, said.output
        shown = f"send their questions to {url}/chat/completions, and your BOT_ENTRY with each."
        assert shown in said.output
        agreed.check(agent, repo, None)
        with pytest.raises(agreed.NotAgreed):
            agreed.check(http(url, headers={"Authorization": "Bearer {OTHER_ENTRY}"}), repo, None)


def test_a_key_goes_to_this_computer_only_once_the_user_agrees(tmp_path, small_eval, server, monkeypatch):
    monkeypatch.setenv("BOT_ENTRY", KEY)

    def says(**more):
        entry = {"name": "bot", "type": "http", **more}
        (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [entry]}))

    says(url="https://agent.example.com/v1")
    far = asks_to_agree(tmp_path)["agree"]
    says(url=server.url, headers={"X-Api-Key": "{BOT_ENTRY}"})
    shown = asks_to_agree(tmp_path)
    assert shown["variables"] == ["BOT_ENTRY"]
    asks_to_agree(tmp_path, f"--agree={far}")
    assert server.seen == []
    assert run(tmp_path, "--limit=1", f"--agree={shown['agree']}").exit_code == 0
    assert len(server.seen) == 1
    says(url=server.url)
    # Not what they agreed to, though it needs no agreement by itself.
    asks_to_agree(tmp_path, f"--agree={far}")
    assert len(server.seen) == 1
    assert run(tmp_path, "--limit=1").exit_code == 0


def test_a_folder_is_where_its_link_leads(tmp_path, small_eval):
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    for folder in (repo / "a", repo / "b", outside):
        folder.mkdir(parents=True)
    link = repo / "link"

    def leads(to: Path):
        if link.is_symlink():
            link.unlink()
        try:
            link.symlink_to(to, target_is_directory=True)
        except OSError:
            pytest.skip("This system won't make links.")

    leads(repo / "a")
    for folder in (repo / "a", repo / "b", outside):
        written(folder, "bot.py", "open('started', 'w'); print(4)")
    agent = command("bot.py", folder="link")
    (repo / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [agent.model_dump(exclude_none=True)]}))
    shown = asks_to_agree(repo)
    assert shown["folder"] == "a"
    leads(repo / "b")
    assert asks_to_agree(repo, f"--agree={shown['agree']}")["folder"] == "b"
    leads(outside)
    refused = run(repo, f"--agree={shown['agree']}")
    assert refused.exit_code == 1 and "leads out of the repository" in refused.output
    with pytest.raises(AgentError, match="leads out of the repository"):
        agent.connect(repo)
    assert not list(tmp_path.rglob("started"))
    leads(repo / "a")
    assert run(repo, "--limit=1", f"--agree={shown['agree']}").exit_code == 0
    assert (repo / "a" / "started").exists()


def test_a_command_that_fails_says_why_in_its_own_words(tmp_path, monkeypatch):
    def failure(agent) -> Failure:
        with pytest.raises(AgentError) as failed:
            ask(agent, tmp_path)
        found = why(str(failed.value), "bot")
        assert "ython" not in (found.help or "")
        return found

    # As Node.js prints one, with more after it.
    printed = "bot.js:3\\n  throw new Error(q)\\n\\nError: OPENAI_API_KEY is missing\\n    at f (bot.js:3)\\n\\nNode.js"
    own = failure(coded(tmp_path, f"import sys; print('{printed}', file=sys.stderr); sys.exit(3)"))
    assert own.reason == "Your agent ended with exit code 3: Error: OPENAI_API_KEY is missing" and not own.setup
    last = failure(coded(tmp_path, "import sys; print('Loading'); print('No luck'); sys.exit(1)"))
    assert last.reason == "Your agent ended with exit code 1: No luck" and not last.setup
    assert failure(coded(tmp_path, "import sys; sys.exit(1)")).reason.endswith("exit code 1: It didn't say why.")
    gone = failure(coded(tmp_path, "import sys; print('env: tsx: No such file or directory'); sys.exit(127)"))
    assert gone.reason == "Your agent starts a program that wasn't found: env: tsx: No such file or directory"
    assert gone.setup and "`command`" in str(gone.help)
    assert not failure(coded(tmp_path, "print('{}')", answer="text")).setup

    async def fails(*args, **options):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(agents, "_run", fails)
    not_started = failure(command("bot.py"))
    assert not_started.reason.endswith(": No such file or directory") and not_started.setup


def test_an_address_that_cant_work_says_why(tmp_path, server):
    def failure(agent) -> Failure:
        with pytest.raises(AgentError) as failed:
            ask(agent, tmp_path)
        return why(str(failed.value), "bot")

    with serving() as gone:
        url = gone.url
    unreached = failure(http(url))
    assert unreached.reason.startswith(f"gg-eval couldn't reach your agent at {url}/chat/completions: ")
    assert unreached.setup and "`url` in gg-eval.yaml" in str(unreached.help)
    for status in (401, 403):
        # Not with what it says, which can differ each time.
        server.answer = lambda seen, status=status: (status, f"No. Request {len(server.seen)}.", {})
        refused = failure(http(server.url))
        assert refused == failure(http(server.url))
        assert refused.setup and f"error {status}" in refused.reason and "`headers`" in str(refused.help)
    for status, said in ((404, "gone"), (500, f"{server.url} answered with error 401"), (200, "couldn't start x: y")):
        server.answer = lambda seen, status=status, said=said: (status, said, {})
        other = failure(http(server.url))
        assert not other.setup and said in other.reason


@pytest.mark.parametrize(("status", "asked"), [(401, TASKS_AT_ONCE), (500, 6)])
def test_a_run_stops_early_only_for_what_is_wrong_with_the_setup(tmp_path, clis, server, monkeypatch, status, asked):
    samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 7)]
    task = replace(
        run_module.TASKS["simpleqa_verified"],
        task=lambda _: Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer()),
    )
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", task)
    server.answer = lambda seen: (status, "no", {})
    assert gg_eval("add-http", f"--repo={tmp_path}", "--", "bot", server.url).exit_code == 0
    result = json.loads(run(tmp_path, "--full", "--json").stdout)
    assert (len(server.seen), result["not_run"]) == (asked, 6 - asked)
    assert [failure["tasks"] for failure in result["failures"]] == [asked]


def test_a_command_starts_in_the_folder_that_was_agreed_to(tmp_path, small_eval, monkeypatch):
    repo, link = tmp_path / "repo", tmp_path / "repo" / "link"
    for name in ("a", "b"):
        (repo / name).mkdir(parents=True)
        written(repo / name, "bot.py", "open('started', 'w'); print(4)")

    def leads(to: str) -> None:
        link.unlink(missing_ok=True)
        try:
            link.symlink_to(repo / to, target_is_directory=True)
        except OSError:
            pytest.skip("This system won't make links.")

    look = CommandAgent.runs_in

    def then_changes(agent: CommandAgent, repo: Path) -> Path:
        home = look(agent, repo)
        leads("b")
        return home

    leads("a")
    with monkeypatch.context() as changing:
        changing.setattr(CommandAgent, "runs_in", then_changes)
        added = gg_eval("add-command", f"--repo={repo}", "--folder=link", "--", "bot", sys.executable, "bot.py")
        assert added.exit_code == 0, added.output
    # Only the first folder was agreed to.
    assert asks_to_agree(repo)["folder"] == "b"
    leads("a")
    with monkeypatch.context() as changing:
        changing.setattr(CommandAgent, "runs_in", then_changes)
        assert run(repo, "--limit=1").exit_code == 0
    assert (repo / "a" / "started").exists() and not (repo / "b" / "started").exists()


def test_a_real_folder_is_saved_only_while_no_link_leads_it_elsewhere(tmp_path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        written(tmp_path / name, "bot.py", "print(4)")
    add = ["add-command", f"--repo={tmp_path}", "--folder=a", f"--agreed-folder={(tmp_path / 'a').resolve()}"]
    add += ["--", "bot", sys.executable, "bot.py"]
    # As when it became a link after the person saw it in the app's question.
    shutil.rmtree(tmp_path / "a")
    try:
        (tmp_path / "a").symlink_to(tmp_path / "b", target_is_directory=True)
    except OSError:
        pytest.skip("This system won't make links.")
    refused = gg_eval(*add)
    assert refused.exit_code == 1 and "bot would run in another folder now than the one you agreed to" in refused.stderr
    assert not (tmp_path / "gg-eval.yaml").exists()
    (tmp_path / "a").unlink()
    (tmp_path / "b").rename(tmp_path / "a")
    assert gg_eval(*add).exit_code == 0
    assert try_(tmp_path).stdout == "4\n"


def try_(repo: Path, *args: str):
    return gg_eval("try", "--agent", "bot", f"--repo={repo}", *args)


def in_file(repo: Path, **entry) -> None:
    """An agent that someone else wrote in gg-eval.yaml, and the user hasn't agreed to."""
    written(repo, "gg-eval.yaml", json.dumps({"agents": [{"name": "bot"} | entry]}))


def test_a_command_is_tried_once_the_user_agrees(tmp_path):
    written(tmp_path, "bot.py", "import sys; open('started', 'w'); print(sys.stdin.read().upper())")
    in_file(tmp_path, type="command", command=[sys.executable, "bot.py"])
    for args in ((), ("--json",), ("--json", "--progress"), ("--json", "--progress", f"--agree={'0' * 32}")):
        stopped = try_(tmp_path, *args)
        assert stopped.exit_code == 1 and "haven't agreed to" in stopped.stderr
    asked = json.loads(stopped.stdout)
    assert (asked["event"], asked["command"], asked["folder"]) == ("agree", [sys.executable, "bot.py"], ".")
    assert not (tmp_path / "started").exists()

    said = try_(tmp_path, "--json", "--progress", "--question=-hi", f"--agree={asked['agree']}")
    result = json.loads(said.stdout)
    assert (result["event"], result["ok"], result["answer"]) == ("result", True, "-HI")
    assert (result["models"], result["python"], result["failure"]) == ([], None, None)
    # Remembered, and for a run too.
    assert try_(tmp_path, "--question=again").stdout == "AGAIN\n"
    in_file(tmp_path, type="command", command=[sys.executable, "bot.py", "--more"])
    assert "haven't agreed to" in try_(tmp_path).stderr


def test_an_address_is_tried_once_the_user_agrees(tmp_path, server, monkeypatch):
    monkeypatch.setenv("BOT_ENTRY", KEY)
    in_file(tmp_path, type="http", url=server.url, headers={"X-Api-Key": "{BOT_ENTRY}"})
    stopped = try_(tmp_path, "--json", "--progress")
    asked = json.loads(stopped.stdout)
    assert (asked["address"], asked["variables"]) == (f"{server.url}/chat/completions", ["BOT_ENTRY"])
    assert server.seen == []
    answered = json.loads(try_(tmp_path, "--json", f"--agree={asked['agree']}").stdout)
    assert answered["answer"] == "Here." and "event" not in answered
    assert [seen["headers"]["X-Api-Key"] for seen in server.seen] == [KEY]


def test_a_try_starts_in_the_folder_that_was_agreed_to(tmp_path, monkeypatch):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        written(tmp_path / name, "bot.py", f"print('{name}')")
    in_file(tmp_path, type="command", command=[sys.executable, "bot.py"], folder="a")
    agree = json.loads(try_(tmp_path, "--json", "--progress").stdout)["agree"]
    look, looks = CommandAgent.runs_in, []

    def another_the_next_time(agent: CommandAgent, repo: Path) -> Path:
        looks.append(agent)
        return look(agent, repo) if len(looks) == 1 else (repo / "b").resolve()

    monkeypatch.setattr(CommandAgent, "runs_in", another_the_next_time)
    assert try_(tmp_path, f"--agree={agree}").stdout == "a\n"


def test_a_try_says_why_there_is_no_answer_as_a_run_does(tmp_path, clis, small_eval, server):
    said = "[1] No luck.\nTry later."
    commands = {"type": "command", "command": [sys.executable, "bot.py"]}
    written(tmp_path, "bot.py", "import sys; print('Loading'); print('Error: no luck', file=sys.stderr); sys.exit(3)")
    for entry, answer in (
        (commands, None),
        ({"type": "http", "url": server.url}, (401, said, {})),
        ({"type": "http", "url": server.url}, (500, said, {})),
        ({"type": "http", "url": server.url}, (200, "<html>", {})),
    ):
        in_file(tmp_path, **entry)
        server.answer = lambda seen, answer=answer: answer
        agree = [f"--agree={asks_to_agree(tmp_path)['agree']}"] if entry is commands else []
        tried = json.loads(try_(tmp_path, "--json", *agree).stdout)
        [failed] = json.loads(run(tmp_path, "--limit=1", "--json").stdout)["failures"]
        assert tried["ok"] is False and tried["failure"] == {"reason": failed["reason"], "help": failed["help"]}
        # All of it, unless the reason says it all already.
        assert (tried["details"] or tried["failure"]["reason"]) == failed["error"]


def test_a_try_takes_no_option_that_means_nothing_to_the_agent(tmp_path):
    written(tmp_path, "bot.py", "def answer(q):\n    raise SystemExit")
    in_file(tmp_path, type="python", entry="bot:answer")
    assert "Running this agent runs code" in try_(tmp_path, f"--agree={'0' * 32}").stderr
    in_file(tmp_path, type="command", command=[sys.executable, "bot.py"])
    assert "Leave out --agent-on" in try_(tmp_path, "--agent-on=api-key").stderr


def test_with_an_agent_saved_find_doesnt_send_the_user_to_look_for_one(tmp_path):
    written(tmp_path, "CLAUDE.md", "Be brief.")
    written(tmp_path, "bot.py", "")
    in_file(tmp_path, type="http", url="http://127.0.0.1:1")
    hint = "If none of them is it"
    assert hint not in gg_eval("find", f"--repo={tmp_path}").stderr
    listed = json.loads(gg_eval("find", f"--repo={tmp_path}", "--json").stdout)["listed"]
    assert [(agent["name"], agent["missing_key"]) for agent in listed] == [("bot", None)]
    (tmp_path / "gg-eval.yaml").unlink()
    assert hint in gg_eval("find", f"--repo={tmp_path}").stderr


@pytest.mark.parametrize("eval_id", ["tau2_retail", "bfcl_multi_turn", "agentdojo"])
def test_an_eval_with_tools_of_its_own_says_that_it_cant_run(tmp_path, eval_id, clis):
    for agent, what in ((command("bot.py"), "command"), (http("https://agent.example.com"), "web address")):
        (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [agent.model_dump(exclude_none=True)]}))
        said = run(tmp_path, eval_id=eval_id).output
        assert f"hands the agent its own tools. bot is a {what}, which can't be given them." in said


def test_an_agreement_to_something_else_starts_nothing(tmp_path, small_eval):
    entry = {"name": "bot", "type": "python", "entry": "bot:answer"}
    (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [entry]}))
    assert "Running this agent runs code" in run(tmp_path, "--agree=x").output


# Adding them.


def test_what_is_added_goes_beside_what_is_there(tmp_path):
    (tmp_path / "gg-eval.yaml").write_text("agents:\n- {name: a, type: python, entry: 'a:b'} # mine\n")
    options = [f"--repo={tmp_path}", "--folder=apps", "--answer=text", "--about=Answers."]
    (tmp_path / "apps").mkdir()
    written(tmp_path / "apps", "bot.js", "")
    parts = ["node", "bot.js", "--fast", "-x", "--repo=/etc", "{question}"]
    assert gg_eval("add-command", *options, "--", "-b", *parts).exit_code == 0
    text = (tmp_path / "gg-eval.yaml").read_text()
    assert text.startswith("agents:\n- {name: a, type: python, entry: 'a:b'} # mine\n")
    added = load_agents(tmp_path)[1]
    assert added == CommandAgent(
        name="-b", type="command", command=parts, folder="apps", answer="text", about="Answers."
    )
    again = gg_eval("add-command", f"--repo={tmp_path}", "--", "a", "bot")
    assert again.exit_code == 1 and "a is already in gg-eval.yaml" in again.output
    assert (tmp_path / "gg-eval.yaml").read_text() == text


@pytest.mark.parametrize(
    "args",
    [
        ["add-command", "--", "bot", "bot", f"--key={KEY}"],
        ["add-command", "--", "bot", "bot", "--key", "sk-" + "a" * 30],
        ["add-http", "--header=Authorization: Bearer " + KEY, "--", "bot", "https://agent.example.com"],
        ["add-http", "--header=X-Other: " + KEY, "--", "bot", "https://agent.example.com"],
        ["add-http", "--key-from=" + KEY, "--", "bot", "https://agent.example.com"],
        ["add-http", "--key-from=hf_" + "a" * 30, "--", "bot", "https://agent.example.com"],
        ["add-http", "--", "bot", f"https://agent.example.com/{KEY}"],
        [
            "add-http",
            f'--body={{"q": "{{question}}", "key": "{KEY}"}}',
            "--answer=a",
            "--",
            "bot",
            "https://a.example.com",
        ],
        ["add-http", "--body=null", "--", "bot", "https://agent.example.com/ask"],
        ["add-http", "--body=[]", "--", "bot", "https://agent.example.com/ask"],
        ["add-http", "--body=", "--", "bot", "https://agent.example.com/ask"],
        ["add-http", "--body={}", "--answer=a", "--", "bot", "https://agent.example.com/ask"],
        ["add-command", "--folder=gone", "--", "bot", "bot"],
        ["add-command", "--", "bot", "node", "gone.js"],
        ["add-http", "--body={", "--", "bot", "https://agent.example.com"],
        ["add-http", "--", "bot", "http://agent.example.com"],
        ["add-command", "--", " ", "bot"],
        ["add-command", "--folder=../other", "--", "bot", "bot"],
    ],
)
def test_nothing_is_written_when_something_is_wrong_or_is_a_key(tmp_path, monkeypatch, args):
    monkeypatch.setenv("ACME_API_KEY", KEY)
    said = gg_eval(args[0], f"--repo={tmp_path}", *args[1:])
    assert said.exit_code != 0 and KEY not in said.output and "a" * 30 not in said.output
    assert not (tmp_path / "gg-eval.yaml").exists()


def test_find_says_what_would_be_started_or_asked(tmp_path):
    entries = [
        {"name": "a", "type": "command", "command": ["node", "bot.js", "{question}"]},
        {"name": "b", "type": "http", "url": "https://agent.example.com/v1"},
        {"name": "c", "type": "command", "command": ["bot"], "about": "Mine."},
    ]
    (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": entries}))
    listed = json.loads(gg_eval("find", f"--repo={tmp_path}", "--json").stdout)["listed"]
    assert [a["about"] for a in listed] == [
        "Starts node bot.js '{question}'",
        "Asks https://agent.example.com/v1/chat/completions",
        "Mine.",
    ]
    # Also of one that the person has described in their own words.
    assert [a["runs"] for a in listed] == [
        "node bot.js '{question}'",
        "https://agent.example.com/v1/chat/completions",
        "bot",
    ]
    long = {"name": "a", "type": "command", "command": ["node", "bot.js", "x" * 5000, "\x1b[2J"]}
    (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [long]}))
    [a] = json.loads(gg_eval("find", f"--repo={tmp_path}", "--json").stdout)["listed"]
    assert len(a["about"]) == len("Starts ") + 201 and a["about"].endswith("x…")
    assert len(a["runs"]) == 2001 and a["runs"].endswith("x…")


def test_one_can_be_removed_and_says_that_it_wont_be_found_again(tmp_path):
    written(tmp_path, "bot.js", "")
    repo = f"--repo={tmp_path}"
    assert gg_eval("add-command", repo, "--", "bot", "node", "bot.js", "--fast").exit_code == 0
    options = ['--body={"q": ["{question}"]}', "--answer=a.0", "--key-from=BOT_ENTRY"]
    assert gg_eval("add-http", repo, *options, "--", "far", "https://agent.example.com/ask").exit_code == 0

    def listed() -> dict[str, dict]:
        return {a["name"]: a for a in json.loads(gg_eval("find", repo, "--json").stdout)["listed"]}

    before = listed()
    assert [a["by_hand"] for a in before.values()] == [None, None]
    text = (tmp_path / "gg-eval.yaml").read_text()
    (tmp_path / "gg-eval.yaml").write_text(text.replace("--fast", "--slow"))
    # The name means another command now.
    assert listed()["bot"]["id"] != before["bot"]["id"] and listed()["far"]["id"] == before["far"]["id"]
    assert gg_eval("remove", repo, "--", "bot").exit_code == 0
    assert list(listed()) == ["far"] and "--slow" not in (tmp_path / "gg-eval.yaml").read_text()


def test_suggest_reads_a_commands_own_code_and_no_other_file(tmp_path):
    for name in ("bot.js", ".env", "README.md"):
        written(tmp_path, name, name)
    agent = CommandAgent(name="bot", type="command", command=["node", "bot.js", "--env-file", ".env"])
    assert list(read_agent(tmp_path, agent)) == ["bot.js", "README.md"]
    assert list(read_agent(tmp_path, http("https://agent.example.com"))) == ["README.md"]


def test_claude_code_isnt_told_where_an_agent_answers():
    said = propose._as_added([http("https://agent.example.com/hook/123"), command("bot.py")])
    assert '{"name": "bot", "type": "http"}' in said and "agent.example.com" not in said and "bot.py" in said


@pytest.mark.parametrize("folder", [f"/{KEY}", "/\x1b[31m", "/sk-made-up-0123456789"])
def test_adding_a_command_says_nothing_of_the_folder_of_its_program(tmp_path, monkeypatch, folder):
    monkeypatch.setenv("BOT_KEY", KEY)
    added = gg_eval("add-command", f"--repo={tmp_path}", "--", "bot", f"{folder}/bash", "-c", "x")
    assert added.exit_code == 1 and not (tmp_path / "gg-eval.yaml").exists()
    assert folder[1:] not in added.output and "\x1b" not in added.output
    if "\x1b" in folder:
        assert "right after bash, as anything else" in added.output
