import asyncio
import os
import subprocess
import sys
import sysconfig
import time
import venv
from pathlib import Path

import anyio
import psutil
import pytest
from inspect_ai.util._concurrency import init_concurrency

from gg_eval import agents
from gg_eval.agents import AgentError, LangGraphAgent, PythonAgent, _interpreter, claude_files, load_agent, redact


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def ask(repo: Path, entry: str, question: str = "héllo", python: str | None = sys.executable) -> str:
    agent = PythonAgent(name="a", type="python", entry=entry, python=python)

    async def once() -> str:
        return (await agent.connect(repo)(question)).text

    return asyncio.run(once())


def test_python_agent_may_print_and_have_modules_named_like_ours(tmp_path):
    code = "import catalog\ndef answer(q):\n    print('thinking')\n    return catalog.PREFIX + q\n"
    write(tmp_path, {"cli.py": code, "catalog.py": "PREFIX = 'you said '\n"})
    assert ask(tmp_path, "cli:answer") == "you said héllo"


def test_one_that_takes_too_long_is_ended(tmp_path, monkeypatch):
    code = """import os, pathlib, time
def answer(q):
    pathlib.Path("pid").write_text(str(os.getpid()))
    print("x" * 1_000_000)
    time.sleep(60)
"""
    write(tmp_path, {"bot.py": code})
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 5)
    began = time.monotonic()
    with pytest.raises(AgentError, match="a took longer than 5 seconds to answer."):
        ask(tmp_path, "bot:answer")
    assert time.monotonic() - began < 30
    assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))


def test_no_more_run_at_once_than_inspect_lets_programs(tmp_path, monkeypatch):
    code = """import pathlib, time, uuid
def answer(q):
    began = time.time()
    time.sleep(0.5)
    pathlib.Path(uuid.uuid4().hex).with_suffix(".ran").write_text(f"{began} {time.time()}")
    return q
"""
    write(tmp_path, {"bot.py": code})
    monkeypatch.setattr(agents.inspects, "default_max_subprocesses", lambda: 2)
    # As each eval does, since a limit stays as it was first set.
    init_concurrency()
    ask_ = PythonAgent(name="a", type="python", entry="bot:answer", python=sys.executable).connect(tmp_path)

    async def many() -> None:
        await asyncio.gather(*(ask_("q") for _ in range(6)))

    asyncio.run(many())
    ran = [tuple(map(float, file.read_text().split())) for file in tmp_path.glob("*.ran")]
    at_once = [sum(began <= when < ended for began, ended in ran) for when, _ in ran]
    assert len(ran) == 6 and max(at_once) == 2


def test_the_start_of_a_long_error_is_kept(tmp_path):
    write(tmp_path, {"bot.py": "def answer(q):\n    raise ValueError('no luck ' + 'x' * 5000)\n"})
    with pytest.raises(AgentError, match=r'^a failed:\n  File ".*bot\.py", line 2, in answer\nValueError: no luck xxx'):
        ask(tmp_path, "bot:answer")


def test_lines_that_end_as_on_windows_are_plain_ones_in_an_error(tmp_path):
    write(tmp_path, {"bot.py": "def answer(q):\n    raise ValueError('no luck\\r\\nat all\\r\\n')\n"})
    with pytest.raises(AgentError) as failed:
        ask(tmp_path, "bot:answer")
    assert "ValueError: no luck\nat all" in str(failed.value) and "\r" not in str(failed.value)


@pytest.mark.parametrize(("ends", "printed"), [("\n", "\n"), ("\n", "\r\n"), ("\r\n", "\r\n"), ("\r\n", "\r\r\n")])
def test_a_secret_of_several_lines_is_left_out_however_they_end(ends, printed):
    lines = ["made-up-line-one", "made-up-line-two"]
    text = agents.for_an_error(f"ValueError: {printed.join(lines)}", {"MADE_UP_SECRET": ends.join(lines)})
    assert text == "ValueError: [MADE_UP_SECRET]"


def test_every_line_end_that_an_agent_prints_is_made_a_plain_one():
    assert agents.for_an_error("one\r\ntwo\r\r\nthree\nfour", {}) == "one\ntwo\nthree\nfour"
    # In no time, though there is no line end after them.
    assert len(agents.for_an_error("x" + "\r" * 199_000 + "x", {})) == agents.MOST_ERROR_CHARS


def test_one_that_cant_be_started_is_an_error_of_the_agents(tmp_path, monkeypatch):
    async def refused(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    write(tmp_path, {"bot.py": "def answer(q):\n    return q\n"})
    monkeypatch.setattr(anyio, "open_process", refused)
    with pytest.raises(AgentError, match="^a couldn't start: .*Permission denied"):
        ask(tmp_path, "bot:answer")


def test_an_exit_that_is_missed_isnt_waited_for_without_end(tmp_path, monkeypatch):
    """asyncio can miss one, and then says that the program still runs."""
    write(tmp_path, {"bot.py": "import time\ndef answer(q):\n    time.sleep(60)\n"})
    open_process = anyio.open_process

    class Lost:
        def __init__(self, process):
            self.process = process

        def __getattr__(self, name):
            return getattr(self.process, name)

        @property
        def returncode(self):
            return None

        async def wait(self):
            await anyio.sleep_forever()

        async def aclose(self):
            with anyio.CancelScope(shield=True):
                await anyio.sleep(30)

    async def lost(*args, **kwargs):
        return Lost(await open_process(*args, **kwargs))

    monkeypatch.setattr(anyio, "open_process", lost)
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 1)
    monkeypatch.setattr(agents.inspects, "LOST_SUBPROCESS_WAIT_TIMEOUT", 1)
    began = time.monotonic()
    with pytest.raises(AgentError, match="took longer than 1 seconds"):
        ask(tmp_path, "bot:answer")
    assert time.monotonic() - began < 15


def test_more_than_a_pipe_holds_goes_both_ways(tmp_path):
    write(tmp_path, {"bot.py": "def answer(q):\n    print('x' * 1_000_000)\n    return q\n"})
    assert ask(tmp_path, "bot:answer", "é" * 1_000_000) == "é" * 1_000_000


def test_async_python_agent(tmp_path):
    write(tmp_path, {"bot.py": "async def answer(q):\n    return q.upper()\n"})
    assert ask(tmp_path, "bot:answer") == "HÉLLO"


def test_python_agent_may_start_worker_processes(tmp_path):
    code = """
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

def shout(q):
    return q.upper()

def answer(q):
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
        return pool.submit(shout, q).result()
"""
    write(tmp_path, {"bot.py": code})
    assert ask(tmp_path, "bot:answer") == "HÉLLO"


def test_an_agent_is_not_told_to_use_gg_evals_own_environment(tmp_path, monkeypatch):
    code = "import os\ndef answer(q):\n    return ' '.join(f'{n}={os.environ.get(n)}' for n in q.split())\n"
    write(tmp_path, {"bot.py": code})
    names = "VIRTUAL_ENV UV_PROJECT_ENVIRONMENT"
    for name in names.split():
        monkeypatch.setenv(name, sys.prefix)
    assert ask(tmp_path, "bot:answer", names) == "VIRTUAL_ENV=None UV_PROJECT_ENVIRONMENT=None"
    # The user's own environment is theirs to pass on.
    for name in names.split():
        monkeypatch.setenv(name, str(tmp_path))
    assert ask(tmp_path, "bot:answer", names) == f"VIRTUAL_ENV={tmp_path} UV_PROJECT_ENVIRONMENT={tmp_path}"


def pythons(repo: Path, monkeypatch, *theirs: Path, python: str | None = None) -> list[str]:
    """The environment that an agent runs in and the `python` that it finds, with gg-eval's own first on PATH, where
    `uv run` puts it, and then these folders."""
    monkeypatch.setenv("PATH", os.pathsep.join([sysconfig.get_path("scripts"), *map(str, theirs)]))
    code = "import shutil, sys\ndef answer(q):\n    return f'{sys.prefix}|{shutil.which(\"python\")}'\n"
    write(repo, {"bot.py": code})
    return ask(repo, "bot:answer", python=python).split("|")


def a_python(folder: Path) -> Path:
    venv.create(folder, symlinks=sys.platform != "win32")
    return folder / ("Scripts" if sys.platform == "win32" else "bin")


def unusable(folder: Path, python3: str = "exit 9", python: str = "echo False") -> Path:
    """Without others given, one that only says how to get Python, and one that is too old."""
    folder.mkdir()
    for name, does in {"python3": python3, "python": python}.items():
        file = folder / (f"{name}.bat" if sys.platform == "win32" else name)
        file.write_text(f"@{does}\n" if sys.platform == "win32" else f"#!/bin/sh\n{does}\n")
        file.chmod(0o755)
    return folder


@pytest.fixture
def started(monkeypatch) -> list[str]:
    """The programs started to see whether they can run an agent."""
    run, programs = subprocess.run, []
    monkeypatch.setattr(subprocess, "run", lambda command, **how: programs.append(command[0]) or run(command, **how))
    return programs


@pytest.mark.parametrize("python", [None, "python"])
def test_an_agent_runs_on_the_users_own_python(tmp_path, monkeypatch, python):
    theirs = a_python(tmp_path / "theirs")
    prefix, child = pythons(tmp_path, monkeypatch, theirs, python=python)
    assert Path(prefix).samefile(tmp_path / "theirs")
    assert Path(child).parent == theirs


def test_one_that_cannot_run_an_agent_is_passed_over(tmp_path, monkeypatch, started):
    bad, theirs = unusable(tmp_path / "bad"), a_python(tmp_path / "theirs")
    prefix, _ = pythons(tmp_path, monkeypatch, bad, bad, theirs)
    assert Path(prefix).samefile(tmp_path / "theirs")
    assert [Path(program).parent for program in started] == [bad, bad, theirs]


def test_gg_evals_own_python_is_the_last_resort(tmp_path, monkeypatch):
    bad = unusable(tmp_path / "bad")
    prefix, child = pythons(tmp_path, monkeypatch, bad)
    assert Path(prefix).samefile(sys.prefix)
    assert Path(child).parent == bad


def test_pythons_that_hang_are_given_up_on_together(tmp_path, monkeypatch, started):
    monkeypatch.setattr(agents, "PYTHON_TIMEOUT_S", 0.5)
    monkeypatch.setattr(agents, "PYTHONS_TIMEOUT_S", 1)
    hangs = r"%SystemRoot%\System32\ping -n 5 127.0.0.1 >nul" if sys.platform == "win32" else "exec /bin/sleep 5"
    prefix, _ = pythons(tmp_path, monkeypatch, *(unusable(tmp_path / name, hangs, hangs) for name in "abc"))
    assert Path(prefix).samefile(sys.prefix)
    assert 1 <= len(started) <= 2


@pytest.mark.parametrize("python", [None, "python"])
def test_a_graphs_own_path_decides_its_python(tmp_path, monkeypatch, python):
    bad, theirs = unusable(tmp_path / "bad"), a_python(tmp_path / "theirs")
    monkeypatch.setenv("PATH", sysconfig.get_path("scripts"))
    env = f"PATH=${{PATH}}{os.pathsep}{theirs}{os.pathsep}{bad}\n"
    write(tmp_path, {"langgraph.json": '{"graphs": {"a": "bot.py:graph"}, "env": ".env"}', ".env": env})
    agent = LangGraphAgent(name="a", type="langgraph", graph="a", with_tools="bot:make", python=python)
    launch = agent.with_tools_launch(tmp_path, lambda: None)
    assert Path(launch.command[0]).parent == theirs
    assert launch.environment()["PATH"].endswith(f"{theirs}{os.pathsep}{bad}")
    assert sysconfig.get_path("scripts") not in launch.environment()["PATH"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS has a python3 that opens a window")
def test_apples_python_is_not_started_without_its_developer_tools(tmp_path, started):
    env = {"PATH": "/usr/bin", "DEVELOPER_DIR": str(tmp_path)}
    agent, launch = PythonAgent(name="a", type="python", entry="bot:answer"), agents.Launch([], tmp_path, env)
    assert _interpreter(agent, tmp_path, launch) == sys.executable
    assert started == ["/usr/bin/xcode-select"]


def test_python_agent_that_raises(tmp_path):
    write(tmp_path, {"bot.py": "def answer(q):\n    raise RuntimeError('no key')\n"})
    with pytest.raises(AgentError, match="no key"):
        ask(tmp_path, "bot:answer")


def test_python_agent_must_return_text(tmp_path):
    write(tmp_path, {"bot.py": "def answer(q):\n    return {'text': q}\n"})
    with pytest.raises(AgentError, match="returned dict, not text"):
        ask(tmp_path, "bot:answer")


def test_claude_files_are_the_instructions_without_settings(tmp_path):
    kept = {"CLAUDE.md": "a", ".claude/agents/x.md": "b", ".claude/skills/s/SKILL.md": "c"}
    write(tmp_path, kept | {".claude/settings.json": "{}", ".claude/settings.local.json": "{}", "main.py": ""})
    assert claude_files(tmp_path) == {name: text.encode() for name, text in kept.items()}


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_claude_files_outside_the_repository_are_left_out(tmp_path):
    write(tmp_path, {"secret": "s", "repo/CLAUDE.md": "a"})
    (tmp_path / "repo/.claude/skills").mkdir(parents=True)
    (tmp_path / "repo/.claude/skills/link").symlink_to(tmp_path / "secret")
    assert list(claude_files(tmp_path / "repo")) == ["CLAUDE.md"]


def test_load_agent(tmp_path):
    write(tmp_path, {"gg-eval.yaml": "agents: [{name: bot, type: python, entry: 'bot:answer'}]"})
    assert load_agent(tmp_path, "bot").name == "bot"
    with pytest.raises(AgentError, match="It has: bot"):
        load_agent(tmp_path, "other")


def test_two_agents_with_one_name_are_refused(tmp_path):
    bot = "{name: bot, type: python, entry: 'bot:answer'}"
    write(tmp_path, {"gg-eval.yaml": f"agents: [{bot}, {bot}]"})
    with pytest.raises(AgentError, match="More than one agent is called bot."):
        load_agent(tmp_path, "bot")


NO_LIST = "The file has to have `agents:` with a list of agents under it, and nothing else."
NOT_A_LIST = "`agents` has to be a list, with each agent as `- name: my-agent` and its other fields."
KEY, OTHER_KEY = "sk-made-up-0123456789", "made-up-value-of-another-form"
IN_A_SCRIPT = "Put that in a script, and start the script by its file"
COMMANDS = [
    (
        "sh",
        "-c, x",
        "needs a file in your repository right after sh, as anything else could run the question as code. Put the"
        " options in a script, or start the program by its file",
    ),
    ("ssh", "box", f"can't start ssh. {IN_A_SCRIPT}"),
    ("env", "ssh", f"can't start ssh. {IN_A_SCRIPT}"),
    ("env", "-i", "doesn't say what env starts"),
    (
        "env",
        "bot, '{question}'",
        "can't have {question} after env, which starts another program with it. Leave it out, and the question comes on"
        " standard input",
    ),
]
GRAPH = LangGraphAgent.model_fields["graph"].description
NO_TYPE = "bot: `type` has to be one of python, langgraph, claude-code, command, http."


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        (
            "agents: [{name: bot, type: python, function: 'bot:answer'}]",
            [
                "bot: `entry` is missing (module:function, taking the question and returning text).",
                "bot: `function` isn't a field of a python agent. It can have name, type, folder, python, python_path,"
                " about, uses_model, with_tools, entry.",
            ],
        ),
        (
            'agents: [{type: claude-code, web: made-up-value, 3: a, "\\e[1mb": made-up-value}]',
            [
                "Agent 1 in the list: `name` is missing.",
                "Agent 1 in the list: `web` has to be true or false.",
                "Agent 1 in the list: `3` isn't a field of a claude-code agent. It can have name, type, model, web,"
                " about.",
                "Agent 1 in the list: its field 4 isn't a field of a claude-code agent. It can have name, type, model,"
                " web, about.",
            ],
        ),
        (
            "agents: [{name: bot, type: python, entry: made-up-value, folder: ../a, python_path: [1], about: [a]}]",
            [
                "bot: `folder` must be a folder inside the repository.",
                "bot: part 1 of `python_path` has to be text.",
                "bot: `about` has to be text.",
                "bot: `entry` isn't written as it has to be (module:function, taking the question and returning text).",
            ],
        ),
        (
            "agents: [{name: bot, type: python, entry: 'a:b', python_path: [..]}]",
            ["bot: python_path must be folders inside the repository."],
        ),
        (
            "agents: [{name: bot, type: command, command: node bot.js}, {name: b, type: command, command: []}]",
            [
                "bot: `command` has to be a list.",
                "b: `command` has to be a list that starts with a program, such as [node, bot.js].",
            ],
        ),
        (
            "agents: [{name: bot, type: http, url: 'https://a.example.com', headers: {Authorization: made-up-value}}]",
            [
                "bot: the header Authorization has to name the environment variable that its key is in, such as"
                " `Bearer {MY_API_KEY}`. A key doesn't belong in gg-eval.yaml.",
            ],
        ),
        ("agents: [{name: bot, type: made-up-value}]", [NO_TYPE]),
        ("agents: [{name: bot}]", [NO_TYPE]),
        ("agents: [made-up-value]", ["Agent 1 in the list: has to have fields, such as `name: my-agent`."]),
        ("agents: {bot: {type: python}}", [NOT_A_LIST]),
        ("agents: !!set {bot: null}", [NOT_A_LIST]),
        # A name that could be a key isn't shown, nor is a field's.
        (
            f"agents: [{{name: bot, type: claude-code}}, {{name: {KEY}}}]",
            [NO_TYPE.replace("bot", "Agent 2 in the list")],
        ),
        (f"agents: [{{name: {OTHER_KEY}}}]", [NO_TYPE.replace("bot", "Agent 1 in the list")]),
        (
            f"agents: [{', '.join(f'{{name: {name}, type: claude-code}}' for name in (KEY, 'a', 'b', 'b', KEY, 'a'))}]",
            ["More than one agent is called a, b, and agents 1 and 5 in the list have the same name."],
        ),
        (
            f"agents: [{{name: bot, type: claude-code, {KEY}: 1}}]",
            ["bot: its field 3 isn't a field of a claude-code agent. It can have name, type, model, web, about."],
        ),
        (
            f"agents: [{{name: bot, type: http, url: 'https://a.example.com', headers: {{{KEY}: '{{a}}'}}}}]",
            ["bot: one of `headers` has a name that looks like a key."],
        ),
        (
            "agents: [{name: bot, type: command, command: !!set {1: null}}]",
            ["bot: part 1 of `command` has to be text."],
        ),
        # Nor is the folder that a program is in, which can have a key or act on a terminal.
        *(
            (
                f"agents: [{{name: bot, type: command, command: ['{folder}/{program}', {rest}]}}]".replace("'", '"'),
                [f"bot: `command` {problem}."],
            )
            for folder in (f"/{KEY}", "/\\e[31m")
            for program, rest, problem in COMMANDS
        ),
        # Each mistake has its own line, also where two are alike.
        (
            "agents: [{name: bot, type: langgraph}, {name: bot, type: langgraph}]",
            [f"bot (agent {n} in the list): `graph` is missing ({GRAPH})." for n in (1, 2)],
        ),
        (
            "agents: [{name: bot, type: command, command: [node, 1, a, 2]}]",
            ["bot: part 2 of `command` has to be text.", "bot: part 4 of `command` has to be text."],
        ),
        (
            "agents: [{name: bot, type: http, url: 'https://a.example.com', answer: a,"
            " headers: {A: b, 3: 4, 2026-01-01: a},"
            " body: {q: '{question}', dict: {list: [a, 2026-01-01], b: 2026-01-01}}}]",
            [
                "bot: part 2.1.2 of `body` has to be something that JSON has, so a date goes in quotes.",
                "bot: part 2.2 of `body` has to be something that JSON has, so a date goes in quotes.",
                "bot: the name of part 2 of `headers` has to be text.",
                "bot: part 2 of `headers` has to be text.",
                "bot: the name of part 3 of `headers` has to be text.",
            ],
        ),
        ("agent: []", [NO_LIST]),
        ("", [NO_LIST]),
    ],
)
def test_a_mistake_in_the_file_is_told_in_plain_words(tmp_path, monkeypatch, text, wrong):
    monkeypatch.setenv("BOT_KEY", OTHER_KEY)
    write(tmp_path, {"gg-eval.yaml": text})
    with pytest.raises(AgentError) as failed:
        load_agent(tmp_path, "bot")
    assert str(failed.value) == "gg-eval.yaml has something to put right:\n\n" + "\n".join(f"  {w}" for w in wrong)


def test_what_a_check_says_of_a_field_is_looked_at_too(tmp_path, monkeypatch):
    monkeypatch.setattr(agents.asking, "command_problem", lambda command: f"can't start {command[0]}")
    write(tmp_path, {"gg-eval.yaml": f"agents: [{{name: bot, type: command, command: [{KEY}]}}]"})
    with pytest.raises(AgentError, match="bot: `command` isn't written as it has to be") as failed:
        load_agent(tmp_path, "bot")
    assert KEY not in str(failed.value)


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("agents:\n  - headers: a: KEY", "line 2, column 15: mapping values are not allowed here"),
        ("agents: [{name: KEY", "line 1, column 38: expected ',' or '}', but got '<stream end>'"),
        ("agents: *KEY", "line 1, column 9"),
        ("agents: !KEY a", "line 1, column 9"),
    ],
)
def test_a_file_that_isnt_yaml_is_told_of_without_what_is_in_it(tmp_path, text, wrong):
    write(tmp_path, {"gg-eval.yaml": text.replace("KEY", KEY)})
    with pytest.raises(AgentError) as failed:
        load_agent(tmp_path, "bot")
    assert str(failed.value) == f"gg-eval.yaml isn't valid YAML at {wrong}."


def test_secrets_are_taken_out_of_what_an_agent_wrote(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH", "made-up-auth-value")
    monkeypatch.setenv("DB_PWD", "made-up-pwd-value")
    monkeypatch.setenv("EDITOR_NAME", "not-a-secret-value")
    said = "auth made-up-auth-value pwd made-up-pwd-value editor not-a-secret-value at postgres://bot:hunter2222@db.example/x"
    assert redact(said, {"MY_API_KEY": "made-up-key-value"}) == (
        "auth [SERVICE_AUTH] pwd [DB_PWD] editor not-a-secret-value at postgres://bot:[password]@db.example/x"
    )
    assert redact("see https://example.com/a:b and key made-up-key-value", {"MY_API_KEY": "made-up-key-value"}) == (
        "see https://example.com/a:b and key [MY_API_KEY]"
    )
    assert redact("redis://:p/ss@w0rd@cache:6379/0 then http://host:8080/path") == (
        "redis://:[password]@cache:6379/0 then http://host:8080/path"
    )
    assert redact('{"docs":"https://example.com/a","db":"postgres://bot:hunter2222@db.example/x"}') == (
        '{"docs":"https://example.com/a","db":"postgres://bot:[password]@db.example/x"}'
    )


def test_a_long_run_of_text_is_redacted_quickly():
    import time

    began = time.monotonic()
    assert redact("a-" * 500_000) == "a-" * 500_000
    assert redact("x://" + "a-" * 500_000 + ":" + "@" * 10) == "x://" + "a-" * 500_000 + ":[password]@"
    assert time.monotonic() - began < 0.5


def test_only_the_end_of_a_long_error_is_redacted(tmp_path, monkeypatch):
    from gg_eval import agents

    seen = []
    monkeypatch.setattr(agents, "redact", lambda text, env=None: seen.append(len(text)) or text)
    write(tmp_path, {"bot.py": "def answer(q):\n    raise RuntimeError('a' * 1_000_000)\n"})
    with pytest.raises(AgentError, match="aaaa"):
        ask(tmp_path, "bot:answer")
    assert seen == [agents.MOST_REDACTED_CHARS]
