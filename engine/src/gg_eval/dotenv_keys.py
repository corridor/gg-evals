"""What gg-eval takes from the .env of the folder it is started in."""

import os
import re
from collections.abc import Iterable
from contextlib import suppress

from dotenv import dotenv_values, find_dotenv

ADDRESS = re.compile(r"(.+?)_(?:API_)?(?:BASE(?:_URL)?|ENDPOINT(?:_URL)?|URL|HOST)")
"""How the address of a service is named, such as OPENAI_BASE_URL."""
EVERY_ADDRESS = "INSPECT_EVAL_MODEL_BASE_URL"
"""Inspect's own, for every provider without one."""
ONLY = "GG_EVAL_ONLY_"
"""How a variable starts that is for gg-eval alone: see own_keys.py."""
# What Inspect and the providers' own libraries call the same service.
SAME_SERVICE = (
    {"GOOGLE", "GEMINI", "GOOGLE_GEMINI"},
    {"VERTEX", "GOOGLE_VERTEX"},
    {"GROK", "XAI"},
    {"META", "MODEL"},
    {"LITELLM", "LITELLM_PROXY"},
    {"AZURE", "AZUREAI"},
    *({f"AZURE_{name}", f"AZUREAI_{name}"} for name in ("OPENAI", "ANTHROPIC", "MISTRAL")),
    {"BEDROCK_OPENAI", "AWS_BEDROCK"},
)

left_out: dict[str, str] = {}
"""The keys that weren't taken, and the address next to each."""
taken: set[str] = set()
"""Those that were."""


def take_api_keys() -> None:
    """Sets the API keys in the nearest .env, from the current folder up, that aren't set already.

    Only those, as the file can come with a repository of anyone's: an address in it would have the user's own keys sent
    there, and other settings would change what gg-eval starts. claude_codex.py stops Inspect from loading it whole.

    A key with an address next to it is for that address. Without it, the key and the questions would go to the
    provider's own, so that key isn't taken either.
    """
    left_out.clear()
    taken.clear()
    # One that can't be read has nothing to give.
    with suppress(OSError, ValueError):
        said = {
            name: value for name, value in dotenv_values(find_dotenv(usecwd=True), interpolate=False).items() if value
        }
        for name in said:
            if not name.endswith("_API_KEY") or name in os.environ or name.startswith(ONLY):
                continue
            if address := _address_of(name.removesuffix("_API_KEY"), said):
                left_out[name] = address
            else:
                os.environ[name] = said[name]
                taken.add(name)


def _address_of(service: str, names: Iterable[str]) -> str | None:
    same = next((names for names in SAME_SERVICE if service in names), {service})
    for name in names:
        found = ADDRESS.fullmatch(name)
        if name == EVERY_ADDRESS or (found and found[1] in same):
            return name
    return None


def with_reason(text: str, *keys: str) -> str:
    """What is said of a missing key, with why gg-eval didn't take it from the .env if it is there. `keys` are looked
    for besides those that the text names."""
    named = [key for key in left_out if key in keys or re.search(rf"\b{re.escape(key)}\b", text)]
    return " ".join(
        [
            text,
            *(
                f"The .env has {key} next to {left_out[key]}. gg-eval takes no address from a .env, and without it the "
                "key would go to the provider itself, so it took neither. Set both in your environment."
                for key in named
            ),
        ]
    )
