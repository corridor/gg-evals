"""Asks a provider or a server, when the user says so, whether it accepts the key and has the model. No model is run."""

import json
import os
import re
import time

import httpx2

from gg_eval import models, own_keys

TIMEOUT_S = 15
LIMITED = re.compile(rb"missing scopes|insufficient permissions", re.IGNORECASE)
"""What a provider says of a key that is right but can't do all that there is."""
REFUSED = "didn't accept the key"
"""Only of a key that is wrong, which the app then doesn't save."""
HOW = {
    "anthropic": ("/v1/models", "x-api-key"),
    "google": ("/v1beta/models", "x-goog-api-key"),
    # Which lists its models to anyone.
    "openrouter": ("/key", "authorization"),
}
"""What each is asked for, below its address, and where the key goes, for those that aren't as OpenAI is."""


def check(name: str) -> tuple[bool, str]:
    """Whether it can be used, and what to tell the user: never the key, or what the server said of it."""
    provider, _, rest = name.partition("/")
    if provider in models.SERVICES and rest:
        service, _, model = rest.partition("/")
        variable = service.upper().replace("-", "_")
        url = os.environ.get(f"{variable}_BASE_URL", "")
        if not url:
            return False, f"{variable}_BASE_URL isn't set."
        if problem := own_keys.address_problem(url):
            return False, f"{variable}_BASE_URL {problem}"
        return _ask(url, "/models", {"authorization": f"Bearer {_key(f'{variable}_API_KEY')}"}, "The server", model)
    known = next((p for p in models.KEY_PROVIDERS if p.name == name), None)
    if known is None:
        return False, f"gg-eval can't check {name}. It can check: {', '.join(p.name for p in models.KEY_PROVIDERS)}."
    if known.used is None:
        return False, f"{known.variable} isn't set."
    own = own_api(known)
    if own is None:
        return False, f"What is set beside {known.variable} changes who is asked, so gg-eval doesn't check it."
    return _ask(own[0], HOW.get(name, ("/models", ""))[0], own[1], known.title)


def own_api(known: models.KeyProvider) -> tuple[str, dict[str, str]] | None:
    """A provider's own address, and the headers that have its key, or None if the key that is set may not be for it."""
    if known.used is None or models.payer(f"{known.name}/any") != "api_key":
        return None
    if known.name == "google" and any(_is_on(name) for name in own_keys.GOOGLES_OTHERS):
        return None
    _, header = HOW.get(known.name, ("", "authorization"))
    key = _key(known.used)
    headers = {header: f"Bearer {key}" if header == "authorization" else key}
    if known.name == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    return own_keys.OWN_API[known.variable.removesuffix("_API_KEY")], headers


def _is_on(switch: str) -> bool:
    return os.environ.get(switch, "").strip().lower() not in ("", "0", "false", "no", "off")


def _key(variable: str) -> str:
    return os.environ.get(variable, "").strip() or own_keys.NO_KEY


def _ask(url: str, path: str, headers: dict[str, str], who: str, model: str = "") -> tuple[bool, str]:
    keyless = headers.get("authorization") == f"Bearer {own_keys.NO_KEY}"
    found = get(url.rstrip("/") + path, headers)
    if found is None:
        return False, f"{who} didn't answer at {url}."
    status, data = found
    limited = status == 403 or (status == 401 and LIMITED.search(data))
    if (status == 401 and not limited) or (status == 400 and _is_googles_no(data)):
        return False, f"{who} {'needs a key' if keyless else REFUSED}."
    if limited:
        # As for a key that is only allowed to ask models, and not to list them.
        return False, f"{who} {'needs a key' if keyless else "didn't let the key list its models. It may still work"}."
    if 300 <= status < 400:
        return False, f"{who} sends gg-eval on to another address, so gg-eval stopped there. Use that address instead."
    if status == 200 and not model:
        return True, f"{who} accepts the key."
    if status != 200 and not (model and status in (404, 405)):
        return False, f"{who} answered with error {status}."
    names = _names(data)
    if names is None:
        return True, f"{who} answers, but has no list of its models, so gg-eval can't tell if it has {model}."
    if model not in names:
        return False, f"{who} answers, but {model} isn't among its models. It has: {models.some(names)}."
    return True, f"{who} answers, and has {model}."


def get(url: str, headers: dict[str, str], seconds: float = TIMEOUT_S) -> tuple[int, bytes] | None:
    """The status and the text that an address answers with, or None if it doesn't in time."""
    end = time.monotonic() + seconds
    try:
        # Nowhere that it redirects to, as the key would go along, and to this computer through no proxy.
        with httpx2.Client(follow_redirects=False, timeout=seconds, trust_env=not models.is_here(url)) as client:
            with client.stream("GET", url, headers=headers) as response:
                data = b""
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > models.MOST_BYTES * 10:
                        break
                    # The client's own time limit starts again with each piece that comes.
                    if time.monotonic() > end:
                        return None
                return response.status_code, data
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError):
        return None


def _is_googles_no(data: bytes) -> bool:
    """Whether an error is Google's for a key that isn't valid, which comes as 400 with this reason in its details:
    https://docs.cloud.google.com/php/docs/reference/common-protos/latest/Api.ErrorReason"""
    try:
        details = json.loads(data)["error"]["details"]
        return any(detail.get("reason") == "API_KEY_INVALID" for detail in details)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False


def _names(data: bytes) -> list[str] | None:
    try:
        said = json.loads(data)
    except (ValueError, RecursionError):
        return None
    found = said.get("data") if isinstance(said, dict) else None
    if not isinstance(found, list):
        return None
    ids = [m.get("id") for m in found if isinstance(m, dict)]
    return [name for name in ids if isinstance(name, str) and re.fullmatch(models.MODEL_NAME, name)]
