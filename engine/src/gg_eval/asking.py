"""How a command or a web address is asked: where the question goes in it, and where the answer is in what comes
back. See CommandAgent and HttpAgent in agents.py."""

import json
import re
import sys
from collections.abc import Callable, Iterable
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

# Each runs a file that comes right after it. Without one, it runs code from its options or from standard input.
PYTHONS = {"python", "pythonw", "pypy", "py", "ipython"}
WITH_SUBCOMMANDS = {"node", "nodejs", "deno", "bun"}
INTERPRETERS = {
    *PYTHONS,
    *WITH_SUBCOMMANDS,
    *("tsx", "ts-node", "ruby", "jruby", "perl", "php", "lua", "luajit", "rscript", "julia", "groovy", "osascript"),
    *("tclsh", "sh", "ash", "bash", "dash", "zsh", "ksh", "mksh", "csh", "tcsh", "fish", "pwsh"),
}
# Each runs code even with a file's name after it: the name itself, or what comes on standard input.
RUNS_CODE_ANYWAY = {"cmd", "powershell", "awk", "gawk", "mawk", "nawk", "sed", "gsed", "r"}
# Each takes the program to start, or what it is given, to a shell, another computer or another user.
NEVER = {"ssh", "wsl", "sudo", "doas", "su", "xargs", "parallel", "docker", "podman", "kubectl"}
# Each starts the program that is named somewhere after it.
STARTERS = {
    *("env", "nice", "nohup", "time", "timeout", "gtimeout", "stdbuf", "setsid", "caffeinate", "arch", "busybox"),
    *("uv", "uvx", "poetry", "pipx", "pipenv", "pdm", "hatch", "rye", "pixi", "conda", "mamba", "micromamba"),
    *("npx", "npm", "pnpm", "pnpx", "yarn", "bunx", "corepack", "bundle", "mise", "asdf", "direnv", "dotenv", "nix"),
    *("make", "gmake", "just"),
}
STARTERS_OWN_WORDS = {"run", "exec", "x", "dlx", "tool"}
STANDARD_INPUT = re.compile(r"-|/dev/stdin|/(dev|proc/self)/fd/0")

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


def command_problem(command: list[str], is_own_file: Callable[[str], bool] = lambda part: True) -> str | None:
    """Why a command can't be asked a question, or None if it can. It is for mistakes that would run a question as code,
    and no sandbox: the user agrees to the whole command. `is_own_file` says whether a file is in the repository."""
    if not command or not command[0].strip() or any("\0" in part for part in command):
        return "has to be a list that starts with a program, such as [node, bot.js]"
    if QUESTION in command[0]:
        return f"can't have {QUESTION} as the program to start"
    if problem := _program_problem(command, is_own_file):
        return problem
    program, *later = command
    if _name(program) not in STARTERS:
        return None
    if any(QUESTION in part for part in later):
        return (
            f"can't have {QUESTION} after {_shown(program)}, which starts another program with it. Leave it out, and"
            " the question comes on standard input"
        )
    if all(re.match("-.", part) or part in STARTERS_OWN_WORDS for part in later):
        return f"doesn't say what {_shown(program)} starts"
    for n, part in enumerate(later):
        if STANDARD_INPUT.fullmatch(part):
            return f"could run the question as code, by the {part} in it. Name your own program's file instead"
        if re.match(r"\w+=", part):
            continue
        if re.search(r"\s", part.strip()) and any(_is_known(word) for word in part.split()):
            return "starts a program from inside one argument. Write each of its arguments by itself"
        if part.startswith("-"):
            continue
        if problem := _program_problem(later[n:], is_own_file):
            return problem
        if _name(part) in INTERPRETERS:
            # All that comes after its file goes to that.
            return None
    return None


def _program_problem(command: list[str], is_own_file: Callable[[str], bool]) -> str | None:
    program, *later = command
    name = _name(program)
    if name in RUNS_CODE_ANYWAY or name in NEVER:
        return f"can't start {_shown(program)}. Put that in a script, and start the script by its file"
    if name not in INTERPRETERS or _runs_own_file(name, later, is_own_file):
        return None
    module = " or `-m` and your own module" if name in PYTHONS else ""
    return (
        f"needs a file in your repository{module} right after {_shown(program)}, as anything else could run the"
        " question as code. Put the options in a script, or start the program by its file"
    )


def _runs_own_file(name: str, later: list[str], is_own_file: Callable[[str], bool]) -> bool:
    if name in PYTHONS and later[:1] == ["-m"]:
        # Some of Python's own run what they are given, such as `code` and `timeit`.
        module = later[1] if len(later) > 1 else ""
        return bool(re.fullmatch(r"\w+(\.\w+)*", module)) and module.split(".")[0] not in sys.stdlib_module_names
    if name in ("deno", "bun") and later[:1] == ["run"]:
        later = later[1:]
    if not later or later[0].startswith("-") or QUESTION in later[0]:
        return False
    # Without either, it is one of their subcommands first, such as `eval`.
    if name in WITH_SUBCOMMANDS and not re.search(r"[./\\]", later[0]):
        return False
    return is_own_file(later[0])


def _is_known(part: str) -> bool:
    return _name(part) in INTERPRETERS | RUNS_CODE_ANYWAY | NEVER


def _name(part: str) -> str:
    """A program's name without its folder, its version and what Windows adds."""
    name = re.sub(r"\.(exe|com|cmd|bat)$", "", re.split(r"[\\/]", part)[-1].lower())
    return re.sub(r"(?<=[a-z])-?\d[\d.]*t?$", "", name)


def _shown(program: str) -> str:
    """Without its folder, which can have a key in it, or characters that act on a terminal."""
    last = re.split(r"[\\/]", program)[-1]
    return last if last.isprintable() and not key_problem([last]) else "the program"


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
    except (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.ProxyError) as err:
        raise AskError(f"{url} couldn't be reached: {str(err) or type(err).__name__}") from None
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError) as err:
        raise AskError(f"{url} didn't answer: {str(err) or type(err).__name__}") from None
    if 300 <= status < 400:
        raise AskError(f"{url} sends gg-eval on to another address, so it stopped there. Use that address instead.")
    text = data.decode("utf-8", errors="replace")
    if not 200 <= status < 300:
        raise AskError(f"{url} answered with error {status}", text)
    return text
