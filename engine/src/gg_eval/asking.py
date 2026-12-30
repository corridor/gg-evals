"""How a command or a web address is asked: where the question goes in it, and where the answer is in what comes
back. See CommandAgent and HttpAgent in agents.py."""

import itertools
import json
import re
import sys
from collections.abc import Iterable
from typing import Any

import httpx2

from gg_eval import models, own_keys

QUESTION = "{question}"
"""What stands for the question in a command's arguments and a request's body."""
VARIABLE = re.compile(r"\{([A-Z_][A-Z0-9_]*)\}")
"""What stands for an environment variable in a header. Only capitals, as a key there by mistake often has others."""
CHAT = "/chat/completions"
"""Where an API that works like OpenAI's is asked, below its address."""
CHAT_ANSWER = "choices.0.message.content"

# Whatever these are given is put together and read as code, even an argument by itself.
READS_CODE = {"cmd", "powershell", "pwsh", "ssh", "wsl"}
# What comes after one of these is code to sh, Python, Node, Perl and others.
CODE_OPTION = re.compile(r"-[a-z]{0,2}[ce]|--eval|--exec|--command", re.IGNORECASE)
# Reads its first argument that is no option as a program, or standard input without one.
INTERPRETER = re.compile(
    r"(python|pypy|node|nodejs|deno|bun|tsx|ts-node|ruby|jruby|perl|php|lua|luajit|r|rscript|julia|groovy|osascript|tclsh"
    r"|(ba|z|da|k|a|fi|c|tc)?sh|[gmn]?awk|sed)[\d.]*"
)
# And also as code after one of these, of which some are ordinary options to the program itself.
ALSO_CODE = re.compile(r"-[a-z]{0,2}[pr][a-z]?|--print|--run|--require|--import", re.IGNORECASE)

SECRET_HEADER = re.compile("AUTH|COOKIE|CREDENTIAL|KEY|PASS|SECRET|SIGNATURE|TOKEN", re.IGNORECASE)
# How the keys of well-known services start. None is ever needed in gg-eval.yaml, as an agent has the environment.
KNOWN_KEY = re.compile(r"\b(sk-|sk_|gh[pousr]_|github_pat_|xox[a-z]-|hf_|AIza|AKIA|eyJ)[\w-]{12,}")
LONG_WORD = re.compile(r"[\w-]{24,}")
# What is around a key in its header, such as `Bearer `.
MOST_AROUND_A_KEY = 20
OWN_HEADERS = {"connection", "content-length", "host", "transfer-encoding"}
KEYS_NAME = re.compile("(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?)$")

MOST_REPLY_BYTES = 20_000_000
CONNECT_TIMEOUT_S = 30


class AskError(Exception):
    """Why there is no answer, and what the agent said instead, all of it. That can have a key in it, which goes before
    any of it is cut: see where this is caught."""

    def __init__(self, why: str, said: str | None = None) -> None:
        super().__init__(why)
        self.said = said


def command_problem(command: list[str]) -> str | None:
    """Why a question can't go where a command has it, or None if it can."""
    if not command or not command[0].strip() or any("\0" in part for part in command):
        return "has to be a list that starts with a program, such as [node, bot.js]"
    if QUESTION in command[0]:
        return f"can't have {QUESTION} as the program to start"
    names = [re.split(r"[\\/]", part)[-1].lower().removesuffix(".exe") for part in command]
    # Something else can start one, as `uv run python` does. What comes after its program goes to that.
    one = next((n for n, name in enumerate(names) if INTERPRETER.fullmatch(name)), 0)
    asks_there = False
    for n, part in enumerate(command):
        if QUESTION not in part:
            continue
        asks_there = True
        option = part.partition(QUESTION)[0].rstrip("=")
        if (
            names[0] in READS_CODE
            or CODE_OPTION.fullmatch(command[n - 1])
            or CODE_OPTION.fullmatch(option)
            or (INTERPRETER.fullmatch(names[one]) and one < n and not _is_after_program(command[one + 1 : n], option))
        ):
            return (
                f"has {QUESTION} where it could be run as code. Put it after your own program's file, or leave it out,"
                " and the question comes on standard input"
            )
    if not asks_there and _reads_code_from_input(names[one], command[one + 1 :]):
        return "would run the question as code, which comes on standard input. Name your own program's file in it"
    return None


def _is_after_program(before: list[str], option: str) -> bool:
    """Whether what comes next goes to the program that an interpreter runs, and not to the interpreter."""
    before = [part for part in before if part != "run"]
    if "eval" in before:
        # As in `deno eval`.
        return False
    first = next((n for n, part in enumerate(before) if not part.startswith("-")), None)
    if first is None:
        return False
    # After an option, what looks like the program can be the option's value, and more options can follow.
    return first == 0 or not any(ALSO_CODE.fullmatch(part) for part in (*before, option))


def _reads_code_from_input(name: str, arguments: list[str]) -> bool:
    if name not in READS_CODE and not INTERPRETER.fullmatch(name):
        return False
    options = list(itertools.takewhile(lambda part: part.startswith("-"), arguments))
    if "-" in options:
        return True
    has_code = any(re.match(r"-[ce].|--(eval|exec|command|print)=", part) for part in options)
    return len(options) == len(arguments) and not has_code


def with_question(command: list[str], question: str) -> tuple[list[str], str]:
    """A command's arguments for one question, and its standard input. Fails for a question that the program could take
    for something else, rather than change it."""
    if not any(QUESTION in part for part in command):
        return command, question
    instead = f"Leave {QUESTION} out of `command`, and the question comes on standard input."
    if "\0" in question:
        raise AskError(f"The question has a character that no argument can have. {instead}")
    # Many programs read a file for an argument that starts with it, such as curl.
    if question.startswith("@"):
        raise AskError(f"The question starts with @, which the command could take for a file's name. {instead}")
    options = ("-", "/") if sys.platform == "win32" else ("-",)
    for n, part in enumerate(command):
        if part.startswith(QUESTION) and question.startswith(options) and "--" not in command[:n]:
            raise AskError(
                f"The question starts with {question[0]}, so the command could take it for an option. Put `--` before"
                f" {QUESTION} if the command knows it. Or: {instead}"
            )
    return [part.replace(QUESTION, question) for part in command], ""


def in_body(value: Any, question: str) -> Any:
    """A request's body with the question in it, always inside a text, so that it can't be read as more JSON."""
    if isinstance(value, str):
        return value.replace(QUESTION, question)
    if isinstance(value, list):
        return [in_body(item, question) for item in value]
    if isinstance(value, dict):
        return {name: in_body(item, question) for name, item in value.items()}
    return value


def has_question(value: Any) -> bool:
    return in_body(value, "") != value


def pick(said: str, path: str) -> str:
    """The text at a path such as choices.0.message.content in an answer that is JSON."""
    try:
        found = json.loads(said)
    except (ValueError, RecursionError):
        raise AskError("It answered with something that isn't JSON", said) from None
    for part in path.split("."):
        if isinstance(found, dict) and part in found:
            found = found[part]
        elif isinstance(found, list) and part.isdecimal() and len(part) < 10 and int(part) < len(found):
            found = found[int(part)]
        else:
            raise AskError(f"Its answer has no `{path}`", said)
    if not isinstance(found, str):
        kind = "empty" if found is None else f"{type(found).__name__}, not text"
        raise AskError(f"`{path}` in its answer is {kind}", said)
    return found


def address_problem(url: str) -> str | None:
    """Why an agent can't be asked at an address, to follow its name, or None if it can."""
    if problem := own_keys.address_problem(url):
        return problem
    # Which programs read in different ways, so that it could be another address than the one that was agreed to.
    if not url.isascii() or "\\" in url:
        return "has to be in plain letters, digits and signs."
    return None


def header_problem(name: str, value: str) -> str | None:
    """Why a header can't be in gg-eval.yaml, or None if it can. Never with its value, which could be a key."""
    if not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+", name) or name.lower() in OWN_HEADERS:
        return "one of `headers` has a name that gg-eval can't send"
    around = VARIABLE.sub("", value)
    named = around != value
    if SECRET_HEADER.search(name) and (not named or len(around) > MOST_AROUND_A_KEY):
        return _write_a_variable(name)
    if KNOWN_KEY.search(around) or LONG_WORD.search(around):
        return _write_a_variable(name)
    if "{" in around or "}" in around or not (around.isascii() and around.isprintable()):
        return f"the header {name} has to be plain text, with an environment variable as {{ITS_NAME}}"
    return None


def _write_a_variable(name: str) -> str:
    return (
        f"the header {name} has to name the environment variable that its key is in, such as `Bearer {{MY_API_KEY}}`."
        " A key doesn't belong in gg-eval.yaml"
    )


def key_problem(texts: Iterable[str]) -> str | None:
    """Why gg-eval won't write these in gg-eval.yaml, for a key in one of them. Never with the key."""
    values = own_keys.secrets(lambda name: KEYS_NAME.search(name.upper()))
    for text in texts:
        for name, value in values:
            if value in text:
                return f"That has the value of {name} in it, and gg-eval doesn't write a key in gg-eval.yaml."
        if KNOWN_KEY.search(text):
            return "That has what looks like a key in it, and gg-eval doesn't write one in gg-eval.yaml."
    return None


async def post(url: str, headers: dict[str, str], body: Any) -> str:
    """What an address answers with. Never through a redirect, as a key could go along to someone else."""
    here = models.is_here(url)
    try:
        # To this computer through no proxy.
        async with httpx2.AsyncClient(
            follow_redirects=False, timeout=httpx2.Timeout(None, connect=CONNECT_TIMEOUT_S), trust_env=not here
        ) as client:
            async with client.stream("POST", url, headers=headers, json=body) as response:
                status, data = response.status_code, bytearray()
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > MOST_REPLY_BYTES:
                        raise AskError(f"{url} answered with more than {MOST_REPLY_BYTES // 1_000_000} MB.")
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError) as err:
        raise AskError(f"{url} didn't answer: {str(err) or type(err).__name__}") from None
    if 300 <= status < 400:
        raise AskError(f"{url} sends gg-eval on to another address, so it stopped there. Use that address instead.")
    text = data.decode("utf-8", errors="replace")
    if not 200 <= status < 300:
        raise AskError(f"{url} answered with error {status}", text)
    return text
