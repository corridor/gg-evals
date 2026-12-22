"""Which models can grade or play the customer here, and who pays for each: the user's Claude or ChatGPT plan, an API
key, or no one, for a model on this computer."""

import http.client
import json
import os
import re
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from gg_eval import claude_codex
from gg_eval.dotenv_keys import with_reason

Payer = Literal["plan", "api_key", "local", "elsewhere"]
"""`plan`: a Claude or ChatGPT plan, or what can be one. `elsewhere`: another server than the provider's own, which can
be on this computer, whoever pays for it."""

HERE = "127.0.0.1"
OLLAMA_PORT = 11434
# Where programs that serve models as OpenAI does listen unless told otherwise. Another can be named by its port.
OTHER_SERVERS = {1234: "LM Studio", 8000: "vLLM", 8080: "llama.cpp"}
LOOK_TIMEOUT_S = 0.5
MOST_BYTES = 1_000_000
MOST_MODELS = 100
# As the app takes a model's name too.
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@+/-]{0,149}")
LOCAL_SERVER = re.compile(r"openai-api/local-(\d{1,5})/(.+)")
"""How a model of a server on this computer is named: openai-api/local-PORT/MODEL, for Inspect's openai-api."""
# Inspect's providers that load a model here, and where each goes instead when its variable is set.
RUNS_HERE = {
    "vllm": "VLLM_BASE_URL",
    "sglang": "SGLANG_BASE_URL",
    "llama-cpp-python": "LLAMA_CPP_PYTHON_BASE_URL",
    "hf": None,
    "mockllm": None,
}


class ModelError(Exception):
    pass


AUTH_TOKEN = "ANTHROPIC_AUTH_TOKEN"
"""What Inspect signs in to Anthropic with before the API key. Whose it is can't be told, so it counts as a plan's."""
OTHER_KEYS = {"google": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "grok": ("XAI_API_KEY",), "meta": ("MODEL_API_KEY",)}
"""Where Inspect looks for a provider's key besides PROVIDER_API_KEY."""
CLOUDS = ("azure", "bedrock", "vertex")
"""As in anthropic/bedrock/MODEL: the cloud's own sign-in and address, and not the provider's."""
OWN_ADDRESS = {
    "anthropic": "anthropic.com",
    "openai": "openai.com",
    "google": "googleapis.com",
    "openrouter": "openrouter.ai",
    "together": "together.xyz",
    "fireworks": "fireworks.ai",
    "deepseek": "deepseek.com",
    "mistral": "mistral.ai",
    "groq": "groq.com",
    "grok": "x.ai",
    "perplexity": "perplexity.ai",
    "cloudflare": "cloudflare.com",
    "sambanova": "sambanova.ai",
    "moonshot": "moonshot.ai",
    "meta": "meta.ai",
    "hf-inference-providers": "huggingface.co",
}
"""Where each provider's API is, below this name."""


@dataclass(frozen=True)
class KeyProvider:
    """A provider that is paid for with an API key."""

    name: str
    title: str
    variable: str
    """The one that holds its key, to tell the user to set."""
    others: tuple[str, ...] = ()
    """What Inspect signs in with too."""
    models: tuple[str, ...] = ()
    """A few to suggest, read from the provider's own list of models on 2026-12-22."""

    @property
    def used(self) -> str | None:
        """The variable that Inspect would sign in with, or None if none is set."""
        names = (AUTH_TOKEN, self.variable) if self.name == "anthropic" else (self.variable, *self.others)
        return next((name for name in names if os.environ.get(name, "").strip()), None)


KEY_PROVIDERS = (
    KeyProvider(
        "openai",
        "OpenAI",
        "OPENAI_API_KEY",
        models=("openai/gpt-6.2-sol", "openai/gpt-6.3-astra", "openai/gpt-6-luna"),
    ),
    KeyProvider(
        "anthropic",
        "Anthropic",
        "ANTHROPIC_API_KEY",
        models=("anthropic/claude-sonnet-5-6", "anthropic/claude-opus-5-6", "anthropic/claude-haiku-5-5"),
    ),
    KeyProvider(
        "google",
        "Google",
        "GOOGLE_API_KEY",
        others=("GEMINI_API_KEY",),
        models=("google/gemini-4-neon", "google/gemini-4-carbon"),
    ),
    KeyProvider("openrouter", "OpenRouter", "OPENROUTER_API_KEY"),
    KeyProvider("together", "Together AI", "TOGETHER_API_KEY"),
    KeyProvider("fireworks", "Fireworks AI", "FIREWORKS_API_KEY"),
    KeyProvider("deepseek", "DeepSeek", "DEEPSEEK_API_KEY"),
)
ALWAYS_SHOWN = ("openai", "anthropic", "google")


def keys() -> list[dict]:
    """The providers to offer, with whether each one's key is set and who pays then, and never any part of it."""
    return [
        {
            "provider": p.name,
            "title": p.title,
            "variable": p.used or p.variable,
            "set": p.used is not None,
            "payer": payer(f"{p.name}/any") if p.used else None,
            "problem": None if p.used else with_reason(f"{p.variable} isn't set.", *p.others),
            "models": list(p.models),
        }
        for p in KEY_PROVIDERS
        if p.used or p.name in ALWAYS_SHOWN
    ]


def local_servers() -> list[dict]:
    """The servers of models that answer on this computer. No other computer is asked."""
    with ThreadPoolExecutor(max_workers=len(OTHER_SERVERS) + 1) as pool:
        ollama = pool.submit(_ollama)
        others = {port: pool.submit(_served, port) for port in OTHER_SERVERS}
    found = []
    if (there := ollama.result()) is not None:
        found.append(
            {
                "name": "Ollama",
                "address": f"{HERE}:{_ollama_port()}",
                "models": [f"ollama/{name}" for name, remote in there.items() if not remote],
                "problem": _ollama_elsewhere(),
            }
        )
    for port, asked in others.items():
        if (names := asked.result()) is not None:
            models = [f"openai-api/local-{port}/{name}" for name in names]
            found.append({"name": OTHER_SERVERS[port], "address": f"{HERE}:{port}", "models": models, "problem": None})
    return found


def _ollama_elsewhere() -> str | None:
    url = os.environ.get("OLLAMA_BASE_URL", "")
    if not url or _is_here(url):
        return None
    return "OLLAMA_BASE_URL is set to another server, so gg-eval would use the Ollama there."


def _ollama_port() -> int:
    """Where the Ollama of this computer listens, which OLLAMA_BASE_URL may say."""
    url = os.environ.get("OLLAMA_BASE_URL", "")
    try:
        return (urlsplit(url).port if _is_here(url) else None) or OLLAMA_PORT
    except ValueError:
        return OLLAMA_PORT


def _ollama() -> dict[str, bool] | None:
    """The models Ollama has, and whether each runs on another computer, as its cloud models do. None if it isn't
    running."""
    said = _get(_ollama_port(), "/api/tags")
    models = said.get("models") if isinstance(said, dict) else None
    if not isinstance(models, list):
        return None
    return {
        m["name"]: bool(m.get("remote_host") or m.get("remote_model")) or _is_cloud(m["name"])
        for m in models[:MOST_MODELS]
        if isinstance(m, dict) and _is_name(m.get("name"))
    }


def _is_cloud(name: str) -> bool:
    return name.rpartition(":")[2] == "cloud" or name.endswith("-cloud")


def _served(port: int) -> list[str] | None:
    """The models of a server that lists them as OpenAI does, or None if none is there."""
    said = _get(port, "/v1/models")
    models = said.get("data") if isinstance(said, dict) else None
    if not isinstance(models, list):
        return None
    return [m["id"] for m in models[:MOST_MODELS] if isinstance(m, dict) and _is_name(m.get("id"))]


def _is_name(value: object) -> bool:
    # Models for searching text can't grade or talk.
    return isinstance(value, str) and MODEL_NAME.fullmatch(value) is not None and "embed" not in value.lower()


def _get(port: int, path: str) -> object:
    """What a server on this computer says, or None. Straight to it: no proxy, and nowhere that it redirects to."""
    connection, out_of_time = http.client.HTTPConnection(HERE, port, timeout=LOOK_TIMEOUT_S), None
    try:
        connection.connect()
        # A socket's own time limit starts again with each piece that comes.
        out_of_time = threading.Timer(LOOK_TIMEOUT_S, _hang_up, [connection.sock])
        out_of_time.start()
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        data = response.read(MOST_BYTES + 1)
        return json.loads(data) if response.status == 200 and len(data) <= MOST_BYTES else None
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return None
    finally:
        if out_of_time:
            out_of_time.cancel()
        connection.close()


def _hang_up(connected: socket.socket) -> None:
    with suppress(OSError):
        connected.shutdown(socket.SHUT_RDWR)


def _is_here(url: str) -> bool:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    return host in ("localhost", "::1") or re.fullmatch(r"127(\.\d{1,3}){3}", host) is not None


def payer(name: str) -> Payer:
    """Who pays for a model. For the user's own Claude Code or Codex, that is how it is signed in, and one that doesn't
    say counts as a plan."""
    if own := claude_codex.own_model(name):
        return claude_codex.billing(own[0]) or "plan"
    provider, _, model = name.partition("/")
    if _on_a_plans_token(provider, model):
        return "plan"
    if provider == "ollama":
        if _ollama_elsewhere() or _is_cloud(model):
            return "elsewhere"
        there = _ollama() or {}
        return "elsewhere" if there.get(model) or there.get(f"{model}:latest") else "local"
    if LOCAL_SERVER.fullmatch(name):
        return "local"
    if provider in RUNS_HERE:
        url = os.environ.get(RUNS_HERE[provider] or "", "")
        return "local" if not url or _is_here(url) else "elsewhere"
    if provider in ("openai-api", "openai-api-completions"):
        service = model.partition("/")[0].upper().replace("-", "_")
        return "local" if _is_here(os.environ.get(f"{service}_BASE_URL", "")) else "api_key"
    return "api_key" if at_its_own_address(provider, model) else "elsewhere"


def _on_a_plans_token(provider: str, model: str) -> bool:
    """Whether a model would be asked with the token of a Claude plan, wherever that was put, or could be."""
    first = model.partition("/")[0]
    if provider in OWN_ADDRESS and first in CLOUDS and first != model:
        return False
    if provider == "anthropic" and os.environ.get(AUTH_TOKEN, "").strip():
        return True
    # What the providers' own libraries add to every question.
    for line in os.environ.get(f"{_variable(provider)}_CUSTOM_HEADERS", "").splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() == "authorization" or claude_codex.PLAN_TOKEN in value:
            return True
    named = _variable(first if provider in ("openai-api", "openai-api-completions") else provider)
    keys = (f"{named}_API_KEY", *OTHER_KEYS.get(provider, ()))
    return any(claude_codex.PLAN_TOKEN in os.environ.get(name, "") for name in keys)


def _variable(name: str) -> str:
    return name.upper().replace("-", "_")


def at_its_own_address(provider: str, model: str) -> bool:
    """Whether a provider's API is asked, and not another server in its place."""
    first = model.partition("/")[0]
    if provider not in OWN_ADDRESS or (first in CLOUDS and first != model):
        return True
    variables = ("XAI_BASE_URL", "GROK_BASE_URL") if provider == "grok" else (f"{_variable(provider)}_BASE_URL",)
    # The last is for every provider without its own.
    urls = (os.environ.get(name, "") for name in (*variables, "INSPECT_EVAL_MODEL_BASE_URL"))
    url = next(filter(None, urls), "")
    if not url:
        return True
    try:
        host = urlsplit(url if "//" in url else f"//{url}").hostname or ""
    except ValueError:
        return False
    return f".{host}".endswith(f".{OWN_ADDRESS[provider]}")


def prepare(name: str) -> None:
    """Makes a model on this computer ready to be used by its name, or says in plain words why it can't be."""
    provider, _, model = name.partition("/")
    if server := LOCAL_SERVER.fullmatch(name):
        port = int(server[1])
        if not 0 < port < 65536:
            raise ModelError(f"{port} isn't a port.")
        there = _served(port)
        if there is None:
            raise ModelError(f"Nothing that serves models as OpenAI does answers at {HERE}:{port}.")
        if server[2] not in there:
            raise ModelError(f"The server at {HERE}:{port} doesn't have {server[2]}. It has: {_some(there)}.")
        # Inspect reads these by the name of the service. Only this one's, and it needs some key.
        os.environ[f"LOCAL_{port}_BASE_URL"] = f"http://{HERE}:{port}/v1"
        os.environ[f"LOCAL_{port}_API_KEY"] = "none"
    elif provider == "ollama" and not _ollama_elsewhere():
        there, port = _ollama(), _ollama_port()
        if there is None:
            raise ModelError(f"Ollama isn't running at {HERE}:{port}. Start it, then try again.")
        if model not in there and f"{model}:latest" not in there:
            raise ModelError(f"Ollama doesn't have {model}. `ollama pull {model}` gets it. It has: {_some([*there])}.")
        # The one that was just asked, as `localhost` can be another.
        os.environ["OLLAMA_BASE_URL"] = f"http://{HERE}:{port}/v1"
    else:
        return
    # A proxy that is set for everything else would be sent what is meant for this computer.
    for variable in ("NO_PROXY", "no_proxy"):
        kept = os.environ.get(variable) or os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""
        if kept != "*":
            os.environ[variable] = ",".join(filter(None, [kept, HERE, "localhost"]))


def _some(names: list[str]) -> str:
    return ", ".join(names[:5]) + (" and more" if len(names) > 5 else "") if names else "none"
