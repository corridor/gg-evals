"""Why a task failed, in plain words, from the text of its error.

Only what the error itself says is recognized. Any other is shown as it is, without its traceback.
"""

import ast
import re
from collections.abc import Iterable
from dataclasses import dataclass

# gg-eval's own, whose text is a sentence already.
OWN = {"AgentError", "CliError", "DatasetError"}
AS_PYTHON_SHOWS_IT = re.compile(r"(\w+)\((.*)\)", re.DOTALL)
MOST_REASON_CHARS = 300
MOST_FAILURES = 20
"""Different ones that a result lists. Errors that each have an id of their own could be as many as the tasks."""

IN_THE_AGENT = "The problem is in your agent."
CHECK_COMMAND = "Check its `command` and `folder` in gg-eval.yaml, then run again."
STOPPED = "Your agent stopped with an error: "
NO_ANSWER = " didn't answer the agent: "
"""After the name of the model that a run put the agent on, and before its error. See other_model.py."""

TRACEBACK = "Traceback (most recent call last):"
FRAME = re.compile(r'^ *File "(.*)", line \d+.*$', re.MULTILINE)
RAISED = re.compile(r"((?:\w+\.)*)(\w+)(?:: (.*))?", re.DOTALL)
CUT = " … [cut]"
# What Python prints while it ends, after the error that ended it.
AFTERWARDS = re.compile(r"^Exception ignored ", re.MULTILINE)
# How the errors inside an exception group are set off.
IN_A_GROUP = re.compile(r"^ +\| ?|^ +\+[-+ ].*$", re.MULTILINE)

KEY_NAME = r"[A-Z][A-Z0-9_]*_(?:KEY|TOKEN)"
VARIABLE = r"(?: (?:environment|env) (?:variable|var))?"
# Never one in brackets, which is how `redact` writes the value of one that is set.
MISSING_KEY = (
    re.compile(
        r"\b(?:[Ss]et|setting|[Aa]dd|[Pp]rovide|[Ee]xport|[Dd]efine|[Mm]issing|find)(?: (?:the|an?|your|required))*"
        rf"{VARIABLE}:? [`'\"]?({KEY_NAME})\b"
    ),
    re.compile(
        rf"\b(?<!\[)({KEY_NAME})\b[`'\"]?{VARIABLE} (?:(?:is|was|must|has|needs)(?: to)? )?"
        r"(?:(?:not|be) (?:set|found|defined|provided)|missing|unset|required|empty)"
    ),
    re.compile(rf"\b(?<!\[)({KEY_NAME})\b[`'\"]?{VARIABLE} (?:isn't|wasn't) (?:set|found|defined|provided)"),
)
SET_KEY = re.compile(rf"\[({KEY_NAME})\]")
NO_KEY = re.compile(
    r"(?:didn't|did not) provide an api key|no api key|could not resolve authentication method|api key required"
    r"|api_key client option must be set|x-api-key header is required",
    re.IGNORECASE,
)
REFUSED_KEY = re.compile(
    r"incorrect api key|invalid api key|api key not valid|invalid x-api-key|invalid_api_key|authentication_error",
    re.IGNORECASE,
)
PACKAGE = re.compile(r"pip install (?:(?:-U|--upgrade) )?[\"'`]?([A-Za-z0-9][\w.-]*(?:\[[\w,-]+\])?)")
MODULE = re.compile(r"No module named '([^']+)'")
NO_MODEL = (
    # OpenAI, and the many that answer as it does.
    re.compile(r"[Mm]odel `([^`\s]+)` does not exist"),
    re.compile(r"does not have access to model [`'\"]([^`'\"\s]+)"),
    # Anthropic.
    re.compile(r"not_found_error.{0,40}?model: ([\w.:/@-]+)", re.DOTALL),
    # Ollama.
    re.compile(r"model ['\"]([^'\"\s]+)['\"] not found(?:, try pulling| \(status code: 404\))"),
    # Google.
    re.compile(r"\bmodels/([\w.-]+) is not found"),
)
RETIRED = re.compile(r"[Mm]odel [`'\"]?[^`'\"\s]+[`'\"]? has been (?:deprecated|retired|shut down|removed)")
TITLES = {"openai": "OpenAI", "anthropic": "Anthropic"}
"""Those with a key of the person's own, as the app calls them."""
# What agents.py and asking.py say of a command or a web address, and never of what one of those answered.
NOT_STARTED = re.compile(r"couldn't start ([^\n]+): ")
EXITED = re.compile(r"failed\. It ended with exit code (-?\d+):")
NOT_REACHED = re.compile(r"failed\. (https?://\S+) couldn't be reached: (.*)", re.DOTALL)
TURNED_DOWN = re.compile(r"failed\. (https?://\S+) answered with error (401|403)\b")
SHELLS_NOT_FOUND = "127"
"""How a shell, `env` and others end when there is no program with the name that they were to start."""
SAYS_AN_ERROR = re.compile(r"^(?:[\w.]*(?:error|exception)|panic|fatal)\b.*$", re.IGNORECASE | re.MULTILINE)
TIMEOUT = re.compile(r".*(?:Timeout|TimeoutError|TimeoutException|TimeoutExpired|DeadlineExceeded)")


@dataclass(frozen=True)
class Failure:
    reason: str
    """In a sentence."""
    help: str | None = None
    """Whose problem it is and what to do, for an agent's."""
    setup: bool = False
    """Whether it's in how the agent is set up, so that every task would fail the same way."""
    python: bool = False
    """Whether it can come of the Python that the agent runs in, or of what is installed there."""


def plain(error: str) -> str:
    """An error as text. Inspect logs most of them as Python shows them, such as AgentError('bot failed:\\n...')."""
    if not (shown := AS_PYTHON_SHOWS_IT.fullmatch(error.strip())):
        return plain_lines(error)
    name, inside = shown.groups()
    try:
        said = ast.literal_eval(f"({inside},)") if inside.strip() else ()
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return error
    text = ": ".join([part for part in said if isinstance(part, str)] or [str(part) for part in said])
    if name in OWN and text:
        return plain_lines(text)
    return plain_lines(f"{name}: {text}") if text else name


def plain_lines(text: str) -> str:
    """With the ends that lines have on Windows made plain ones. It prints one that is there already as \\r\\r\\n."""
    return re.sub(r"(?<!\r)\r+\n", "\n", text)


def end_of(printed: str, most: int) -> str:
    """The end of what an agent printed, from no later than the start of the error that ended it. That error comes
    after the last place in the code that its traceback names, by which `why` finds it."""
    start = max(0, len(printed) - most)
    found = _raised(printed)
    if found is None or found[0].start() >= start:
        return printed[start:]
    error = last_error(printed) or ""
    return error if len(error) <= most else f"{error[: most - len(CUT)]}{CUT}"


def last_error(printed: str) -> str | None:
    """The error of the last traceback, after the last place in the code that it names."""
    found = _raised(printed)
    return f"{found[0][0]}\n{printed[found[1] :]}" if found else None


def _raised(text: str) -> tuple[re.Match, int] | None:
    """The last place that the last traceback names, and where it gives its error, after that place's code."""
    if (after := AFTERWARDS.search(text)) and FRAME.search(text, 0, after.start()):
        text = text[: after.start()]
    frames = [*FRAME.finditer(text)]
    if not frames:
        return None
    error = re.compile(r"^\S", re.MULTILINE).search(text, frames[-1].end())
    return (frames[-1], error.start()) if error else None


def why(error: str, agent: str) -> Failure:
    """`error` is one that `plain` gave, for a task of the agent with this name."""
    if put_on := re.match(rf"(\S+){NO_ANSWER}(.*)", error, re.DOTALL):
        return _put_on(*put_on.groups())
    if not error.startswith(f"{agent} "):
        return Failure(_short(error))
    said = error.removeprefix(f"{agent} ")
    if took := re.match(r"took longer than (\d+) seconds", said):
        return Failure(
            f"Your agent took longer than {_time(int(took[1]))} to answer, so gg-eval stopped it.",
            f"{IN_THE_AGENT} Ask it something yourself to see what it waits for.",
        )
    if said.startswith("couldn't start:"):
        return Failure(
            f"Your agent {_short(said)}",
            "Check its `python` and `folder` in gg-eval.yaml, then run again.",
            setup=True,
            python=True,
        )
    if NOT_STARTED.match(said):
        return Failure(f"Your agent {_short(said)}", CHECK_COMMAND, setup=True)
    if reached := NOT_REACHED.match(said):
        return Failure(
            f"gg-eval couldn't reach your agent at {reached[1]}: {_short(reached[2])}",
            "Check that it is running, and its `url` in gg-eval.yaml, then run again.",
            setup=True,
        )
    if refused := TURNED_DOWN.match(said):
        return Failure(
            f"{refused[1]} turned gg-eval down with error {refused[2]}, as an address does without the right key.",
            "Check its `headers` in gg-eval.yaml, and the key in the environment variable that they name.",
            setup=True,
        )
    ended, _, printed = said.partition("\n")
    if exited := EXITED.fullmatch(ended):
        shown = _short(_its_error(printed)) or "It didn't say why."
        if exited[1] == SHELLS_NOT_FOUND:
            return Failure(f"Your agent starts a program that wasn't found: {shown}", CHECK_COMMAND, setup=True)
        return Failure(f"Your agent ended with exit code {exited[1]}: {shown}", IN_THE_AGENT)
    if ended not in ("failed:", "stopped:"):
        return Failure(_short(error))
    return _in_the_agent(printed)


def _put_on(model: str, said: str) -> Failure:
    """For the model that the agent was put on, which is gg-eval's to ask."""
    service, _, name = model.partition("/")
    title = TITLES.get(service)
    if REFUSED_KEY.search(said) or NO_KEY.search(said):
        if title:
            return Failure(
                f"{title} didn't accept your API key.",
                f"Any {title} model would fail the same way. Replace the key, or choose another company's model.",
                setup=True,
            )
        return Failure(
            f"{model} didn't accept its API key.",
            "The problem isn't in your agent. Check the key, or choose another model.",
            setup=True,
        )
    if any(pattern.search(said) for pattern in (*NO_MODEL, RETIRED)):
        if title:
            return Failure(
                f"Your {title} API key can't use {name}.",
                f"{title} may have retired the model, or your account may not have it. Choose another model.",
                setup=True,
            )
        return Failure(
            f"{model} doesn't exist, or its API key isn't allowed to use it.",
            "The problem isn't in your agent. Choose another model.",
            setup=True,
        )
    return Failure(
        _short(f"{model}{NO_ANSWER}{said}"),
        "The problem is in the model, not in your agent. Check it, or choose another.",
    )


def _its_error(printed: str) -> str:
    """The line that says what went wrong, of what a program in any language printed. Some print more after it."""
    said = SAYS_AN_ERROR.findall(printed) or [line for line in printed.splitlines() if line.strip()]
    return said[-1] if said else ""


def _in_the_agent(printed: str) -> Failure:
    if "Exception Group " + TRACEBACK in printed:
        printed = IN_A_GROUP.sub("", printed)
    found = _raised(printed)
    if found is None:
        # No traceback, or only its end, as a run from before kept a long one.
        lines = [line.strip() for line in printed.splitlines() if line.strip()]
        if not lines:
            return Failure("Your agent stopped without saying why.", IN_THE_AGENT)
        raised, frame = lines[-1], ""
    else:
        place, at = found
        after = AFTERWARDS.search(printed, at)
        raised = printed[at : after.start() if after else None].strip()
        frame = place[1]
    parts = RAISED.fullmatch(raised)
    kind, message = (parts[2], parts[3] or "") if parts else ("", raised)
    if known := _known(kind, message):
        return known
    shown = _short(f"{kind}: {_first(message)}" if kind and message else raised)
    if re.split(r"[/\\]", frame)[-1] == "python_runner.py":
        return Failure(
            f"gg-eval couldn't run your agent: {shown}",
            "Check its entry in gg-eval.yaml, and what the function or graph named there takes and returns.",
        )
    return Failure(STOPPED + shown, IN_THE_AGENT)


def _known(kind: str, message: str) -> Failure | None:
    """One of the usual causes, if the error says that it is."""
    refused = REFUSED_KEY.search(message)
    missing = None if refused else next((found for said in MISSING_KEY if (found := said.search(message))), None)
    if kind == "KeyError":
        missing = re.fullmatch(rf"'({KEY_NAME})'", _first(message))
    if missing:
        return Failure(f"{STOPPED}{missing[1]} isn't set.", _set_a_key(missing[1]), setup=True)
    if NO_KEY.search(message):
        return Failure(f"{STOPPED}there is no API key for its model.", _set_a_key("the key"), setup=True)
    if refused:
        key = SET_KEY.search(message)
        return Failure(
            f"{STOPPED}{key[1] if key else 'its API key'} was turned down.",
            f"{IN_THE_AGENT} Check the key that it uses, in your environment or its .env.",
            setup=True,
        )
    if kind in ("ImportError", "ModuleNotFoundError"):
        python = (
            "your project's .venv or, without one, your own Python (3.9 or newer), or set `python` in gg-eval.yaml to"
            " one that has it"
        )
        if package := PACKAGE.search(message):
            return Failure(
                f"{STOPPED}the Python package {package[1]} isn't installed.",
                f"{IN_THE_AGENT} Install it in {python}.",
                setup=True,
                python=True,
            )
        if module := MODULE.search(message):
            return Failure(
                f"{STOPPED}Python can't find the module {module[1]}.",
                f"{IN_THE_AGENT} If it's a package, install it in {python}. If it's your own code, add its folder to"
                " `python_path` there.",
                setup=True,
                python=True,
            )
    if model := next((found for pattern in NO_MODEL if (found := pattern.search(message))), None):
        return Failure(
            f"{STOPPED}the model {model[1]} doesn't exist, or its API key isn't allowed to use it.",
            f"{IN_THE_AGENT} Check the model's name in its code, and what the key's account can use.",
            setup=True,
        )
    if TIMEOUT.fullmatch(kind):
        said = f": {_first(message)}" if message else ""
        return Failure(
            f"{STOPPED}something it called took too long to answer ({_short(kind + said)}).",
            f"{IN_THE_AGENT} Check your connection and the service that it calls, or have it wait longer.",
        )
    return None


def _set_a_key(name: str) -> str:
    return (
        f"Set {name} in your environment or in the .env that your agent reads, then run again."
        " Your agent's own code can't use a key added in the app."
    )


def _first(message: str) -> str:
    """The first line of an error's message. pydantic says what was wrong only under it."""
    first, _, rest = message.strip().partition("\n")
    if re.match(r"\d+ validation errors? for ", first):
        return " ".join([first, *rest.partition(" [type=")[0].split()])
    return first


def _short(text: str) -> str:
    line = " ".join(next((line for line in text.splitlines() if line.strip()), "").split())
    return line if len(line) <= MOST_REASON_CHARS else line[: MOST_REASON_CHARS - 1].rstrip() + "…"


def _time(seconds: int) -> str:
    n, unit = (seconds // 60, "minute") if seconds % 60 == 0 else (seconds, "second")
    return f"{n} {unit}{'s' * (n != 1)}"


def grouped(errors: Iterable[str], agent: str) -> list[dict]:
    """The different ways that a run's tasks failed, the first one first, each with how many did and the first one's
    whole error."""
    found: dict[Failure, dict] = {}
    for error in errors:
        failure = why(error, agent)
        if failure in found:
            found[failure]["tasks"] += 1
        elif len(found) < MOST_FAILURES:
            found[failure] = {"reason": failure.reason, "help": failure.help, "tasks": 1, "error": error}
    return [*found.values()]
