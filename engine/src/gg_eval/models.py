"""Which models can grade or play the customer here, and who pays for each: the user's Claude or ChatGPT plan, an API
key, or no one, for a model on this computer."""

import http.client
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from gg_eval import claude_codex

Payer = Literal["plan", "api_key", "local", "elsewhere"]
"""`plan`: a Claude or ChatGPT plan. `elsewhere`: a server that isn't this computer, whoever pays for it."""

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


@dataclass(frozen=True)
class KeyProvider:
    """A provider that is paid for with an API key."""

    name: str
    title: str
    variables: tuple[str, ...]
    """Any of these. The first is the one to name."""
    models: tuple[str, ...] = ()
    """A few to suggest, read from the provider's own list of models on 2026-12-22."""

    @property
    def is_set(self) -> bool:
        return any(os.environ.get(variable, "").strip() for variable in self.variables)


KEY_PROVIDERS = (
    KeyProvider(
        "openai",
        "OpenAI",
        ("OPENAI_API_KEY",),
        ("openai/gpt-6.2-sol", "openai/gpt-6.3-astra", "openai/gpt-6-luna"),
    ),
    KeyProvider(
        "anthropic",
        "Anthropic",
        ("ANTHROPIC_API_KEY",),
        ("anthropic/claude-sonnet-5-6", "anthropic/claude-opus-5-6", "anthropic/claude-haiku-5-5"),
    ),
    KeyProvider(
        "google", "Google", ("GOOGLE_API_KEY", "GEMINI_API_KEY"), ("google/gemini-4-neon", "google/gemini-4-carbon")
    ),
    KeyProvider("openrouter", "OpenRouter", ("OPENROUTER_API_KEY",)),
    KeyProvider("together", "Together AI", ("TOGETHER_API_KEY",)),
    KeyProvider("fireworks", "Fireworks AI", ("FIREWORKS_API_KEY",)),
    KeyProvider("deepseek", "DeepSeek", ("DEEPSEEK_API_KEY",)),
)
ALWAYS_SHOWN = ("openai", "anthropic", "google")


def keys() -> list[dict]:
    """The providers to offer, with whether each one's key is set, and never any part of it."""
    return [
        {"provider": p.name, "title": p.title, "variable": p.variables[0], "set": p.is_set, "models": list(p.models)}
        for p in KEY_PROVIDERS
        if p.is_set or p.name in ALWAYS_SHOWN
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
    return "OLLAMA_BASE_URL is set to another computer, so gg-eval would use the Ollama there."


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
    connection = http.client.HTTPConnection(HERE, port, timeout=LOOK_TIMEOUT_S)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        data = response.read(MOST_BYTES + 1)
        return json.loads(data) if response.status == 200 and len(data) <= MOST_BYTES else None
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return None
    finally:
        connection.close()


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
    if provider == "anthropic" and anthropic_on_a_plan():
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
    return "api_key"


def anthropic_on_a_plan() -> bool:
    """Whether what Inspect signs in to Anthropic with can be a Claude plan's token. It takes ANTHROPIC_AUTH_TOKEN
    before the API key, and whose that is can't be told."""
    key = os.environ.get(claude_codex.API_KEY, "").strip()
    return bool(os.environ.get("ANTHROPIC_AUTH_TOKEN")) or key.startswith(claude_codex.PLAN_TOKEN)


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
