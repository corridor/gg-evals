"""Keys and addresses for gg-eval's own models and not for the user's agent, such as GG_EVAL_ONLY_OPENAI_API_KEY.

One is used in place of what is set for the same service, which the agent still gets, as its own code reads its own
environment. The desktop app gives the keys that were added in it on standard input, as the environment that a program
starts with can be read by any other of the same user's, the agent included."""

import json
import os
import re
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from gg_eval import dotenv_keys
from gg_eval.dotenv_keys import ADDRESS, EVERY_ADDRESS, ONLY, SAME_SERVICE

KEY, URL = "_API_KEY", "_BASE_URL"
NO_KEY = "none"
"""What a server that needs no key is given, as Inspect asks for one."""
SET = "set"
"""What stands for a key where only whether there is one is told, as for `status`."""
HELD = "held"
"""In place of a key and an address, for a service whose key the app can't read: nothing else is used for it then."""
SHORTEST_SECRET = 8
"""A shorter one is no key, and could be in any text."""
SHORTEST_IN_AN_ANSWER = 16
"""Longer there, as a server that needs no key is often given a word for one, such as lm-studio, and an answer with that
word taken out would be graded as another."""
SIGN_INS = (
    *("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN", "CLOUDFLARE_API_TOKEN", "HF_TOKEN", "OPENAI_ADMIN_KEY"),
    *("AWS_BEARER_TOKEN_BEDROCK", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"),
)
"""What a model's service is paid with besides a variable that ends with _API_KEY."""
SEND_TIMEOUT_S = 10
MOST_SENT_BYTES = 1_000_000
OWN_API = {
    "OPENAI": "https://api.openai.com/v1",
    "ANTHROPIC": "https://api.anthropic.com",
    "GOOGLE": "https://generativelanguage.googleapis.com",
    "OPENROUTER": "https://openrouter.ai/api/v1",
    "TOGETHER": "https://api.together.xyz/v1",
    "FIREWORKS": "https://api.fireworks.ai/inference/v1",
    "DEEPSEEK": "https://api.deepseek.com",
}
"""Where each service's own API is, as Inspect has them."""
OPENAIS_OWN = ("OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "OPENAI_ADMIN_KEY", "OPENAI_CUSTOM_HEADERS")
"""What OpenAI's library adds to every question, whoever it asks. Most of Inspect's providers use it: see models.py."""
# What else decides who is asked and who pays: another way to sign in, or the account that a key is used for.
GOES_WITH = {
    "ANTHROPIC": ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS"),
    "OPENAI": OPENAIS_OWN,
    "GOOGLE": (
        *("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE"),
        *("GOOGLE_USE_ADC", "GOOGLE_CLOUD_QUOTA_PROJECT"),
    ),
}
# Names that mean something already, to Inspect, to a provider's library or to gg-eval. A server can't have one.
PROVIDERS = {
    *("ANTHROPIC", "AZURE", "AZUREAI", "BEDROCK", "CLOUDFLARE", "DEEPSEEK", "FIREWORKS", "GOOGLE", "GROK", "GROQ"),
    *("HF", "HF_INFERENCE_PROVIDERS", "INSPECT_EVAL_MODEL", "LITELLM_PROXY", "LLAMA_CPP_PYTHON", "META", "MISTRAL"),
    *("MOCKLLM", "MOONSHOT", "NNTERP", "NONE", "OLLAMA", "OPENAI", "OPENAI_API", "OPENAI_API_COMPLETIONS"),
    *("OPENROUTER", "PERPLEXITY", "SAGEMAKER", "SAMBANOVA", "SGLANG", "TOGETHER", "TRANSFORMER_LENS", "VLLM"),
    *("VLLM_COMPLETIONS", "ANTHROPIC_BEDROCK", "ANTHROPIC_VERTEX", "VERTEX_ANTHROPIC", "BEDROCK_ANTHROPIC"),
    *(name for names in SAME_SERVICE for name in names),
}
LOCAL = re.compile(r"LOCAL_\d+")
"""How gg-eval calls a server that it found on this computer."""
NAME = re.compile(r"([A-Z][A-Z0-9_]*?)(_API_KEY|_BASE_URL)")
# What a variable has after a service's name.
BELONGS = re.compile(ADDRESS.pattern.removeprefix("(.+?)") + r"|_API_KEY|_AUTH_TOKEN|_CUSTOM_HEADERS")


class OwnKeyError(Exception):
    """Never with a key in it."""


given: set[str] = set()
"""The services that a key or an address was given for, to gg-eval alone, by how their variables start."""
added: set[str] = set()
"""Those of them that the app sent, which an agent can be set to run on."""
held: set[str] = set()
"""Those whose key the app has but can't read."""
_before: dict[str, str | None] = {}
"""What was set where those are now, and beside them, or None for nothing."""
_reserved: dict[str, str] = {}
"""The keys in GG_EVAL_ONLY_ variables, by those names, to take out of texts and for nothing else. One that isn't used,
as the app has another for its service, is nowhere else."""


def take(sent: dict[str, dict[str, str]] | None = None) -> None:
    """Puts what was given to gg-eval alone where Inspect looks for it. After the .env, as that is the agent's too.
    `sent` is what the app sent, which comes before the same service's variables."""
    for name, value in _before.items():
        _put(name, value)
    given.clear()
    added.clear()
    held.clear()
    _before.clear()
    _reserved.clear()
    said = {name.removeprefix(ONLY): os.environ.pop(name).strip() for name in [*os.environ] if name.startswith(ONLY)}
    _reserved.update({ONLY + name: value for name, value in said.items() if name.endswith(KEY)})
    said = {name: value for name, value in said.items() if value}
    services: dict[str, dict[str, str]] = {}
    for name, value in said.items():
        if not (found := NAME.fullmatch(name)):
            raise OwnKeyError(f"{ONLY}{name} isn't one that gg-eval takes. Their names end with {KEY} or {URL}.")
        if name.endswith(URL) and (problem := address_problem(value)):
            raise OwnKeyError(f"{ONLY}{name} {problem}")
        services.setdefault(found[1], {})[found[2]] = value
    services |= sent or {}
    held.update(service for service, values in services.items() if HELD in values)
    _check_names(services)
    everyones = bool(os.environ.get(EVERY_ADDRESS))
    # All that is there goes before anything is put there, so that none of it goes with another's.
    for service in services:
        _clear(service)
    for service in held:
        del services[service]
    for service, values in services.items():
        if URL not in values and everyones:
            # Which would have the key sent there.
            if service not in OWN_API:
                raise OwnKeyError(f"{EVERY_ADDRESS} is set, so gg-eval can't tell where {ONLY}{service}{KEY} is for.")
            values[URL] = OWN_API[service]
        values.setdefault(KEY, NO_KEY)
        for ending, value in values.items():
            _set(service + ending, value)
    given.update(services)
    added.update(service for service in sent or {} if service in services)
    for service, values in services.items():
        # With no address, the provider's own.
        if any(os.environ.get(service + ending) != values.get(ending) for ending in (KEY, URL)):
            raise OwnKeyError(f"What was given for {service} didn't stay together, so gg-eval stopped.")


def sent_on_stdin(*, status: bool) -> dict[str, dict[str, str]]:
    """What the app sent as the first line of standard input: {"OPENAI": {"key": ...}, "MY_BOX": {"address": ...,
    "key": ...}, "GOOGLE": {"held": true}}. For `status` a key is only said to be there, as true.

    Read a byte at a time, so that what comes after the line is left for who reads that. Nothing is waited for long."""
    line = bytearray()

    def read() -> None:
        with suppress(OSError):
            while not line.endswith(b"\n") and len(line) <= MOST_SENT_BYTES and (byte := os.read(0, 1)):
                line.extend(byte)
        done.set()

    done = threading.Event()
    if not os.isatty(0):
        threading.Thread(target=read, daemon=True).start()
        done.wait(SEND_TIMEOUT_S)
    try:
        if not done.is_set() or not line.endswith(b"\n"):
            raise ValueError
        return {service: _sent(service, values, status) for service, values in json.loads(line).items()}
    except (ValueError, AttributeError, TypeError, RecursionError):
        # Without what it was, which can have a key in it.
        raise OwnKeyError("The keys didn't come on standard input as the desktop app sends them.") from None


def _sent(service: str, values: dict[str, Any], status: bool) -> dict[str, str]:
    key, address = values.get("key"), values.get("address")
    if not re.fullmatch("[A-Z][A-Z0-9_]*", service) or {*values} - {"key", "address", HELD}:
        raise ValueError
    if values.get(HELD) is True and len(values) == 1:
        return {HELD: ""}
    # One that is only said to be there can't be used to ask a model.
    if key is not None and not (key is True if status else isinstance(key, str) and key.strip()):
        raise ValueError
    if address is not None and (not isinstance(address, str) or address_problem(address)):
        raise ValueError
    if key is None and address is None:
        raise ValueError
    return ({KEY: key if isinstance(key, str) else SET} if key else {}) | ({URL: address} if address else {})


def held_problem(service: str) -> str | None:
    """Why nothing can be asked with a service's key, for one that the app has and can't read."""
    if service not in held:
        return None
    return (
        "gg-eval can't read the key that was added in the app, and uses no other in its place. Replace or remove it in "
        "the app."
    )


def _check_names(services: dict[str, dict[str, str]]) -> None:
    """Fails if a name can be taken for another's, so that a key could go to another address than its own."""
    for service, values in services.items():
        if URL in values and (LOCAL.fullmatch(service) or any(_mixes(service, known) for known in PROVIDERS)):
            raise OwnKeyError(f"A server can't be called {service}, which means another already. Use another name.")
        for other in services:
            if other != service and _mixes(service, other):
                raise OwnKeyError(f"{service} and {other} can be taken for each other. Give one another name.")


def _same(service: str) -> set[str]:
    return next((names for names in SAME_SERVICE if service in names), {service})


def _belongs(name: str, service: str) -> bool:
    """Whether a variable is one of a service's, by its name."""
    return any(name.startswith(s) and BELONGS.fullmatch(name[len(s) :]) for s in _same(service))


def _mixes(one: str, other: str) -> bool:
    pairs = ((one, other), (other, one))
    return other in _same(one) or any(_belongs(a + ending, b) for a, b in pairs for ending in (KEY, URL))


def _clear(service: str) -> None:
    # A key that is set isn't for the address that was given, nor an address for the key.
    for name in [*os.environ]:
        if _belongs(name, service):
            _set(name, None)
    for name in GOES_WITH.get(service, ()):
        _set(name, None)


def is_given(service: str) -> bool:
    """Whether a service, as Inspect calls it, was given to gg-eval alone."""
    return service.upper().replace("-", "_") in given


@contextmanager
def without_openais(service: str) -> Generator[None]:
    """While OpenAI's library is set up to ask another service, without what is OpenAI's own. The headers are only left
    out for one that was given to gg-eval alone, as a server that the user set up otherwise may need them."""
    names = OPENAIS_OWN if is_given(service) else tuple(n for n in OPENAIS_OWN if n != "OPENAI_CUSTOM_HEADERS")
    kept = {name: os.environ.pop(name) for name in names if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(kept)


def _set(name: str, value: str | None) -> None:
    environ: Any = os.environ
    # As the system has it: Windows takes no_proxy and NO_PROXY for one.
    name = environ.decodekey(environ.encodekey(name))
    _before.setdefault(name, os.environ.get(name))
    _put(name, value)


def _put(name: str, value: str | None) -> None:
    """Sets or clears a variable for this process's own Python code, such as Inspect, and for no one else.

    os.environ would tell the system too. Then what is started without an environment of its own would get it, such as
    the `git` that Inspect runs, and on Windows other programs could read it from this one."""
    environ: Any = os.environ
    if value is None:
        environ._data.pop(environ.encodekey(name), None)
    else:
        environ._data[environ.encodekey(name)] = environ.encodevalue(value)


def only_here(name: str, value: str) -> None:
    """Sets a variable that the user's agent isn't to have."""
    _set(name, value)


def for_agents() -> dict[str, str]:
    """The environment of the user's own agent: what gg-eval has, without what was given to gg-eval alone."""
    env = {name: value for name, value in os.environ.items() if name not in _before}
    return env | {name: value for name, value in _before.items() if value is not None}


@dataclass(frozen=True)
class AgentKey:
    """A key that the user's agent runs on."""

    value: str = field(repr=False)
    source: Literal["app", "environment", "dotenv"]
    address: str
    """What is set beside it as its service's address, if anything is."""


def agent_key(service: str) -> AgentKey | None:
    """The key for an agent that the user set to run on one, or None if there is none: the one added in the app, or else
    the user's own. Never one from a GG_EVAL_ONLY_ variable, which says that it isn't for the agent."""
    if service in held:
        return None
    env = os.environ if service in added else for_agents()
    value = env.get(service + KEY, "").strip()
    if not value:
        return None
    source = "app" if service in added else "dotenv" if service + KEY in dotenv_keys.taken else "environment"
    return AgentKey(value, source, env.get(service + URL, ""))


def set_aside() -> dict[str, str]:
    """What the agent has and gg-eval doesn't use."""
    return {name: value for name, value in _before.items() if value is not None}


def is_models_key(name: str) -> bool:
    """Whether a variable holds the key of a service that gg-eval knows to have models: Inspect's providers, a server
    that has its address set beside the key, and what was given to gg-eval alone."""
    service = name.removesuffix(KEY)
    if service == name:
        return name in SIGN_INS
    known = service in PROVIDERS or service in given or service in held or ONLY + name in _reserved
    return known or bool(os.environ.get(service + URL) or _before.get(service + URL))


def secrets(
    is_one: Callable[[str], object], *more: Mapping[str, str], shortest: int = SHORTEST_SECRET
) -> list[tuple[str, str]]:
    """The variables whose names `is_one` says are secrets, each with its value: as it is, as JSON has it, and as JSON
    has a text with JSON in it. The longest first, in case one holds another.

    A variable can have several values, as an agent can get another than gg-eval uses. All are there: what gg-eval uses,
    what it set aside for it, what it was given and doesn't use, and what is in `more`, such as the environment that the
    agent was started with. A GG_EVAL_ONLY_ variable is a secret when the one that it stands in for is."""
    found = set()
    for env in (os.environ, set_aside(), _reserved, *more):
        for name in env:
            if not is_one(name.removeprefix(ONLY)):
                continue
            # A key can have a line end after it, which isn't there where it is repeated.
            value = env[name].strip()
            if len(value) >= shortest:
                once = json.dumps(value)[1:-1]
                found |= {(name, value), (name, once), (name, json.dumps(once)[1:-1])}
    # One that is used too goes by the name that the user gave it.
    return sorted(found, key=lambda pair: (-len(pair[1]), not pair[0].startswith(ONLY), pair))


def without_secrets(
    text: str, is_one: Callable[[str], object], *more: Mapping[str, str], shortest: int = SHORTEST_SECRET
) -> str:
    """A text with the name of each in the place of its value."""
    for name, value in secrets(is_one, *more, shortest=shortest):
        text = text.replace(value, f"[{name}]")
    return text


def models_keys() -> dict[str, str]:
    """The keys of models' services that gg-eval has in any way, each with the name to put in its place."""
    names: dict[str, str] = {}
    for name, value in secrets(is_models_key, shortest=SHORTEST_IN_AN_ANSWER):
        names.setdefault(value, name)
    return names


def without_models_keys(text: str, env: Mapping[str, str] | None = None) -> str:
    """What an agent answered or did, as it is kept and graded, without the keys of models' services. `env` is what the
    agent was started with besides the user's own environment. No other secret goes: the names that `redact` goes by are
    also those of ordinary things, such as PWD, whose values an answer can have in it."""
    return without_secrets(text, is_models_key, env or {}, shortest=SHORTEST_IN_AN_ANSWER)


def source(variable: str) -> str:
    """Where a variable that is set came from."""
    if variable.removesuffix(KEY) in given:
        return "gg-eval"
    return "dotenv" if variable in dotenv_keys.taken else "environment"


def instead_of(service: str) -> str | None:
    """Where the key came from that one given to gg-eval alone is used in place of, or None if there was none."""
    if service not in given:
        return None
    signs_in = [*(name + KEY for name in _same(service)), f"{service}_AUTH_TOKEN"]
    found = [name for name in signs_in if (_before.get(name) or "").strip()]
    if not found:
        return None
    return "dotenv" if all(name in dotenv_keys.taken for name in found) else "environment"


def address_problem(url: str) -> str | None:
    """Why a key can't be sent to an address, to follow its name, or None if it can."""
    try:
        said = urlsplit(url)
        host, _ = said.hostname, said.port
    except ValueError:
        return "isn't a web address."
    if said.scheme not in ("http", "https") or not host or not url.isprintable() or " " in url:
        return "isn't a web address, such as https://api.example.com/v1."
    if said.username is not None or said.password is not None:
        return "has a sign-in inside the address. Give the key by itself."
    if said.query or said.fragment:
        return "can't have a ? or a # in it."
    if said.scheme == "http" and host not in ("127.0.0.1", "::1", "localhost"):
        return "has to start with https, as only this computer can be asked without it."
    return None
