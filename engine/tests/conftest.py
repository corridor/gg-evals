import json
import os
import socket
import socketserver
import sys
import threading
from pathlib import Path

import pytest

# Whoever runs the tests may have a key in any other variable, under any name. Before gg_eval or Inspect is imported,
# and for all that the tests start.
KEPT = """
PATH HOME USER LOGNAME SHELL LANG LANGUAGE TZ TERM TMPDIR TEMP TMP CI
SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT OS USERNAME USERPROFILE HOMEDRIVE HOMEPATH PUBLIC
APPDATA LOCALAPPDATA PROGRAMDATA ALLUSERSPROFILE PROGRAMFILES PROGRAMFILES(X86) PROGRAMW6432
COMMONPROGRAMFILES COMMONPROGRAMFILES(X86) COMMONPROGRAMW6432 NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE
VIRTUAL_ENV UV UV_PYTHON UV_CACHE_DIR UV_PYTHON_INSTALL_DIR UV_PROJECT_ENVIRONMENT UV_RUN_RECURSION_DEPTH
PYTEST_VERSION PYTEST_DEBUG_TEMPROOT PYTHONUTF8
""".split()
for _name in [*os.environ]:
    if _name.upper() not in KEPT and not _name.startswith("LC_"):
        del os.environ[_name]

FAKE_CLI = Path(__file__).with_name("fake_cli.py")
TITLES = {"claude": "Claude Code", "codex": "Codex"}


class Variables(dict[str, str]):
    """A whole environment, of which a test that fails shows the names and no value."""

    def __repr__(self) -> str:
        return f"variables {', '.join(sorted(self))}"

    def __str__(self) -> str:
        raise TypeError("having() looks for a text in the values")

    def having(self, text: str) -> list[str]:
        """The names of those that have it in their name or value."""
        return sorted(name for name, value in self.items() if text in name or text in value)


class FakeClis:
    """A `claude` and a `codex` on PATH that do what a test says. `answer` takes what a run was given, as fake_cli.py
    tells it, and gives its answer, or {"error": the CLI's own words}, or what fake_cli.py is to do."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.port = 0
        self.runs: list[dict] = []
        self.children: list[int] = []
        """The process ids of what the runs started."""
        self.signed_in: dict[str, bool] = {"claude": True, "codex": True}
        self.by_key: set[str] = set()
        """Those signed in with an API key, not a plan."""
        self.by_settings: set[str] = set()
        """Those whose user's settings have an API key, which a run doesn't read, over the sign-in it does use."""
        self.newest = {"sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6"}
        """The models that Claude Code's short names mean."""
        self.catalog: list[dict] = []
        """What `codex debug models` has."""
        self.answer = lambda spec: "A"
        # Claude Code's lines before its result, as stream-json gives them: its messages and tool calls.
        self.steps = lambda spec: []

    @property
    def found(self) -> list[str]:
        return [name for name in TITLES if self._file(name).exists()]

    @found.setter
    def found(self, names: list[str]) -> None:
        for name in TITLES:
            self._file(name).unlink(missing_ok=True)
        for name in names:
            line = f'"{sys.executable}" -I "{FAKE_CLI}" {self.port} {name}'
            script = f"@{line} %*\n" if sys.platform == "win32" else f'#!/bin/sh\nexec {line} "$@"\n'
            self._file(name).write_text(script)
            self._file(name).chmod(0o755)

    def _file(self, name: str) -> Path:
        return self.folder / (f"{name}.cmd" if sys.platform == "win32" else name)

    def told(self, seen: dict) -> dict:
        """What the fake is to do, given what it was started with."""
        name, args = seen["cli"], seen["args"]
        if args == ["--version"]:
            return {"out": f"1.2.3 ({TITLES[name]})\n"}
        as_in_a_run = args[:2] in (["--setting-sources", "project"], ["-c", "cli_auth_credentials_store=file"])
        if as_in_a_run and args[2] in ("auth", "login", "debug"):
            args = args[2:]
        by_key = name in self.by_key or (name in self.by_settings and not as_in_a_run)
        if args[-1] == "--help":
            return {"out": f"Usage: {name} {' '.join(args[:-1])} [options]\n"}
        if args == ["auth", "status"]:
            method = "claude.ai" if "CLAUDE_CODE_OAUTH_TOKEN" not in seen["env"] else "oauth_token"
            method = "api_key" if by_key else method
            said = {"loggedIn": self.signed_in[name], "authMethod": method, "email": "jane@example.com"}
            return {"out": json.dumps(said, indent=2), "code": 0 if self.signed_in[name] else 1}
        if args == ["login", "status"]:
            if not self.signed_in[name]:
                return {"stderr": "Not logged in\n", "code": 1}
            key = "API key configured - sk-ma***e-up\nAuthentication is checked when you send a request.\n"
            return {"stderr": key if by_key else "Logged in using ChatGPT\n"}
        if args == ["debug", "models"]:
            return {"out": json.dumps({"models": self.catalog}) + "\n"}
        spec = {**seen, "model": args[args.index("--model" if name == "claude" else "-m") + 1]}
        if name == "claude":
            parts = [part["text"] for part in json.loads(seen["prompt"])["message"]["content"]]
            # Where the real one looks for its own commands and for files to read, whoever wrote the text.
            assert len(parts[-1].strip()) <= 1
            spec["prompt"] = "".join(parts)
        self.runs.append(spec)
        answer = self.answer(spec)
        # Where it runs, and how it is set up, which only its first line says.
        init = {"type": "system", "subtype": "init", "cwd": seen["folder"], "apiKeySource": "x"}
        init["model"] = self.newest.get(spec["model"], spec["model"])
        steps = [init, *_as_allowed(self.steps(spec), args)] if name == "claude" else []
        if "--system-prompt-file" in args:
            # In a conversation, Claude Code's own messages say which model spoke.
            text = answer if isinstance(answer, str) else ""
            steps.append({"type": "assistant", "message": {"model": init["model"], "content": text}})
        if isinstance(answer, str):
            return {"out": _lines(steps + (_claude(answer) if name == "claude" else _codex(answer)))}
        if "error" not in answer:
            return {**answer, "out": _lines(steps) + answer.get("out", "")}
        failed = {"type": "turn.failed", "error": {"message": answer["error"]}}
        if name == "claude":
            failed = {"type": "result", "is_error": True, "result": answer["error"]}
        return {"out": _lines([*steps, failed]), "code": 1}


def _as_allowed(steps: list[dict], args: list[str]) -> list[dict]:
    """Claude Code's lines, with what it says in place of the result of a tool that asks first, as nobody answers."""

    def named(option: str) -> list[str]:
        return args[args.index(option) + 1].split(",") if option in args else []

    allowed = set(named("--allowedTools")) - set(named("--disallowedTools"))
    asked = {}
    done = []
    for step in steps:
        blocks = step.get("message", {}).get("content", [])
        for block in blocks:
            if block.get("type") == "tool_use" and block["name"] in {"WebSearch", "WebFetch", "Skill"} - allowed:
                asked[block["id"]] = block["name"]
        refused = [
            {**block, "content": _REFUSED.format(asked[block["tool_use_id"]]), "is_error": True}
            if block.get("tool_use_id") in asked
            else block
            for block in blocks
        ]
        done.append({**step, "message": {**step["message"], "content": refused}} if blocks else step)
    return done


_REFUSED = "Claude requested permissions to use {}, but you haven't granted it yet."


def _lines(lines: list[dict]) -> str:
    return "".join(json.dumps(line) + "\n" for line in lines)


# Both report 15 tokens, 10 of them cached, each in its own way.
def _claude(answer: str) -> list[dict]:
    usage = {"input_tokens": 3, "output_tokens": 2, "cache_read_input_tokens": 10}
    return [{"type": "result", "is_error": False, "result": answer, "usage": usage, "total_cost_usd": 0.01}]


def _codex(answer: str) -> list[dict]:
    usage = {"input_tokens": 13, "cached_input_tokens": 10, "output_tokens": 2, "reasoning_output_tokens": 1}
    messages = [{"type": "agent_message", "text": text} for text in ("Let me see.", answer)]
    return [
        {"type": "thread.started"},
        *({"type": "item.completed", "item": message} for message in messages),
        {"type": "turn.completed", "usage": usage},
    ]


@pytest.fixture(autouse=True)
def own_environment():
    """What a command takes from a .env, or sets for a model, is gone after its test."""
    kept = dict(os.environ)
    yield
    for name in set(os.environ) - set(kept):
        del os.environ[name]
    os.environ.update(kept)


@pytest.fixture(autouse=True)
def no_real_dotenv(monkeypatch, tmp_path_factory):
    """No test may find the .env of whoever runs them, which a command looks for from its folder up."""
    monkeypatch.chdir(tmp_path_factory.mktemp("started in"))


@pytest.fixture(autouse=True)
def nowhere_else(monkeypatch):
    """No test may ask another computer for anything, such as a provider that a model's name leads to."""
    look_up, connect = socket.getaddrinfo, socket.socket.connect
    here: set[object] = {"localhost", "127.0.0.1", "::1", None, ""}
    # A public file that Inspect counts tokens with, which it gets once on each computer.
    tokens = "openaipublic.blob.core.windows.net"

    def only_here(host, *args, **kwargs):
        host = host.decode() if isinstance(host, bytes) else host
        # Not an OSError, which Inspect would try again after.
        assert host in here or host == tokens, f"a test asked for {host}"
        found = look_up(host, *args, **kwargs)
        here.update(place[4][0] for place in found)
        return found

    def connect_here(self, address):
        assert not isinstance(address, tuple) or address[0] in here, f"a test connected to {address}"
        return connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", only_here)
    monkeypatch.setattr(socket.socket, "connect", connect_here)


@pytest.fixture(autouse=True)
def no_real_clis(monkeypatch):
    """No test may start the real ones, which would spend the user's subscription."""
    monkeypatch.setattr("gg_eval.claude_codex._repo", "not said")
    monkeypatch.setattr("gg_eval.claude_codex._sign_ins", {})
    # Nor look at the user's own skills.
    monkeypatch.setattr("gg_eval.claude_codex._skill_folders", list)
    names = [name + ending for name in TITLES for ending in ("", ".exe", ".cmd", ".bat")]
    folders = os.environ["PATH"].split(os.pathsep)
    kept = [folder for folder in folders if not any(os.path.exists(os.path.join(folder, name)) for name in names)]
    monkeypatch.setenv("PATH", os.pathsep.join(kept))


@pytest.fixture(autouse=True)
def no_real_servers(monkeypatch):
    """Nor may one ask what serves models on the computer that it runs on."""
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        monkeypatch.setattr("gg_eval.models.OLLAMA_PORT", unused.getsockname()[1])
    monkeypatch.setattr("gg_eval.models.PROGRAMS", ())


@pytest.fixture
def clis(monkeypatch, no_real_clis, tmp_path_factory):
    fake = FakeClis(tmp_path_factory.mktemp("a bin"))

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            seen = json.loads(self.rfile.readline())
            do = fake.told({**seen, "env": Variables(seen["env"])})
            self.wfile.write(json.dumps(do).encode() + b"\n")
            fake.children += json.loads(self.rfile.readline())

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        request_queue_size = 20

    with Server(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        fake.port = server.server_address[1]
        fake.found = ["claude"]
        # What Claude Code's sandbox needs on Linux. Only looked for, never started.
        for name in ("bwrap", "socat"):
            (fake.folder / name).write_text("#!/bin/sh\nexit 1\n")
            (fake.folder / name).chmod(0o755)
        monkeypatch.setenv("PATH", os.pathsep.join([str(fake.folder), os.environ["PATH"]]))
        yield fake
        server.shutdown()


@pytest.fixture(autouse=True)
def own_cache(monkeypatch, tmp_path_factory):
    """Keeps what gg-eval remembers between runs out of the real user's folder."""
    folder = tmp_path_factory.mktemp("cache")
    monkeypatch.setenv("XDG_CACHE_HOME", str(folder))
    return folder


@pytest.fixture
def asks_for_folders():
    """For a test of the question about a folder's code, which the others have as answered."""


@pytest.fixture(autouse=True)
def agreed_folders(request, monkeypatch):
    if "asks_for_folders" not in request.fixturenames:
        from gg_eval import agreed

        monkeypatch.setattr(agreed, "folder_agreed", lambda at: True)


def assert_tasks_add_up(result) -> None:
    """A run's tasks are each there once, and their outcomes come to its scores and errors."""
    from collections import Counter

    assert result.tasks is not None
    outcomes = Counter(task["outcome"] for task in result.tasks)
    assert outcomes["correct"] == result.correct
    assert outcomes["incorrect"] == result.incorrect
    assert outcomes["not_attempted"] == (result.not_attempted or 0)
    assert outcomes["error"] == len(result.errors)
    assert set(outcomes) <= {"correct", "incorrect", "not_attempted", "error", "not_graded"}
    assert len({(task["id"], task.get("epoch")) for task in result.tasks}) == len(result.tasks)
    assert all(isinstance(task["id"], str) for task in result.tasks)
    # Each says its epoch, or none does.
    assert len({"epoch" in task for task in result.tasks}) <= 1


@pytest.fixture(autouse=True)
def tasks_add_up(monkeypatch):
    """Checks every result that a test's runs and logs make, whatever the test itself checks."""
    from gg_eval import run as run_module

    made = []
    result = run_module._result

    def kept(*args, **kwargs):
        said = result(*args, **kwargs)
        # None for a run that has no score, as its agent's calls didn't all go where they should.
        made.extend([said] if said else [])
        return said

    monkeypatch.setattr(run_module, "_result", kept)
    yield made
    for each in made:
        assert_tasks_add_up(each)
