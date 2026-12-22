# The command lines, and which of a CLI's messages say why it failed, are adapted from gg-login 0.3.0:
#   bin/gg-login.mjs (cliArgs, failureMessage)
# Copyright 2026 Corridor Platforms. Licensed under the Apache License, Version 2.0:
# https://github.com/corridor/gg-login
"""Finds and runs the user's own Claude Code and Codex, and offers them to Inspect as models."""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePath
from shutil import rmtree
from typing import ClassVar

import anyio
from anyio.abc import ByteReceiveStream, Process
from inspect_ai.model import ChatMessage, GenerateConfig, ModelAPI, ModelOutput, ModelUsage, modelapi
from inspect_ai.tool import ToolChoice, ToolInfo

from gg_eval.agent_steps import Paths, Steps, count

GUARD = Path(__file__).with_name("process_guard.py")
RUN_TIMEOUT_S = 600
MOST_AT_ONCE = 4
# How long process_guard.py has to end a CLI, which it does in under 5 seconds.
STOP_S = 10
# How long to wait for the end of a CLI's output once it has ended, as something it left running can hold that open.
DRAIN_S = 2
LOOK_TIMEOUT_S = 10
# Claude Code's lines hold whole files that it read. A longer line is dropped.
MOST_LINE_BYTES = 10_000_000
MOST_STDERR_BYTES = 4000
MOST_ERROR_CHARS = 500
FOLDER_PREFIX = "gg-eval-private-"
FOLDER = re.compile(re.escape(FOLDER_PREFIX) + r"[a-z0-9_]{8}")
# Longer than any run, so that a folder this old is in no use.
OLD_FOLDER_S = 2 * 3600
# On Windows a .cmd file is run by a shell, which would act on other characters.
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}")

# All of gg-eval's environment that Claude Code and Codex get, and so the commands their agents run. gg-eval's own can
# hold every API key the user has. An API key, another address for the API or a switch to a cloud provider here would
# also move what a run costs off the user's subscription.
PASSED_ON = {
    *("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TEMP", "TMP", "LANG", "LANGUAGE"),
    *("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy"),
    *("SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"),
}
# What programs on Windows need to start and to find the user's folders. Python gives the names there in capitals.
PASSED_ON_WINDOWS = {
    *("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE"),
    *("NUMBER_OF_PROCESSORS", "USERNAME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA"),
    *("PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432"),
}


class CliError(Exception):
    pass


@dataclass(frozen=True)
class Cli:
    title: str
    command: str
    provider: str
    """What its models are called in Inspect: PROVIDER/MODEL."""
    status: tuple[str, ...]
    """The arguments that ask whether it is signed in."""
    passed_on: frozenset[str]
    """Its own variables, which the other doesn't get."""


CLIS = {
    "claude": Cli(
        title="Claude Code",
        command="claude",
        provider="claude-code",
        status=("auth", "status"),
        passed_on=frozenset({"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH"}),
    ),
    "codex": Cli(
        title="Codex",
        command="codex",
        provider="codex",
        status=("login", "status"),
        passed_on=frozenset({"CODEX_HOME", "CODEX_CA_CERTIFICATE"}),
    ),
}
OLD_PROVIDER = "gg-login"
"""What both were called in runs from before gg-eval ran them itself."""
PROVIDERS = {OLD_PROVIDER, *(cli.provider for cli in CLIS.values())}


@dataclass
class Answer:
    text: str
    usage: ModelUsage | None = None
    """The tokens it took, when the agent reports them."""


def own_model(name: str) -> tuple[str, str] | None:
    """The CLI and model of a name such as claude-code/claude-sonnet-5-5, or None for another provider's model."""
    provider, _, model = name.partition("/")
    if provider == OLD_PROVIDER:
        new = CLIS["codex" if model.startswith("gpt-") else "claude"].provider
        raise CliError(f"gg-eval runs Claude Code and Codex itself now, so {name} is called {new}/{model}.")
    return next(((key, model) for key, cli in CLIS.items() if cli.provider == provider), None)


def check(key: str, model: str, repo: Path) -> None:
    """Fails in plain words, before anything starts, if a CLI can't be run on a model."""
    cli = CLIS[key]
    _check_model(model)
    _check_temp_folder(repo)
    if _find(cli) is None:
        raise CliError(_missing(cli.title))
    if anyio.run(_signed_in, cli) is False:
        raise CliError(_signed_out(cli))


def first_usable(repo: Path) -> str:
    """The first CLI that is installed and doesn't say that it is signed out."""
    _check_temp_folder(repo)
    found = [key for key, cli in CLIS.items() if _find(cli)]
    for key in found:
        if anyio.run(_signed_in, CLIS[key]) is not False:
            return key
    raise CliError(_signed_out(CLIS[found[0]]) if found else _missing("Claude Code or Codex"))


def _missing(what: str) -> str:
    return f"gg-eval can't find {what}. Install {'one' if ' or ' in what else 'it'}, sign in, then try again."


def _signed_out(cli: Cli) -> str:
    return f"{cli.title} isn't signed in. Run `{cli.command}` in a terminal and sign in, then try again."


def _check_model(model: str) -> None:
    if not MODEL.fullmatch(model):
        raise CliError(f"{model!r} isn't the name of a model that gg-eval can give to Claude Code or Codex.")


def _check_temp_folder(repo: Path) -> None:
    temp = Path(tempfile.gettempdir()).resolve()
    if temp.is_relative_to(repo.resolve()):
        raise CliError(
            f"The folder for temporary files, {temp}, is inside your repository. Claude Code reads the CLAUDE.md files"
            " above the folder it runs in, so your repository's would change the run. Set TMPDIR to another folder."
        )


def look() -> dict[str, dict]:
    """Whether each CLI is installed, its version, and whether it says it is signed in, or None if it can't tell."""

    async def all_of_them() -> dict[str, dict]:
        looks: dict[str, dict] = {key: {"found": _find(cli) is not None} for key, cli in CLIS.items()}
        for seen in looks.values():
            seen.update(version=None, signed_in=None)

        async def ask(key: str, what: str, question: Callable) -> None:
            looks[key][what] = await question(CLIS[key])

        async with anyio.create_task_group() as asking:
            for key in CLIS:
                if looks[key]["found"]:
                    asking.start_soon(ask, key, "version", _version)
                    asking.start_soon(ask, key, "signed_in", _signed_in)
        return looks

    return anyio.run(all_of_them)


async def _version(cli: Cli) -> str | None:
    ended, said = await _asked(cli, ["--version"])
    line = next(iter(said.splitlines()), "").strip()[:80]
    return line if ended.code == 0 and line and line.isprintable() else None


async def _signed_in(cli: Cli) -> bool | None:
    # A version from before the command would take it for a prompt, and run it. Help is free in every version.
    _, help_ = await _asked(cli, [*cli.status, "--help"])
    if " ".join((cli.command, *cli.status)) not in help_:
        return None
    # What it says can name the user's account, so it is only looked at here, and never shown or logged.
    ended, said = await _asked(cli, [*cli.status])
    if cli is CLIS["claude"]:
        with suppress(ValueError):
            told = json.loads(said)
            if isinstance(told, dict) and isinstance(told.get("loggedIn"), bool):
                return told["loggedIn"]
        return None
    if ended.code == 0:
        return True
    # It ends the same way when it can't read its own settings.
    return False if ended.code == 1 and "not logged in" in (said + ended.stderr).lower() else None


async def _asked(cli: Cli, args: list[str]) -> tuple["_Ended", str]:
    lines: list[bytes] = []
    try:
        ended = await _run(cli, args, lines.append, seconds=LOOK_TIMEOUT_S)
    except (CliError, OSError):
        return _Ended(None), ""
    return ended, b"\n".join(lines).decode("utf-8", errors="replace")


# Shared by every eval and grader in the process, whichever event loop it runs on.
_slots = threading.BoundedSemaphore(MOST_AT_ONCE)


async def ask(
    prompt: str,
    *,
    cli: str,
    model: str,
    files: dict[str, bytes] | None = None,
    web: bool = False,
    keep_steps: Callable[[dict], None] | None = None,
) -> Answer:
    """The CLI's answer. With `keep_steps`, what Claude Code did on the way to it is given to that as it comes, in the
    form of agent_steps.AGENT_STEPS, so that a run that fails part-way still has what it did."""
    _check_model(model)
    title = CLIS[cli].title
    args = _claude_args(model, web) if cli == "claude" else _codex_args(model, web)
    steps = Steps(keep_steps) if keep_steps and cli == "claude" else None
    lines: list[dict] = []
    message = None

    def hear(raw: bytes) -> None:
        nonlocal message
        line = _decode(raw)
        # Each piece of a message as it is written. The whole message comes after, in a line of its own.
        if line.get("type") == "stream_event":
            return
        lines.append(line)
        message = _failure_message(line) or message
        if steps is not None:
            steps.add(line)

    while not _slots.acquire(blocking=False):
        await anyio.sleep(0.1)
    try:
        ended = await _run(CLIS[cli], args, hear, prompt=prompt, files=files, seconds=RUN_TIMEOUT_S)
    finally:
        _slots.release()
    if ended.code is None:
        said = f"It took longer than {RUN_TIMEOUT_S // 60} minutes, so gg-eval stopped it."
        raise CliError(f"{title}: {said}" + (f" {ended.short(message)}" if message else ""))
    if ended.code != 0:
        raise CliError(f"{title}: {ended.short(message) if message else ended.last_words()}")
    answer = _claude_answer(lines) if cli == "claude" else _codex_answer(lines)
    if answer is None:
        raise CliError(f"{title}: {ended.short(message)}" if message else f"{title} finished without an answer")
    return answer


def _claude_args(model: str, web: bool) -> list[str]:
    sandbox = {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False}
    return [
        *("-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--model", model),
        # It edits files only in its folder, and runs commands only in its own sandbox.
        *("--permission-mode", "acceptEdits", "--settings", json.dumps({"sandbox": sandbox}, separators=(",", ":"))),
        # Without the user's own settings, hooks and MCP servers.
        *("--setting-sources", "project", "--strict-mcp-config"),
        *(() if web else ("--disallowedTools", "WebFetch,WebSearch")),
    ]


def _codex_args(model: str, web: bool) -> list[str]:
    return [
        *(("--search",) if web else ()),
        *("exec", "--json", "--skip-git-repo-check", "--ignore-user-config"),
        # Nobody is there to approve anything, so what the sandbox doesn't allow fails.
        *("-c", 'approval_policy="never"', "-m", model, "--sandbox", "workspace-write", "-"),
    ]


def _failure_message(line: dict) -> str | None:
    """The CLI's own words when it fails, such as a usage limit or a sign-in that expired."""
    said = None
    if line.get("type") == "error":
        said = line.get("message")
    elif line.get("type") == "turn.failed" and isinstance(line.get("error"), dict):
        said = line["error"].get("message")
    elif line.get("type") == "result" and line.get("is_error"):
        said = line.get("result")
    return said.strip() or None if isinstance(said, str) else None


@dataclass
class _Ended:
    """How a CLI ended."""

    code: int | None
    """None when its time ran out."""
    stderr: str = ""
    folder: str | None = None

    def short(self, text: str) -> str:
        """Its words with the folders in them written short, and cut."""
        return Paths(self.folder)(text)[:MOST_ERROR_CHARS]

    def last_words(self) -> str:
        """The end of what it printed as errors, for when it said nothing about why it failed."""
        from gg_eval.agents import redact

        said = Paths(self.folder)(redact(self.stderr.strip()))[-MOST_ERROR_CHARS:]
        return said or f"It stopped with exit code {self.code}."


async def _run(
    cli: Cli,
    args: list[str],
    hear: Callable[[bytes], None],
    *,
    seconds: float,
    prompt: str = "",
    files: dict[str, bytes] | None = None,
) -> _Ended:
    """Runs a CLI in a private folder of its own, under process_guard.py, and gives `hear` each line of its output.

    However this ends, or gg-eval itself does, the guard ends the CLI and deletes the folder.
    """
    path = _find(cli)
    if path is None:
        raise CliError(_missing(cli.title))
    _delete_old_folders()
    # Its real path, which is the one that a CLI gives for it.
    folder = Path(tempfile.mkdtemp(prefix=FOLDER_PREFIX)).resolve()
    try:
        _write(folder, files or {})
        env = environment(cli)
        job = {"command": _command_line(path, args), "folder": str(folder), "env": env, "prompt": prompt}
        guard = await anyio.open_process([sys.executable, "-I", str(GUARD)], env=env, start_new_session=True)
        assert guard.stdin and guard.stdout and guard.stderr
        stderr = bytearray()
        async with anyio.create_task_group() as readers:
            readers.start_soon(_read_lines, guard.stdout, hear)
            readers.start_soon(_read_end, guard.stderr, stderr)
            try:
                with anyio.move_on_after(seconds) as limit:
                    with suppress(anyio.BrokenResourceError):
                        await guard.stdin.send(json.dumps(job).encode() + b"\n")
                    await _end_of(guard)
            finally:
                await _stop(guard)
                readers.cancel_scope.deadline = anyio.current_time() + DRAIN_S
        code = None if limit.cancelled_caught else guard.returncode
        return _Ended(code, stderr.decode("utf-8", errors="replace"), str(folder))
    finally:
        rmtree(folder, ignore_errors=True)


async def _end_of(process: Process) -> None:
    # Process.wait() also waits for its output to close in some versions of Python, which something left running can
    # hold open.
    while process.returncode is None:
        await anyio.sleep(0.02)


async def _stop(guard: Process) -> None:
    """Has the guard end the CLI, if it hasn't ended, and waits for that even when the run was cancelled."""
    with anyio.CancelScope(shield=True):
        if guard.stdin:
            with suppress(anyio.BrokenResourceError, OSError):
                await guard.stdin.aclose()
        with anyio.move_on_after(STOP_S):
            await _end_of(guard)
        if guard.returncode is None:
            with suppress(ProcessLookupError):
                guard.kill()


async def _read_lines(stream: ByteReceiveStream, hear: Callable[[bytes], None]) -> None:
    async for line in _lines(stream):
        if line.strip():
            hear(line)


async def _lines(stream: ByteReceiveStream) -> AsyncGenerator[bytes]:
    held, too_long = bytearray(), False
    async for chunk in stream:
        *whole, rest = chunk.split(b"\n")
        for piece in whole:
            if not too_long and len(held) + len(piece) <= MOST_LINE_BYTES:
                yield bytes(held + piece)
            held, too_long = bytearray(), False
        if too_long or len(held) + len(rest) > MOST_LINE_BYTES:
            held, too_long = bytearray(), True
        else:
            held += rest
    if held:
        yield bytes(held)


async def _read_end(stream: ByteReceiveStream, kept: bytearray) -> None:
    async for chunk in stream:
        kept += chunk
        del kept[:-MOST_STDERR_BYTES]


def environment(cli: Cli) -> dict[str, str]:
    """The environment that a CLI runs in. Anything else it should get has to be added here by name."""
    names = PASSED_ON | cli.passed_on | (PASSED_ON_WINDOWS if sys.platform == "win32" else set())
    env = {name: value for name, value in os.environ.items() if name in names or name.startswith("LC_")}
    return env | {"PATH": os.pathsep.join(_folders())}


def _folders() -> list[str]:
    """The folders on PATH, without the ones whose place depends on the folder a program runs in.

    Nor gg-eval's own Python environment, which uv puts first: an agent that ran `python` or `pip` would use that.
    """
    own = Path(sys.executable).parent if sys.prefix != sys.base_prefix else None
    folders = os.environ.get("PATH", "").split(os.pathsep)
    return [folder for folder in folders if os.path.isabs(folder) and Path(folder) != own]


def _find(cli: Cli) -> str | None:
    # Not shutil.which, which on Windows looks in the current folder first, and that can be someone else's repository.
    for folder in _folders():
        for ending in (".exe", ".cmd", ".bat") if sys.platform == "win32" else ("",):
            path = os.path.join(folder, cli.command + ending)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return None


def _command_line(path: str, args: list[str]) -> list[str] | str:
    if path.lower().endswith((".cmd", ".bat")):
        # Windows runs these in a shell. No argument has a character that it would act on: see MODEL.
        return f'"{path}" {subprocess.list2cmdline(args)}'
    return [path, *args]


def _write(folder: Path, files: dict[str, bytes]) -> None:
    """Writes an agent's files in its folder, which is new, so that there is no link in it to follow."""
    for name, data in files.items():
        path = PurePath(name)
        if path.is_absolute() or path.drive or path.root or ".." in path.parts or not path.parts:
            raise CliError(f"{name!r} isn't a path inside the agent's folder.")
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        # Fails for anything that is there already.
        with target.open("xb") as f:
            f.write(data)


@cache
def _delete_old_folders() -> None:
    """Deletes what a run left when its guard was killed too, as Windows does when the app stops the engine."""
    with suppress(OSError):
        for entry in os.scandir(tempfile.gettempdir()):
            with suppress(OSError):
                if FOLDER.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                    if time.time() - entry.stat(follow_symlinks=False).st_mtime > OLD_FOLDER_S:
                        rmtree(entry.path, ignore_errors=True)


def _claude_answer(lines: list[dict]) -> Answer | None:
    result = next((x for x in reversed(lines) if x.get("type") == "result"), {})
    if result.get("is_error") or not isinstance(result.get("result"), str):
        return None
    counts = _counts(
        result.get("usage"), ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )
    usage = None
    if counts is not None:
        sent, received, read, written = counts
        usage = ModelUsage(
            input_tokens=sent,
            output_tokens=received,
            total_tokens=sent + received + read + written,
            input_tokens_cache_read=read,
            input_tokens_cache_write=written,
        )
    return Answer(result["result"], usage)


def _codex_answer(lines: list[dict]) -> Answer | None:
    items = [x["item"] for x in lines if x.get("type") == "item.completed"]
    messages = [x["text"] for x in items if x.get("type") == "agent_message"]
    if not messages:
        return None
    reported = next((x.get("usage") for x in reversed(lines) if x.get("type") == "turn.completed"), {})
    counts = _counts(reported, ("input_tokens", "output_tokens", "cached_input_tokens"))
    usage = None
    # Unlike Claude Code's, the input count already includes the cached tokens.
    if counts is not None and counts[2] <= counts[0]:
        sent, received, read = counts
        usage = ModelUsage(
            input_tokens=sent - read, output_tokens=received, total_tokens=sent + received, input_tokens_cache_read=read
        )
    # Codex can send several messages in a turn. The last is its answer.
    return Answer(messages[-1], usage)


def _counts(reported: object, keys: tuple[str, ...]) -> list[int] | None:
    """The counts of tokens the CLI reported, a missing one as 0, or None if any of them can't be a count."""
    if reported is None:
        reported = {}
    if not isinstance(reported, dict):
        return None
    counts = [count(reported.get(key, 0)) for key in keys]
    return None if None in counts else [n for n in counts if n is not None]


def _decode(line: bytes) -> dict:
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


class _OwnModel(ModelAPI):
    """The models an eval needs for itself, such as a grader, on the user's own Claude or ChatGPT plan.

    Claude Code and Codex add their own system prompts, and can't be given an eval's tools or sampling settings.
    """

    cli: ClassVar[str]

    async def generate(
        self, input: list[ChatMessage], tools: list[ToolInfo], tool_choice: ToolChoice, config: GenerateConfig
    ) -> ModelOutput:
        title = CLIS[self.cli].title
        if tools:
            raise CliError(f"{title} can't be given an eval's tools")
        if len(input) != 1 or input[0].role != "user":
            raise CliError(f"{title} takes a single user message")
        answer = await ask(input[0].text, cli=self.cli, model=self.model_name)
        output = ModelOutput.from_content(model=self.model_name, content=answer.text)
        output.usage = answer.usage
        return output


@modelapi(name=CLIS["claude"].provider)
class ClaudeCodeModel(_OwnModel):
    cli = "claude"


@modelapi(name=CLIS["codex"].provider)
class CodexModel(_OwnModel):
    cli = "codex"
