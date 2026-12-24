import asyncio
import sys
import time
from pathlib import Path

import psutil
import pytest
from pydantic import ValidationError

from gg_eval import agents
from gg_eval.agents import AgentError, PythonAgent, claude_files, load_agent, redact


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def ask(repo: Path, entry: str, question: str = "héllo") -> str:
    agent = PythonAgent(name="a", type="python", entry=entry, python=sys.executable)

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
    with pytest.raises(TimeoutError):
        ask(tmp_path, "bot:answer")
    assert time.monotonic() - began < 30
    assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))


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
    with pytest.raises(ValidationError, match="more than one agent is called bot"):
        load_agent(tmp_path, "bot")


def test_a_mistyped_field_is_refused(tmp_path):
    write(tmp_path, {"gg-eval.yaml": "agents: [{name: c, type: claude-code, model: m, wbe: true}]"})
    with pytest.raises(ValidationError, match="wbe"):
        load_agent(tmp_path, "c")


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
