"""Agents that a command starts, or that answer at a web address."""

import json
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anyio
import psutil
import pytest
import yaml
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from pydantic import ValidationError
from typer.testing import CliRunner

from gg_eval import agents, asking, own_keys, propose
from gg_eval import run as run_module
from gg_eval.agents import AgentError, CommandAgent, HttpAgent, load_agents, parse_agents
from gg_eval.cli import app
from gg_eval.suggest import read_agent

KEY = "made-up-key-0123456789"
ECHO = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
FIRST = "import sys; sys.stdout.buffer.write(sys.argv[-1].encode())"


def command(*parts: str, **more) -> CommandAgent:
    return CommandAgent(name="bot", type="command", command=[sys.executable, *parts], **more)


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
    assert ask(command("-c", ECHO), tmp_path, question) == question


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


@pytest.mark.parametrize(
    "parts",
    [
        ["sh", "-c", "bot {question}"],
        ["env", "bash", "-lc", "bot {question}"],
        ["python", "-c{question}"],
        ["node", "--eval={question}"],
        ["cmd.exe", "/c", "bot", "{question}"],
        [r"C:\Windows\System32\PowerShell.exe", "bot.ps1", "{question}"],
        ["ssh", "box", "bot", "{question}"],
        ["{question}"],
        [],
        [" "],
    ],
)
def test_a_question_is_never_put_where_it_would_be_code(parts):
    with pytest.raises(ValidationError):
        CommandAgent(name="bot", type="command", command=parts)


@pytest.mark.parametrize("parts", [["sh", "-c", 'bot "$1"', "sh", "{question}"], ["sh", "-c", "bot | tail -1"]])
def test_a_shell_that_the_user_asks_for_is_theirs_to_use(parts):
    assert CommandAgent(name="bot", type="command", command=parts).command == parts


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


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such scripts")
def test_a_program_in_the_repository_is_found_from_its_folder(tmp_path):
    (tmp_path / "apps").mkdir()
    (tmp_path / "apps" / "bot").write_text("#!/bin/sh\ncat\n")
    (tmp_path / "apps" / "bot").chmod(0o755)
    assert ask(CommandAgent(name="bot", type="command", command=["./bot"], folder="apps"), tmp_path, "hi") == "hi"


def test_a_python_program_reads_and_writes_utf_8_on_windows_too(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    said = ["-c", "import os; print(os.environ['PYTHONIOENCODING'])"]
    assert ask(command(*said), tmp_path) == "utf-8"
    monkeypatch.setenv("PYTHONIOENCODING", "latin-1")
    assert ask(command(*said), tmp_path) == "latin-1"


def test_an_answer_can_be_a_field_of_json(tmp_path):
    code = "import json, sys; print(json.dumps({'steps': [{'text': 'é ' + sys.stdin.read()}], 'n': 4, 'none': None}))"
    assert ask(command("-c", code, answer="steps.0.text"), tmp_path, "q") == "é q"
    for path, why in {
        "text": "has no `text`",
        "steps.1.text": "has no `steps.1.text`",
        "n": "`n` in its answer is int, not text",
        "none": "is empty",
    }.items():
        with pytest.raises(AgentError, match=why):
            ask(command("-c", code, answer=path), tmp_path)
    with pytest.raises(AgentError, match="isn't JSON: thinking"):
        ask(command("-c", "print('thinking')", answer="text"), tmp_path)


def test_a_command_that_fails_says_why_without_a_key(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_API_KEY", KEY)
    code = "import os, sys; print('no luck with', os.environ['BOT_API_KEY'], file=sys.stderr); sys.exit(3)"
    with pytest.raises(AgentError) as failed:
        ask(command("-c", code), tmp_path)
    assert "It ended with exit code 3:\nno luck with [BOT_API_KEY]" in str(failed.value)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    assert ask(command("-c", "import os; print(os.environ['OPENAI_API_KEY'])"), tmp_path) == "[OPENAI_API_KEY]"


def test_a_command_that_cant_start_says_so(tmp_path):
    with pytest.raises(AgentError, match="no-such-bot, which isn't a program"):
        CommandAgent(name="bot", type="command", command=["no-such-bot"]).connect(tmp_path)
    with pytest.raises(AgentError, match="isn't a folder"):
        command(folder="gone").connect(tmp_path)
    with pytest.raises(AgentError, match="too long for an argument"):
        ask(command("-c", FIRST, "{question}"), tmp_path, "a" * 5_000_000)


def test_what_a_slow_command_started_ends_with_it(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 5)
    written(tmp_path, "bot.py", "import os, time; open('pid', 'w').write(str(os.getpid())); time.sleep(100)")
    # As npx and `uv run` do.
    starter = written(tmp_path, "start.py", "import subprocess, sys; subprocess.run([sys.executable, 'bot.py'])")
    began = time.monotonic()
    with pytest.raises(AgentError, match="took longer than"):
        ask(command(starter), tmp_path)
    assert time.monotonic() - began < 60
    assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))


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


def test_a_key_isnt_in_a_traceback_that_shows_variables(tmp_path, server, monkeypatch):
    """As Inspect logs one with INSPECT_TRACEBACK_LOCALS=1."""
    monkeypatch.setenv("BOT_ENTRY", KEY)
    server.answer = lambda seen: (200, {"you sent": seen["headers"]}, {})
    try:
        ask(http(server.url, headers={"X-Api-Key": "{BOT_ENTRY}"}), tmp_path)
    except AgentError as err:
        assert err.__suppress_context__
        frame, seen = err.__traceback__, []
        while frame:
            if "gg_eval" in frame.tb_frame.f_code.co_filename:
                seen.append(repr(frame.tb_frame.f_locals))
            frame = frame.tb_next
    assert seen and KEY not in "".join(seen)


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
            ask(command("-c", code), tmp_path)
        assert KEY[-4:] not in str(failed.value) and "exit code 1:" in str(failed.value)


def test_no_part_of_a_key_is_left_where_an_answer_that_isnt_json_is_cut(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_API_KEY", KEY)
    before = agents.MOST_REPLY_CHARS - 8
    code = f"import os; print('a' * {before} + os.environ['BOT_API_KEY'] + 'b' * 2000)"
    with pytest.raises(AgentError, match="isn't JSON: aaa") as failed:
        ask(command("-c", code, answer="text"), tmp_path)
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
    with pytest.raises(AgentError, match="didn't answer"):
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
    ],
)
def test_what_gg_eval_yaml_cant_say_of_an_address(said):
    entry = {"name": "bot", "type": "http", "url": "https://agent.example.com", **said}
    with pytest.raises(ValidationError) as failed:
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
    added = gg_eval("add-command", f"--repo={tmp_path}", "--", "bot", sys.executable, "-c", code)
    assert added.exit_code == 0, added.output
    assert load_agents(tmp_path) == [command("-c", code)]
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
    marks = "open('started', 'a'); print(4)"
    says(tmp_path, "-c", marks)
    shown = asks_to_agree(tmp_path)
    assert shown["command"] == [sys.executable, "-c", marks] and shown["folder"] == "."
    says(tmp_path, "-c", marks, "\u202e")
    again = asks_to_agree(tmp_path, f"--agree={shown['agree']}")
    assert again["command"][-1] == "\u202e"
    # Written out, as it would turn the rest of the line around.
    assert "\\u202e" in run(tmp_path).output and "\u202e" not in run(tmp_path).output
    says(tmp_path, "-c", marks, inside="apps")
    asks_to_agree(tmp_path, f"--agree={shown['agree']}")
    assert not list(tmp_path.rglob("started"))

    says(tmp_path, "-c", marks)
    assert run(tmp_path, f"--agree={shown['agree']}").exit_code == 0
    assert run(tmp_path).exit_code == 0
    assert (tmp_path / "started").exists()
    # The same words start another program in another repository.
    other = tmp_path / "other"
    other.mkdir()
    says(other, "-c", marks)
    asks_to_agree(other)


def test_an_address_can_be_agreed_to_as_it_is_added(tmp_path):
    from gg_eval import agreed

    url = "https://agent.example.com/v1"
    said = gg_eval("add-http", f"--repo={tmp_path}", "--", "asks", url)
    assert "The first run asks if questions may go there." in said.output
    with pytest.raises(agreed.NotAgreed):
        agreed.check(http(url), tmp_path, None)
    assert gg_eval("add-http", f"--repo={tmp_path}", "--agreed", "--", "bot", url).exit_code == 0
    agreed.check(http(url), tmp_path, None)


@pytest.mark.parametrize("eval_id", ["tau2_retail", "bfcl_multi_turn", "agentdojo"])
def test_an_eval_with_tools_of_its_own_says_that_it_cant_run(tmp_path, eval_id, clis):
    for agent, what in ((command("bot.py"), "command"), (http("https://agent.example.com"), "web address")):
        (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [agent.model_dump()]}))
        said = run(tmp_path, eval_id=eval_id).output
        assert f"hands the agent its own tools. bot is a {what}, which can't be given them." in said


def test_agree_is_only_for_a_command_or_an_address(tmp_path, small_eval):
    entry = {"name": "bot", "type": "python", "entry": "bot:answer"}
    (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": [entry]}))
    assert "Leave out --agree" in run(tmp_path, "--agree=x").output


# Adding them.


def test_what_is_added_goes_beside_what_is_there(tmp_path):
    (tmp_path / "gg-eval.yaml").write_text("agents:\n- {name: a, type: python, entry: 'a:b'} # mine\n")
    options = [f"--repo={tmp_path}", "--folder=apps", "--answer=text", "--about=Answers."]
    parts = ["node", "bot.js", "--fast", "-x", "--repo=/etc", "{question}"]
    assert gg_eval("add-command", *options, "--", "-b", *parts).exit_code == 0
    text = (tmp_path / "gg-eval.yaml").read_text()
    assert text.startswith("agents:\n- {name: a, type: python, entry: 'a:b'} # mine\n")
    added = load_agents(tmp_path)[1]
    assert added == CommandAgent(
        name="-b", type="command", command=parts, folder="apps", answer="text", about="Answers."
    )
    again = gg_eval("add-command", f"--repo={tmp_path}", "--", "a", "node")
    assert again.exit_code == 1 and "a is already in gg-eval.yaml" in again.output
    assert (tmp_path / "gg-eval.yaml").read_text() == text


@pytest.mark.parametrize(
    "args",
    [
        ["add-command", "--", "bot", "node", f"--key={KEY}"],
        ["add-command", "--", "bot", "node", "--key", "sk-" + "a" * 30],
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
        ["add-http", "--body={", "--", "bot", "https://agent.example.com"],
        ["add-http", "--", "bot", "http://agent.example.com"],
        ["add-command", "--", " ", "node"],
        ["add-command", "--folder=../other", "--", "bot", "node"],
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
        {"name": "c", "type": "command", "command": ["node"], "about": "Mine."},
    ]
    (tmp_path / "gg-eval.yaml").write_text(yaml.safe_dump({"agents": entries}))
    listed = json.loads(gg_eval("find", f"--repo={tmp_path}", "--json").stdout)["listed"]
    assert [a["about"] for a in listed] == [
        "Starts node bot.js '{question}'",
        "Asks https://agent.example.com/v1/chat/completions",
        "Mine.",
    ]


def test_suggest_reads_a_commands_own_code_and_no_other_file(tmp_path):
    for name in ("bot.js", ".env", "README.md"):
        written(tmp_path, name, name)
    agent = CommandAgent(name="bot", type="command", command=["node", "--env-file", ".env", "bot.js"])
    assert list(read_agent(tmp_path, agent)) == ["bot.js", "README.md"]
    assert list(read_agent(tmp_path, http("https://agent.example.com"))) == ["README.md"]


def test_claude_code_isnt_told_where_an_agent_answers():
    said = propose._as_added([http("https://agent.example.com/hook/123"), command("bot.py")])
    assert '{"name": "bot", "type": "http"}' in said and "agent.example.com" not in said and "bot.py" in said
