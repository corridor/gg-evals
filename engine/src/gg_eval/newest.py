"""The models that there are now, for the user to choose from: each provider's own list, for a key that is set, and what
their own Claude Code and Codex can run. No model is run."""

import json
import math
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime
from typing import Any, NamedTuple

from gg_eval import claude_codex, models, reach

TIMEOUT_S = 5
MOST_LISTED = 1000
# OpenAI's list doesn't say what a model does, and Google's says that some which make pictures or speech can chat. By a
# word in the name, so that a new model that can chat is listed without gg-eval knowing it.
CANT_CHAT = re.compile(
    r"(?:^|[-_.])(?:aqa|audio|babbage|banana|computer-use|dall-e|davinci|deep-research|embedding|image|imagen|instruct"
    r"|live|lyria|moderation|realtime|robotics|search|sora|speech|transcribe|translate|tts|veo|whisper)(?![a-z])"
)
SNAPSHOT = re.compile(r"-(?:\d{4}-\d{2}-\d{2}|\d{8}|\d{4}|\d{3})$")
"""What a provider puts after a model's name for one version of it, such as gpt-4.1-2025-04-14."""


class Listed(NamedTuple):
    """A model on a provider's list."""

    name: str
    made: float = 0
    """When it came out, or how high its version is, for a provider that doesn't say when."""
    old: bool = False
    """Whether the provider is going to stop it."""


def lists() -> dict:
    """The models by provider and by CLI, the newest first, and the providers whose list couldn't be read."""
    asked = [p for p in models.KEY_PROVIDERS if reach.own_api(p)]
    with ThreadPoolExecutor(max_workers=len(asked) + 1) as pool:
        codex = pool.submit(claude_codex.codex_models)
        answers = {p.name: pool.submit(_provider, p) for p in asked}
        found = {name: answer.result() for name, answer in answers.items()}
        clis = {"claude": claude_codex.claude_models(), "codex": codex.result()}
    return {
        "keys": {name: listed for name, listed in found.items() if listed},
        "failed": [name for name, listed in found.items() if not listed],
        "clis": {
            key: [f"{claude_codex.CLIS[key].provider}/{model}" for model in listed]
            for key, listed in clis.items()
            if listed
        },
    }


def _provider(known: models.KeyProvider) -> list[str] | None:
    own = reach.own_api(known)
    if own is None:
        return None
    address, headers = own
    path, read = READ[known.name]
    said = reach.get(address.removesuffix("/inference/v1") + path, headers, TIMEOUT_S)
    if said is None or said[0] != 200:
        return None
    try:
        found = json.loads(said[1])
        if isinstance(found, dict):
            found = found.get("data", found.get("models"))
    except (ValueError, RecursionError):
        return None
    listed = []
    for m in found if isinstance(found, list) else []:
        # One that isn't as their reference says doesn't hide the rest.
        with suppress(LookupError, ValueError, TypeError, AttributeError, OverflowError):
            listed.append(read(m))
    return [f"{known.name}/{name}" for name in _in_order([m for m in listed if m])]


def _in_order(listed: list[Listed]) -> list[str]:
    """The newest first, and last those that are going and the fixed versions of a model that is there without one."""
    listed = [m for m in listed if isinstance(m.name, str) and models.MODEL_NAME.fullmatch(m.name)]
    names = {m.name for m in listed}

    def key(m: Listed) -> tuple[bool, bool, float]:
        plain = SNAPSHOT.sub("", m.name)
        return m.old, plain != m.name and plain in names, -m.made

    return list(dict.fromkeys(m.name for m in sorted(listed, key=key)))[:MOST_LISTED]


def _version(name: str) -> float:
    """The first number in a name. One without a number, such as gemini-helium, is the provider's current one."""
    found = re.search(r"\d+(?:\.\d+)?", name)
    return float(found[0]) if found else math.inf


def _time(said: Any) -> float:
    if isinstance(said, str):
        return datetime.fromisoformat(said).timestamp()
    return float(said or 0)


def _openai(m: dict) -> Listed | None:
    if CANT_CHAT.search(m["id"]):
        return None
    return Listed(m["id"], _time(m.get("created")), bool(m.get("shutdown_date")))


def _anthropic(m: dict) -> Listed:
    return Listed(m["id"], _time(m.get("created_at")), m.get("lifecycle", "active") != "active")


def _google(m: dict) -> Listed | None:
    name = m["name"].removeprefix("models/")
    methods = [str(method).lower() for method in m.get("supportedGenerationMethods") or []]
    if "generatecontent" not in methods or CANT_CHAT.search(name):
        return None
    # Its open models are there too, with versions of their own.
    return Listed(name, _version(name), not name.startswith("gemini-"))


def _openrouter(m: dict) -> Listed | None:
    makes = (m.get("architecture") or {}).get("output_modalities") or ["text"]
    return Listed(m["id"], _time(m.get("created")), bool(m.get("expiration_date"))) if "text" in makes else None


def _together(m: dict) -> Listed | None:
    return Listed(m["id"], _time(m.get("created"))) if m.get("type", "chat") == "chat" else None


def _fireworks(m: dict) -> Listed | None:
    # Only a model with this can chat, by their reference.
    if not m.get("conversationConfig"):
        return None
    return Listed(m["name"], _time(m.get("createTime")), bool(m.get("deprecationDate")))


def _deepseek(m: dict) -> Listed:
    return Listed(m["id"], _version(m["id"]))


READ: dict[str, tuple[str, Callable[[dict], Listed | None]]] = {
    "openai": ("/models", _openai),
    "anthropic": ("/v1/models?limit=1000", _anthropic),
    "google": ("/v1beta/models?pageSize=1000", _google),
    # Those that the key can use. /models has all.
    "openrouter": ("/models/user", _openrouter),
    "together": ("/models", _together),
    # Those that run without a deployment of the user's own. Not below the address that models are asked at.
    "fireworks": ("/v1/accounts/fireworks/models?filter=supports_serverless%3Dtrue&pageSize=200", _fireworks),
    "deepseek": ("/models", _deepseek),
}
"""Where each provider's list is, below its address, and how one of its models is read. From their references:
https://developers.openai.com/api/reference/resources/models/methods/list
https://platform.claude.com/docs/en/api/models/list
https://aistudio.google.com/api-reference/models/list-models
https://openrouter.ai/docs/api/api-reference/models/get-models
https://docs.together.ai/docs/inference/openai-compatibility
https://docs.fireworks.ai/api-reference/list-models
https://api-docs.deepseek.com/api/list-models"""
