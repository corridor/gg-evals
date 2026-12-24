"""Keys and addresses for gg-eval's own models and not for the user's agent, such as GG_EVAL_ONLY_OPENAI_API_KEY.

The desktop app gives the keys that were added in it this way. One is used in place of what is set for the same service,
which the agent still gets, as its own code reads its own environment."""

import os
import re
from urllib.parse import urlsplit

from gg_eval import dotenv_keys
from gg_eval.dotenv_keys import ADDRESS, EVERY_ADDRESS, ONLY, SAME_SERVICE

KEY, URL = "_API_KEY", "_BASE_URL"
NO_KEY = "none"
"""What a server that needs no key is given, as Inspect asks for one."""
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
# What else decides who is asked and who pays: another way to sign in, or the account that a key is used for.
GOES_WITH = {
    "ANTHROPIC": ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS"),
    "OPENAI": ("OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "OPENAI_CUSTOM_HEADERS"),
    "GOOGLE": ("GOOGLE_GENAI_USE_VERTEXAI",),
}
NAME = re.compile(r"[A-Z][A-Z0-9_]*?(_API_KEY|_BASE_URL)")


class OwnKeyError(Exception):
    """Never with a key in it."""


given: set[str] = set()
"""The variables that hold what was given to gg-eval alone."""
_before: dict[str, str | None] = {}
"""What was set where those are now, and beside them, or None for nothing."""


def take() -> None:
    """Puts what was given to gg-eval alone where Inspect looks for it. After the .env, as that is the agent's too."""
    given.clear()
    _before.clear()
    said = {name.removeprefix(ONLY): os.environ.pop(name).strip() for name in [*os.environ] if name.startswith(ONLY)}
    said = {name: value for name, value in said.items() if value}
    for name in said:
        if not NAME.fullmatch(name):
            raise OwnKeyError(f"{ONLY}{name} isn't one that gg-eval takes. Their names end with {KEY} or {URL}.")
        if name.endswith(URL) and (problem := address_problem(said[name])):
            raise OwnKeyError(f"{ONLY}{name} {problem}")
    for service in dict.fromkeys(NAME.sub(lambda m: m[0].removesuffix(m[1]), name) for name in said):
        _use(service, said.get(service + KEY), said.get(service + URL))


def _use(service: str, key: str | None, address: str | None) -> None:
    same = next((names for names in SAME_SERVICE if service in names), {service})
    # A key that is set isn't for this address, nor an address for this key.
    for name in [*os.environ]:
        at = ADDRESS.fullmatch(name)
        if (name.endswith(KEY) and name.removesuffix(KEY) in same) or (at and at[1] in same):
            _set(name, None)
    for name in GOES_WITH.get(service, ()):
        _set(name, None)
    if address is None and os.environ.get(EVERY_ADDRESS):
        # Which would have the key sent there.
        if service not in OWN_API:
            raise OwnKeyError(f"{EVERY_ADDRESS} is set, so {ONLY}{service}{KEY} needs {ONLY}{service}{URL} too.")
        address = OWN_API[service]
    _set(service + KEY, key or NO_KEY)
    given.add(service + KEY)
    if address:
        _set(service + URL, address)


def _set(name: str, value: str | None) -> None:
    _before.setdefault(name, os.environ.get(name))
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


def for_agents() -> dict[str, str]:
    """The environment of the user's own agent: what gg-eval has, without what was given to gg-eval alone."""
    env = {name: value for name, value in os.environ.items() if name not in _before}
    return env | {name: value for name, value in _before.items() if value is not None}


def set_aside() -> dict[str, str]:
    """What the agent has and gg-eval doesn't use."""
    return {name: value for name, value in _before.items() if value is not None}


def source(variable: str) -> str:
    """Where a variable that is set came from."""
    if variable in given:
        return "gg-eval"
    return "dotenv" if variable in dotenv_keys.taken else "environment"


def instead_of(service: str) -> str | None:
    """Where the key came from that one given to gg-eval alone is used in place of, or None if there was none."""
    if service + KEY not in given:
        return None
    same = next((names for names in SAME_SERVICE if service in names), {service})
    signs_in = [*(name + KEY for name in same), *(name for name in GOES_WITH.get(service, ()) if "TOKEN" in name)]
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
