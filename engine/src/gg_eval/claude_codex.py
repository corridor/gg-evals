# The command lines, and which of a CLI's messages say why it failed, are adapted from gg-login 0.3.0:
#   bin/gg-login.mjs (cliArgs, failureMessage)
# Copyright 2026 Corridor Platforms. Licensed under the Apache License, Version 2.0:
# https://github.com/corridor/gg-login
"""Finds and runs the user's own Claude Code and Codex, and offers them to Inspect as models."""

import asyncio
import errno
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import AsyncGenerator, Callable, Collection
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePath, PureWindowsPath
from typing import ClassVar, Literal
from urllib.parse import urlsplit

import anyio
from anyio.abc import ByteReceiveStream, ObjectReceiveStream, Process
from inspect_ai._util import dotenv as inspect_dotenv
from inspect_ai.model import ChatMessage, GenerateConfig, ModelAPI, ModelOutput, ModelUsage, modelapi
from inspect_ai.tool import ToolChoice, ToolInfo

from gg_eval import own_keys
from gg_eval.agent_steps import Paths, Steps, count
from gg_eval.dotenv_keys import with_reason
from gg_eval.process_guard import delete

# Inspect would load the nearest .env whole as an eval starts, and in VS Code over what is set. This is where it looks
# for one. See dotenv_keys.py for what gg-eval takes from it.
setattr(inspect_dotenv, "find_dotenv", lambda *_, **__: "")  # noqa: B010

TOKEN, API_KEY = "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"
"""What Claude Code can sign in with from its environment: a plan's token, or a key."""
PLAN_TOKEN = "sk-ant-oat"
"""How a token for a Claude plan starts, where an API key starts with sk-ant-api."""
ANTHROPIC = "https://api.anthropic.com"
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
    *("LC_ALL", "LC_ADDRESS", "LC_COLLATE", "LC_CTYPE", "LC_IDENTIFICATION", "LC_MEASUREMENT", "LC_MESSAGES"),
    *("LC_MONETARY", "LC_NAME", "LC_NUMERIC", "LC_PAPER", "LC_TELEPHONE", "LC_TIME"),
}
# What programs on Windows need to start and to find the user's folders. Python gives the names there in capitals.
PASSED_ON_WINDOWS = {
    *("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE"),
    *("NUMBER_OF_PROCESSORS", "USERNAME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA"),
    *("PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432"),
}

# Where programs keep keys and sign-ins, which an agent has no need to read. The rest of the home folder stays
# readable, as it has tools that agents use.
CREDENTIAL_FOLDERS = (
    *("~/.ssh", "~/.aws", "~/.gnupg", "~/.config/gcloud", "~/.config/gh", "~/.azure", "~/.kube", "~/.docker"),
    *("~/.claude", "~/.codex", "~/.config/fish"),
)
CREDENTIAL_FILES = (
    *("~/.netrc", "~/.npmrc", "~/.pypirc", "~/.pgpass", "~/.git-credentials", "~/.claude.json"),
    # Shell profiles, which often set keys. Claude Code reads them itself, outside the sandbox, to set up its shell.
    *("~/.zshrc", "~/.zprofile", "~/.zshenv", "~/.zlogin", "~/.bashrc", "~/.bash_profile", "~/.bash_login"),
    *("~/.bash_aliases", "~/.profile"),
)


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
    as_in_a_run: tuple[str, ...]
    """What comes before those, so that it leaves out the user's settings as a run does. They can name an API key, or
    another place for the sign-in, that a run doesn't use."""
    passed_on: frozenset[str]
    """Its own variables, which the other doesn't get."""


CLIS = {
    "claude": Cli(
        title="Claude Code",
        command="claude",
        provider="claude-code",
        status=("auth", "status"),
        as_in_a_run=("--setting-sources", "project"),
        passed_on=frozenset({"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH"}),
    ),
    "codex": Cli(
        title="Codex",
        command="codex",
        provider="codex",
        status=("login", "status"),
        # Its own default, which a run has as it ignores config.toml.
        as_in_a_run=("-c", "cli_auth_credentials_store=file"),
        passed_on=frozenset({"CODEX_HOME", "CODEX_CA_CERTIFICATE"}),
    ),
}
PLATFORM = sys.platform
"""Decides how Claude Code's sandbox is asked for. Windows has none, but for WSL2, where this is linux."""
TALKING = {"CLAUDE_CODE_DISABLE_ATTACHMENTS": "1", "DISABLE_AUTO_COMPACT": "1"}
"""What keeps Claude Code from adding to a conversation, such as a file that a message names after an @, and from
summing it up once it is long."""
SHELL_TOOLS = ("Bash", "PowerShell", "Monitor")
"""Claude Code's tools that run commands."""
SANDBOX_NEEDS = {"bwrap": "bubblewrap", "socat": "socat"}
"""The programs that Claude Code's sandbox needs on Linux, and the packages they are in."""
READING_TOOLS = ("Read", "Glob", "Grep")
"""Claude Code's tools that only look at files."""
CODEX_TOOLS = ("shell_tool", "view_image", "multi_agent", "apps")
"""Codex's features that could read the user's files, even when it can't write any, or use their connected apps."""
SKILL_FOLDERS_DEEP = 6
"""How far down its folders for skills Codex looks."""
MOST_SKILL_FOLDERS = 10_000
MOST_SKILLS_CHARS = defaultdict(lambda: 100_000, win32=30_000, shell=6_000)
"""Room for the user's skills in Codex's arguments. Linux has 131,072 bytes for one argument, macOS 1,048,576 for all of
them and the environment, Windows 32,767 characters for a command, and its shell 8,191."""
TOO_MANY_SKILLS = "You have more Codex skills than gg-eval can turn off for a run, which it has to. Use another model."
CLAUDE_ALIASES = ("sonnet", "opus", "haiku", "fable")
"""Claude Code's names for its current model of each kind, which change with it. It has no command that lists its own:
https://code.claude.com/docs/en/model-config#model-aliases"""
AGENT_MODEL = "sonnet"
"""What a Claude Code agent runs on when neither its repository nor the user says."""
OLD_PROVIDER = "gg-login"
"""What both were called in runs from before gg-eval ran them itself."""
PROVIDERS = {OLD_PROVIDER, *(cli.provider for cli in CLIS.values())}


@dataclass
class Answer:
    text: str
    usage: ModelUsage | None = None
    """The tokens it took, when the agent reports them."""
    ran_on: str | None = None
    """The model that Claude Code says gave the answer. Codex doesn't say."""
    models: list[str] | None = None
    """The models that an agent called in its own code, when it reports every one. Never with `ran_on`."""


def own_model(name: str) -> tuple[str, str] | None:
    """The CLI and model of a name such as claude-code/claude-sonnet-5-5, or None for another provider's model."""
    provider, _, model = name.partition("/")
    if provider == OLD_PROVIDER:
        new = CLIS["codex" if model.startswith("gpt-") else "claude"].provider
        raise CliError(f"gg-eval runs Claude Code and Codex itself now, so {name} is called {new}/{model}.")
    return next(((key, model) for key, cli in CLIS.items() if cli.provider == provider), None)


Billing = Literal["plan", "api_key"]
"""Whether the user's Claude or ChatGPT plan pays for a CLI, or the API key that it is signed in with."""


@dataclass(frozen=True)
class SignIn:
    """What a CLI says about its sign-in, each None when it can't tell."""

    signed_in: bool | None = None
    billing: Billing | None = None


CLAUDE_BILLING: dict[str, Billing] = {
    "claude.ai": "plan",
    "oauth_token": "plan",
    "api_key": "api_key",
    "api_key_helper": "api_key",
}
"""By how `claude auth status` says it is signed in."""
_sign_ins: dict[str, SignIn] = {}
"""What each said last, since asking takes a second."""


def _look_at_sign_in(key: str) -> SignIn:
    _sign_ins[key] = anyio.run(_sign_in, CLIS[key])
    return _sign_ins[key]


def billing(key: str) -> Billing | None:
    return (_sign_ins.get(key) or _look_at_sign_in(key)).billing


def api_key_problem() -> str | None:
    """Why Claude Code can't run an agent on the user's own Anthropic API key, or None if it can."""
    if problem := own_keys.held_problem("ANTHROPIC"):
        return problem
    key = own_keys.agent_key("ANTHROPIC")
    if key is None:
        kept = own_keys.is_given("ANTHROPIC")
        why = f" {own_keys.ONLY}{API_KEY} is, but that is for gg-eval's own models alone and not for your agent."
        return with_reason(f"{API_KEY} isn't set.{why if kept else ''}")
    if PLAN_TOKEN in key.value:
        return f"{API_KEY} holds a sign-in to a Claude plan, not an API key."
    # A key goes with the address it is for, and Claude Code is only given the key.
    if urlsplit(key.address or ANTHROPIC).netloc != urlsplit(ANTHROPIC).netloc:
        return f"ANTHROPIC_BASE_URL is set to another address, so {API_KEY} may not be a key for Anthropic's own."
    return None


KEY_FROM = {"app": "the one added in the app", "environment": "from your shell", "dotenv": "from a .env file"}


def agent_key_source() -> str | None:
    """Where the key came from that an agent would run on, or None when it can't run on one."""
    key = own_keys.agent_key("ANTHROPIC")
    return key.source if key and api_key_problem() is None else None


def check(key: str, model: str, repo: Path, *, tools: bool = False, api_key: bool = False) -> None:
    """Fails in plain words, before anything starts, if a CLI can't be run on a model.

    With `tools` for an agent under test, and with `api_key` on the user's Anthropic API key and not their sign-in.
    """
    cli = CLIS[key]
    _check_model(model)
    _check_temp_folder(repo)
    if _find(cli) is None:
        raise CliError(_missing(cli.title))
    if tools and key == "claude" and PLATFORM == "linux" and not all(map(_on_path, SANDBOX_NEEDS)):
        raise CliError(_no_sandbox())
    if api_key:
        if problem := api_key_problem():
            raise CliError(f"The agent can't run on your API key: {problem}")
    elif _look_at_sign_in(key).signed_in is False:
        raise CliError(_signed_out(cli))
    if key == "codex":
        _without_skills()


def first_usable(repo: Path) -> str:
    """The first CLI that is installed and doesn't say that it is signed out."""
    _check_temp_folder(repo)
    found = [key for key, cli in CLIS.items() if _find(cli)]
    for key in found:
        if _look_at_sign_in(key).signed_in is not False:
            if key == "codex":
                _without_skills()
            return key
    raise CliError(_signed_out(CLIS[found[0]]) if found else _missing("Claude Code or Codex"))


def _missing(what: str) -> str:
    return f"gg-eval can't find {what}. Install {'one' if ' or ' in what else 'it'}, sign in, then try again."


def _signed_out(cli: Cli) -> str:
    return f"{cli.title} isn't signed in. Run `{cli.command}` in a terminal and sign in, then try again."


def _no_sandbox(why: str = "") -> str:
    said = "Claude Code can't start the sandbox that it runs an agent's commands in, so gg-eval didn't run the agent."
    if PLATFORM == "linux":
        packages = " and ".join(SANDBOX_NEEDS.values())
        said += f" On Linux the sandbox needs the packages {packages}. Install them, then try again."
    return f"{said} It said: {why}" if why else said


def agents_can_run_commands() -> bool:
    """Whether a Claude Code agent can, which it only may in a sandbox."""
    return PLATFORM != "win32"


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
    """Whether each CLI is installed, its version, whether it says it is signed in, or None if it can't tell, and what
    pays for it: see SignIn."""

    async def all_of_them() -> dict[str, dict]:
        looks: dict[str, dict] = {key: {"found": _find(cli) is not None} for key, cli in CLIS.items()}
        for seen in looks.values():
            seen.update(version=None, signed_in=None, billing=None)

        async def version(key: str) -> None:
            looks[key]["version"] = await _version(CLIS[key])

        async def sign_in(key: str) -> None:
            said = await _sign_in(CLIS[key])
            looks[key].update(signed_in=said.signed_in, billing=said.billing)

        async with anyio.create_task_group() as asking:
            for key in CLIS:
                if looks[key]["found"]:
                    asking.start_soon(version, key)
                    asking.start_soon(sign_in, key)
        return looks

    return anyio.run(all_of_them)


async def _version(cli: Cli) -> str | None:
    ended, said = await _asked(cli, ["--version"])
    line = _redacted(next(iter(said.splitlines()), "").strip())[:80]
    return line if ended.code == 0 and line and line.isprintable() else None


async def _has_command(cli: Cli, command: tuple[str, ...]) -> bool:
    # A version from before the command would take it for a prompt, and run it. Help is free in every version, and only
    # its usage line shows that the command is there: an error can repeat what it was asked.
    question = " ".join((cli.command, *command))
    ended, help_ = await _asked(cli, [*cli.as_in_a_run, *command, "--help"])
    usage = re.compile(rf"\s*usage: {re.escape(question)}(\s|$)", re.IGNORECASE)
    return ended.code == 0 and any(usage.match(line) for line in help_.splitlines())


async def _sign_in(cli: Cli) -> SignIn:
    if not await _has_command(cli, cli.status):
        return SignIn()
    # What it says can name the user's account, so it is only looked at here, and never shown or logged.
    ended, said = await _asked(cli, [*cli.as_in_a_run, *cli.status])
    if cli is CLIS["claude"]:
        with suppress(ValueError):
            told = json.loads(said)
            if isinstance(told, dict) and isinstance(told.get("loggedIn"), bool):
                method = told.get("authMethod")
                return SignIn(told["loggedIn"], CLAUDE_BILLING.get(str(method)) if told["loggedIn"] else None)
        return SignIn()
    lines = [line.strip().lower() for line in (said + "\n" + ended.stderr).splitlines()]
    if ended.code == 0:
        if "logged in using chatgpt" in lines:
            return SignIn(True, "plan")
        # It shows part of the key after these words.
        by_key = any(line.startswith(("api key configured", "logged in using an api key")) for line in lines)
        return SignIn(True, "api_key" if by_key else None)
    # It ends the same way for other errors, which can have these words in them.
    return SignIn(False) if ended.code == 1 and "not logged in" in lines else SignIn()


def claude_models() -> list[str]:
    return [*CLAUDE_ALIASES] if _find(CLIS["claude"]) else []


def codex_models() -> list[str] | None:
    """The models that Codex would offer the user, in its order, or None if it doesn't say."""
    return anyio.run(_codex_models) if _find(CLIS["codex"]) else None


async def _codex_models() -> list[str] | None:
    # https://learn.chatgpt.com/docs/developer-commands?surface=cli
    cli, command = CLIS["codex"], ("debug", "models")
    if not await _has_command(cli, command):
        return None
    ended, said = await _asked(cli, [*cli.as_in_a_run, *command])
    found = _decode(said.encode()).get("models")
    if ended.code != 0 or not isinstance(found, list):
        return None
    listed = [m for m in found if isinstance(m, dict) and m.get("visibility") == "list"]
    listed = [m for m in listed if isinstance(m.get("slug"), str) and MODEL.fullmatch(m["slug"])]
    order = [m["priority"] if isinstance(m.get("priority"), int) else math.inf for m in listed]
    return [m["slug"] for _, m in sorted(zip(order, listed, strict=True), key=lambda pair: pair[0])] or None


async def _asked(cli: Cli, args: list[str]) -> tuple["_Ended", str]:
    lines: list[bytes] = []
    try:
        ended = await _run(cli, args, lines.append, env=environment(cli), seconds=LOOK_TIMEOUT_S)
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
    programs: Collection[str] = (),
    tools: bool = False,
    web: bool = False,
    copy_of: Path | None = None,
    api_key: bool = False,
    keep_steps: Callable[[dict], None] | None = None,
) -> Answer:
    """The CLI's answer. With `tools`, for an agent under test, it can work with files and commands in its folder.
    Without, it reads the prompt and answers. `web` lets it search the web too. `programs` are the names of the `files`
    that can be run. With `api_key`, Claude Code runs on the user's Anthropic API key and not on their sign-in.

    With `copy_of`, the files are a copy of some of that repository's, which Claude Code can read and search, and it can
    do nothing else. Codex can't be asked for that: it reads files by running commands, which can read any file.

    With `keep_steps`, what Claude Code did on the way to the answer is given to that as it comes, in the form
    of agent_steps.AGENT_STEPS, so that a run that fails part-way still has what it did."""
    _check_model(model)
    title = CLIS[cli].title
    prompt = prompt.encode("utf-8", errors="replace").decode()
    if copy_of and (cli != "claude" or tools or web):
        raise CliError(f"{title} can't be kept to reading files.")
    if cli == "claude":
        args = _claude_reading_args(model, copy_of) if copy_of else _claude_args(model, tools, web)
    else:
        args = [*_codex_args(model, tools, web), *_without_skills(), "-"]
    env = environment(CLIS[cli], api_key=api_key)
    if cli == "claude" and not tools:
        # Besides what _message does. An agent's own skills can name files this way.
        env["CLAUDE_CODE_DISABLE_FILE_MENTIONS"] = "1"
    steps = Steps(keep_steps) if keep_steps and cli == "claude" else None
    lines: list[dict] = []
    message = None

    def hear(raw: bytes) -> None:
        nonlocal message
        line = _decode(_without_keys(raw, env))
        # Each piece of a message as it is written. The whole message comes after, in a line of its own.
        if line.get("type") == "stream_event":
            return
        if said := _failure_message(line):
            message = _redacted(said)
            if line.get("type") == "result":
                # Kept as the agent's answer, with its steps.
                line["result"] = message
        lines.append(line)
        if steps is not None:
            steps.add(line)

    while not _slots.acquire(blocking=False):
        await anyio.sleep(0.1)
    try:
        ended = await _run(
            CLIS[cli],
            args,
            hear,
            env=env,
            prompt=json.dumps(_message(prompt)) + "\n" if cli == "claude" else prompt,
            files=files,
            programs=programs,
            some_will_do=copy_of is not None,
            seconds=RUN_TIMEOUT_S,
        )
    finally:
        _slots.release()
    if ended.code is None:
        said = f"It took longer than {RUN_TIMEOUT_S // 60} minutes, so gg-eval stopped it."
        raise CliError(f"{title}: {said}" + (f" {ended.short(message)}" if message else ""))
    if ended.code != 0:
        why = ended.short(message) if message else ended.last_words()
        # As Claude Code says it when failIfUnavailable stops it.
        if "sandbox required but unavailable" in why.lower():
            raise CliError(_no_sandbox(why))
        raise CliError(f"{title}: {why}")
    answer = _claude_answer(lines) if cli == "claude" else _codex_answer(lines)
    if answer is None:
        raise CliError(f"{title}: {ended.short(message)}" if message else f"{title} finished without an answer")
    if cli == "claude":
        answer.ran_on = _ran_on(lines)
    return answer


class Conversation:
    """A conversation with Claude Code under these instructions, which take the place of its own.

    It is one process from the first message to `end`, so Claude Code has each side's words as that side's, as a model
    behind an API would. It has no tools."""

    def __init__(self, instructions: str, *, model: str) -> None:
        _check_model(model)
        self.model = model
        self.instructions = instructions
        self.env = environment(CLIS["claude"]) | TALKING
        self.running: asyncio.Task[_Ended] | None = None
        self._tell, self._told = anyio.create_memory_object_stream[str](math.inf)
        self._hear, self._heard = anyio.create_memory_object_stream[dict](math.inf)

    async def say(self, text: str) -> Answer:
        while not _slots.acquire(blocking=False):
            await anyio.sleep(0.1)
        try:
            return await self._say(text)
        finally:
            _slots.release()

    async def _say(self, text: str) -> Answer:
        title, said = CLIS["claude"].title, json.dumps(_message(text)) + "\n"
        if self.running is None:
            self.running = asyncio.create_task(self._run(said))
        else:
            self._tell.send_nowait(said)
        lines: list[dict] = []
        with anyio.move_on_after(RUN_TIMEOUT_S) as limit:
            async for line in self._heard:
                lines.append(line)
                if line.get("type") == "result":
                    break
        folder = next((x["cwd"] for x in lines if isinstance(x.get("cwd"), str)), None)
        message = next(filter(None, map(_failure_message, reversed(lines))), None)
        message = message and Paths(folder)(_redacted(message))[:MOST_ERROR_CHARS]
        if limit.cancelled_caught:
            raise CliError(f"{title}: It took longer than {RUN_TIMEOUT_S // 60} minutes, so gg-eval stopped it.")
        if message:
            raise CliError(f"{title}: {message}")
        if not lines or lines[-1].get("type") != "result":
            raise CliError(f"{title}: {(await self.running).last_words()}")
        answer, names = _claude_answer(lines), _spoke(lines)
        # Without a model's message, Claude Code has answered by itself, as it does for a command of its own.
        if answer is None or not names:
            raise CliError(f"{title} finished without an answer")
        answer.ran_on = names[-1]
        return answer

    async def _run(self, said: str) -> "_Ended":
        def hear(raw: bytes) -> None:
            self._hear.send_nowait(_decode(_without_keys(raw, self.env)))

        name = "instructions.txt"
        with self._hear:
            return await _run(
                CLIS["claude"],
                _claude_talking_args(self.model, name),
                hear,
                env=self.env,
                prompt=said,
                files={name: self.instructions.encode("utf-8", errors="replace")},
                seconds=math.inf,
                more=self._told,
            )

    async def end(self) -> None:
        """Ends the process, if there is one."""
        if self.running is not None:
            with anyio.CancelScope(shield=True):
                self.running.cancel()
                await asyncio.wait({self.running})
            if not self.running.cancelled():
                # Looked at, as asyncio complains of one that nobody has.
                self.running.exception()


def _message(text: str) -> dict:
    """What Claude Code reads as the user's message, in two parts that together are the text.

    Much of the text is an eval's, an agent's or a repository's, which has no say in what is read or run. Claude Code
    looks for its own commands, such as /help, and for files to add only in the last part. Split before its last
    character, the text has neither there."""
    cut = len(text.rstrip()) - 1
    parts = [text[:cut], text[cut:]] if text[: max(cut, 0)].strip() else [text]
    return {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "text", "text": part} for part in parts]},
        "parent_tool_use_id": None,
    }


def _without_skills() -> list[str]:
    """Options that turn off every skill of Codex's, and of the user's own by its file.

    Codex adds the instructions of any skill that its prompt names with a $, whoever wrote that, and has no setting for
    not doing so. These don't depend on the prompt: a program's arguments can be seen by every user of the computer, and
    can only be so long."""
    files = _skills_of_the_user()
    for file in files:
        try:
            str(file).encode()
        except UnicodeEncodeError:
            folder = str(file.parent).encode(errors="backslashreplace").decode()
            raise CliError(
                f"gg-eval can't turn off the Codex skill in {folder}, which it has to, as the name isn't UTF-8."
                " Rename the folder, or use another model."
            ) from None
    skills = ",".join(f"{{path={_toml(file.as_posix())},enabled=false}}" for file in files)
    own = f"skills.config=[{skills}]"
    if len(own) > MOST_SKILLS_CHARS["shell" if _in_a_shell(_find(CLIS["codex"]) or "") else sys.platform]:
        raise CliError(TOO_MANY_SKILLS)
    return ["--disable", "plugins", "-c", "skills.bundled.enabled=false", "-c", own]


def _skill_folders() -> list[Path]:
    """Where Codex looks for the user's skills."""
    home, temp = Path.home(), Path(tempfile.gettempdir()).resolve()
    everyones = Path("/etc/codex")
    if sys.platform == "win32":
        everyones = Path(os.environ.get("ProgramData", "C:/ProgramData"), "OpenAI/Codex")
    # With a repository around the temporary folder, Codex takes those on the way to it too.
    around = [folder / name for folder in (temp, *temp.parents) for name in (".agents", ".codex")]
    own = [Path(os.environ.get("CODEX_HOME") or home / ".codex"), home / ".agents"]
    return [folder / "skills" for folder in (*own, everyones, *around)]


def _skills_of_the_user() -> list[Path]:
    """The files of all of the user's skills. Codex's own are elsewhere, in a folder that starts with a dot."""
    left = [(folder, 0) for folder in _skill_folders()]
    found: set[Path] = set()
    seen: dict[Path, int] = {}
    while left:
        path, depth = left.pop()
        try:
            real = Path(os.path.realpath(path, strict=True))
            if path.name == "SKILL.md":
                found.add(real)
                continue
            # As deep as Codex goes, and through links as it does, which can lead back.
            if depth > SKILL_FOLDERS_DEEP or seen.get(real, depth + 1) <= depth:
                continue
            names = os.listdir(real)
        except OSError as err:
            # Not there, not a folder, or not for this user to read, so not for Codex either.
            if err.errno in (errno.ENOENT, errno.ENOTDIR, errno.EACCES, errno.EPERM, errno.ELOOP):
                continue
            where = str(path).encode(errors="backslashreplace").decode()
            raise CliError(
                f"gg-eval couldn't look for Codex skills, which it has to turn off, in {where}: {err.strerror or err}."
                " Try again, or use another model."
            ) from None
        seen[real] = depth
        if len(seen) > MOST_SKILL_FOLDERS:
            raise CliError(TOO_MANY_SKILLS)
        left += [(real / name, depth + 1) for name in names if not name.startswith(".")]
    return sorted(found)


def _toml(text: str) -> str:
    """The text in TOML's quotes, with whatever TOML or a shell on Windows would act on by its number."""
    return '"' + re.sub(r"[^A-Za-z0-9_:/.-]", lambda c: f"\\U{ord(c[0]):08X}", text) + '"'


def _claude_args(model: str, tools: bool, web: bool) -> list[str]:
    # Denied, which nothing can allow again, such as a skill's allowed-tools.
    denied = [*(() if web else ("WebFetch", "WebSearch")), *(() if agents_can_run_commands() else SHELL_TOOLS)]
    # Nobody is there to approve these when Claude Code asks. What is denied stays so.
    allowed = ["Skill", *(("WebSearch", "WebFetch") if web else ())]
    limits = ("--allowedTools", ",".join(allowed), *(("--disallowedTools", ",".join(denied)) if denied else ()))
    return [
        *("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"),
        *("--include-partial-messages", "--model", model),
        # It edits files only in its folder, and runs commands only in its own sandbox.
        *("--permission-mode", "acceptEdits", "--settings", _claude_settings(tools)),
        # Without the user's own settings, hooks and MCP servers, and without adding to their sessions.
        *("--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence"),
        *(limits if tools else ("--tools", "")),
    ]


def _claude_reading_args(model: str, copy_of: Path) -> list[str]:
    denied = (*SHELL_TOOLS, "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Agent", "Skill")
    return [
        *("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"),
        *("--include-partial-messages", "--model", model),
        # Nobody is there to approve anything, such as reading a file outside its folder.
        *("--permission-mode", "default", "--settings", _claude_settings(False, copy_of)),
        *("--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence"),
        *("--tools", ",".join(READING_TOOLS), "--disallowedTools", ",".join(denied)),
    ]


def _claude_talking_args(model: str, instructions: str) -> list[str]:
    return [
        *("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", model),
        # A file, as a shell on Windows would act on what is in them.
        *("--system-prompt-file", instructions, "--tools", "", "--disable-slash-commands"),
        *("--permission-mode", "default", "--settings", _claude_settings(False)),
        *("--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence"),
    ]


def _claude_settings(tools: bool, copy_of: Path | None = None) -> str:
    folders, files = list(CREDENTIAL_FOLDERS), list(CREDENTIAL_FILES)
    # The two can be kept somewhere else.
    moved = [os.environ.get(name, "") for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")]
    folders += [folder for folder in moved if os.path.isabs(folder)]
    if PLATFORM == "linux":
        # The environment of every program that the user runs, gg-eval's own keys included.
        folders.append("/proc")
    if os.path.isabs(zsh := os.environ.get("ZDOTDIR", "")):
        files += [f"{zsh.rstrip('/')}/{Path(file).name}" for file in CREDENTIAL_FILES if file.startswith("~/.z")]
    places = [*(f"{_as_in_a_rule(folder)}/**" for folder in folders), *map(_as_in_a_rule, files)]
    # Edit is for every tool that writes files. The agent's own folder is in the home folder on Windows, where it has to
    # be able to write.
    kept = places if _temp_in_home() else [*places, "~/**"]
    unread = places
    if copy_of:
        # It has the copy to read, and needs nothing else.
        unread = [*kept, f"{_as_in_a_rule(str(copy_of))}/**", "//**/.env", "//**/.env.*"]
    settings = {
        # Those of the agent's own skills too, which would run outside the sandbox.
        "disableAllHooks": True,
        # For the tools that read and write files, which don't run in the sandbox.
        "permissions": {"deny": [*(f"Read({place})" for place in unread), *(f"Edit({place})" for place in kept)]},
        "sandbox": {
            "enabled": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            # It would run commands without one. It has none on Windows, and wouldn't start.
            **({"failIfUnavailable": True} if tools and agents_can_run_commands() else {}),
            "filesystem": {
                "denyRead": [*folders, *files],
                # Claude Code runs one of these before each command, to set up its shell.
                "allowRead": [f"{moved[0] if os.path.isabs(moved[0]) else '~/.claude'}/shell-snapshots"],
            },
            "credentials": {"envVars": [{"name": name, "mode": "deny"} for name in (TOKEN, API_KEY)]},
        },
    }
    # Written so that a shell on Windows, which runs a .cmd file, finds nothing in a folder's name to act on.
    text = json.dumps(settings, separators=(",", ":"))
    return re.sub(r"[&|<>^%! ]", lambda found: f"\\u{ord(found[0]):04x}", text)


def _temp_in_home() -> bool:
    temp, home = Path(tempfile.gettempdir()).resolve(), _id_on_disk(Path.home())
    return any(_id_on_disk(place) == home for place in (temp, *temp.parents))


def _as_in_a_rule(path: str) -> str:
    """A path as Claude Code's permission rules have it: ~/ for the home folder, and // for the top of the disk."""
    if path.startswith("~/"):
        return path
    windows = PureWindowsPath(path)
    if sys.platform == "win32" and re.fullmatch("[A-Za-z]:", windows.drive):
        return f"//{windows.drive[0].lower()}/" + "/".join(windows.parts[1:])
    return "/" + path.rstrip("/")


def _codex_args(model: str, tools: bool, web: bool) -> list[str]:
    return [
        *(("--search",) if web else ()),
        *("exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "--ephemeral"),
        # Codex searches the web by default, in a copy of it that OpenAI keeps.
        *(() if web else ("-c", 'web_search="disabled"')),
        *(() if tools else (part for feature in CODEX_TOOLS for part in ("--disable", feature))),
        # Nobody is there to approve anything, so what the sandbox doesn't allow fails.
        *("-c", 'approval_policy="never"', "-m", model, "--sandbox", "workspace-write" if tools else "read-only"),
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


def _without_keys(raw: bytes, env: dict[str, str]) -> bytes:
    """A line of a CLI's output without the keys in it, which would be kept with the answer and the steps."""
    text = raw.decode("utf-8", errors="surrogateescape")
    return own_keys.without_models_keys(text, env).encode("utf-8", errors="surrogateescape")


def _redacted(text: str) -> str:
    """What a CLI says about itself, without the secrets in gg-eval's environment."""
    from gg_eval.agents import redact_part

    return redact_part(text, start=True)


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
        from gg_eval.agents import redact_part

        said = Paths(self.folder)(redact_part(self.stderr))[-MOST_ERROR_CHARS:]
        return said or f"It stopped with exit code {self.code}."


async def _run(
    cli: Cli,
    args: list[str],
    hear: Callable[[bytes], None],
    *,
    env: dict[str, str],
    seconds: float,
    prompt: str = "",
    files: dict[str, bytes] | None = None,
    programs: Collection[str] = (),
    some_will_do: bool = False,
    more: ObjectReceiveStream[str] | None = None,
) -> _Ended:
    """Runs a CLI in a private folder of its own, under process_guard.py, and gives `hear` each line of its output.
    With `more`, it reads whatever comes there after the prompt too.

    However this ends, or gg-eval itself does, the guard ends the CLI and deletes the folder. If the guard is killed as
    well, or never gets the job, the folder is left for _delete_old_folders.
    """
    path = _find(cli)
    if path is None:
        raise CliError(_missing(cli.title))
    _delete_old_folders()
    # Its real path, which is the one that a CLI gives for it.
    folder = Path(tempfile.mkdtemp(prefix=FOLDER_PREFIX)).resolve()
    try:
        _write(folder, files or {}, programs, some_will_do)
        job = {"command": _command_line(path, args), "folder": str(folder), "env": env, "prompt": prompt}
        job["talks"] = more is not None
        guard = await anyio.open_process([sys.executable, "-I", str(GUARD)], env=env, start_new_session=True)
        assert guard.stdin and guard.stdout and guard.stderr
        stderr, talking = bytearray(), anyio.CancelScope()

        async def pass_on(more: ObjectReceiveStream[str]) -> None:
            with talking, suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
                async for said in more:
                    assert guard.stdin
                    await guard.stdin.send(said.encode())

        async with anyio.create_task_group() as readers:
            readers.start_soon(_read_lines, guard.stdout, hear)
            readers.start_soon(_read_end, guard.stderr, stderr)
            try:
                with anyio.move_on_after(seconds) as limit:
                    with suppress(anyio.BrokenResourceError):
                        await guard.stdin.send(json.dumps(job).encode() + b"\n")
                    if more is not None:
                        readers.start_soon(pass_on, more)
                    await _end_of(guard)
            finally:
                talking.cancel()
                await _stop(guard)
                readers.cancel_scope.deadline = anyio.current_time() + DRAIN_S
        code = None if limit.cancelled_caught else guard.returncode
        return _Ended(code, stderr.decode("utf-8", errors="replace"), str(folder))
    finally:
        delete(folder)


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


def environment(cli: Cli, *, api_key: bool = False) -> dict[str, str]:
    """The environment that a CLI runs in. Anything else it should get has to be added here by name.

    With `api_key`, for Claude Code, the user's Anthropic API key in place of their sign-in.
    """
    names = PASSED_ON | cli.passed_on | (PASSED_ON_WINDOWS if sys.platform == "win32" else set())
    if api_key:
        names = (names | {API_KEY}) - {TOKEN}
    # The user's own, without what gg-eval has for its own models, but for a key that the agent was set to run on.
    env = {name: value for name, value in own_keys.for_agents().items() if name in names}
    if api_key and (key := own_keys.agent_key("ANTHROPIC")):
        env[API_KEY] = key.value
    return env | {"PATH": os.pathsep.join(_folders())}


_repo: Path | Literal["not said"] | None = "not said"
"""The folder whose agents gg-eval runs, or None when it wasn't given one."""


def for_agents_of(repo: Path | None) -> None:
    """Keeps programs in this repository, which can be anyone's, from being taken for the user's own CLIs.

    First in every command: looking for a CLI before it fails, so that none can be started in the wrong order."""
    global _repo
    _repo = repo.resolve() if repo else None
    # What the CLI of another repository's user said isn't this one's.
    _sign_ins.clear()


def _untrusted() -> list[Path]:
    """The folder that gg-eval was given, or else is in, and every repository around it, as one can be in another."""
    if _repo == "not said":
        raise RuntimeError("for_agents_of comes before anything that looks for a CLI")
    try:
        here, home = _repo or Path.cwd().resolve(), Path.home().resolve()
    except (OSError, RuntimeError):
        return []
    # A file in a submodule or a worktree.
    around = {above for above in (here, *here.parents) if (above / ".git").exists()}
    # A repository that holds the home folder holds the user's own programs too, and so can a folder that isn't one.
    holds_home = {_id_on_disk(above) for above in (home, *home.parents)}
    return [folder for folder in {_repo, *around} if folder and _id_on_disk(folder) not in holds_home]


def _folders() -> list[str]:
    """The folders on PATH that a CLI is looked for in, and gets.

    Without those whose place depends on the folder a program runs in, those of the repository or of any Node.js
    project, and gg-eval's own Python environment, which uv puts first: an agent that ran `python` would use that.
    """
    own = Path(sys.executable).parent if sys.prefix != sys.base_prefix else None
    folders = os.environ.get("PATH", "").split(os.pathsep)
    untrusted = _untrusted()
    return [f for f in folders if os.path.isabs(f) and Path(f) != own and not _of_a_project(Path(f), untrusted)]


def _of_a_project(path: Path, untrusted: list[Path]) -> bool:
    """Whether a folder or program is in one of these folders or a Node.js project's, or leads there."""
    try:
        places = [path, *path.parents, path.resolve(), *path.resolve().parents]
    except (OSError, RuntimeError):
        return True
    if any((place.parent.name.lower(), place.name.lower()) == ("node_modules", ".bin") for place in places):
        return True
    # As the disk has them, whatever links or capitals a path is written with.
    ids = {_id_on_disk(folder) for folder in untrusted} - {None}
    return any(_id_on_disk(place) in ids for place in places)


def _id_on_disk(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_dev, found.st_ino


def _find(cli: Cli) -> str | None:
    return _on_path(cli.command)


def _on_path(command: str) -> str | None:
    # Not shutil.which, which on Windows looks in the current folder first, and that can be someone else's repository.
    untrusted = _untrusted()
    for folder in _folders():
        for ending in (".exe", ".cmd", ".bat") if sys.platform == "win32" else ("",):
            path = os.path.join(folder, command + ending)
            # One that is a link into a repository is the repository's.
            if os.path.isfile(path) and os.access(path, os.X_OK) and not _of_a_project(Path(path), untrusted):
                return path
    return None


def _in_a_shell(path: str) -> bool:
    return path.lower().endswith((".cmd", ".bat"))


def _command_line(path: str, args: list[str]) -> list[str] | str:
    if _in_a_shell(path):
        # Windows runs these in a shell. No argument has a character it would act on: see MODEL, _claude_settings and
        # _toml.
        return f'"{path}" {subprocess.list2cmdline(args)}'
    return [path, *args]


def _write(folder: Path, files: dict[str, bytes], programs: Collection[str], some_will_do: bool = False) -> None:
    """Writes an agent's files in its folder, which is new, so that there is no link in it to follow.

    With `some_will_do`, one that this disk can't have is left out, such as a name that is too long or that differs from
    another's only in its capitals.
    """
    for name, data in files.items():
        path = PurePath(name)
        if path.is_absolute() or path.drive or path.root or ".." in path.parts or not path.parts:
            raise CliError(f"{name!r} isn't a path inside the agent's folder.")
        target = folder / path
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # Fails for anything that is there already.
            with target.open("xb") as f:
                f.write(data)
        except OSError as err:
            if not some_will_do:
                raise
            if err.errno in (errno.ENOSPC, errno.EDQUOT):
                raise CliError(f"There's no room for a copy of the code in {folder.parent}.") from None
            continue
        if name in programs:
            target.chmod(0o700)


@cache
def _delete_old_folders() -> None:
    """Deletes what a run left when its guard was killed too, as Windows does when the app stops the engine."""
    with suppress(OSError):
        for entry in os.scandir(tempfile.gettempdir()):
            with suppress(OSError):
                if FOLDER.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                    if time.time() - entry.stat(follow_symlinks=False).st_mtime > OLD_FOLDER_S:
                        delete(Path(entry.path))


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


def _spoke(lines: list[dict]) -> list[str]:
    """The model of each message in Claude Code's own turns, and not of a subagent that it started."""
    messages = [x.get("message") for x in lines if x.get("type") == "assistant" and not x.get("parent_tool_use_id")]
    said = [m.get("model") for m in messages if isinstance(m, dict)]
    # A message that Claude Code wrote itself has <synthetic>, which isn't the name of one.
    return [name for name in said if isinstance(name, str) and MODEL.fullmatch(name)]


def _ran_on(lines: list[dict]) -> str | None:
    """The model of the last message."""
    names = _spoke(lines)
    if not names:
        first = next((x.get("model") for x in lines if x.get("type") == "system" and x.get("subtype") == "init"), None)
        first = first.removesuffix("[1m]") if isinstance(first, str) else ""
        names = [first] if MODEL.fullmatch(first) else [None]
    return names[-1]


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
        output = ModelOutput.from_content(model=answer.ran_on or self.model_name, content=answer.text)
        output.usage = answer.usage
        return output


@modelapi(name=CLIS["claude"].provider)
class ClaudeCodeModel(_OwnModel):
    cli = "claude"


@modelapi(name=CLIS["codex"].provider)
class CodexModel(_OwnModel):
    cli = "codex"
