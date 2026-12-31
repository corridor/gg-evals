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
from urllib.request import getproxies

from gg_eval import claude_codex, own_keys
from gg_eval.dotenv_keys import EVERY_ADDRESS, with_reason

Payer = Literal["plan", "api_key", "local", "elsewhere"]
"""`plan`: a Claude or ChatGPT plan, or what can be one. `elsewhere`: another server than the provider's own, which can
be on this computer, whoever pays for it."""

HERE = "127.0.0.1"
OLLAMA_PORT = 11434
LOOK_TIMEOUT_S = 0.5
REACH_TIMEOUT_S = 10
MOST_BYTES = 1_000_000
MOST_MODELS = 100
# As the app takes a model's name too.
# vLLM calls one that it loads from a folder by its path.
MODEL_NAME = re.compile(r"/?[A-Za-z0-9][A-Za-z0-9._:@+/-]{0,149}")
LOCAL_SERVER = re.compile(r"openai-api/local-(\d{1,5})/(.+)")
"""How a model of a server on this computer is named: openai-api/local-PORT/MODEL, for Inspect's openai-api."""
SERVICES = ("openai-api", "openai-api-completions")
"""Inspect's providers for any server that works like OpenAI's API, named as openai-api/NAME/MODEL. NAME_BASE_URL and
NAME_API_KEY say where it is and what it takes."""
# Inspect's providers that load a model here, or in llama-cpp-python's case ask a server here, and the variable that has
# each ask another server.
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


@dataclass(frozen=True)
class Program:
    """One that serves models as OpenAI does, and where it listens unless told otherwise."""

    name: str
    port: int
    says: str | None = None
    """Whom it says its models are owned by, if that names it. One without is known by its port, if that's its alone."""


# Each port is from the program's own documentation or code. Not here: GPT4All, which lists other services' models with
# nothing that tells them apart; text-generation-webui, as its port 5000 is AirPlay's on a Mac; and what is there to
# pass questions on, such as LiteLLM.
PROGRAMS = (
    Program("LM Studio", 1234),
    Program("Jan", 1337),
    Program("llama.cpp", 9931, "llamacpp"),
    Program("llama.cpp", 8080, "llamacpp"),  # Its older versions, and its containers.
    Program("llamafile", 8080),
    Program("LocalAI", 8080, "localai"),
    Program("mlx-lm", 8080),
    Program("vLLM", 8000, "vllm"),
    Program("SGLang", 30000, "sglang"),
    Program("KoboldCpp", 5001, "koboldcpp"),
    Program("Docker Model Runner", 12434, "docker"),
)
ELSEWHERE = "remote"
"""Whom Jan says a model is owned by that it passes questions on to, at another service."""


@dataclass(frozen=True)
class Cloud:
    """Where a model that is on the user's account with a cloud is asked, and with what, by the names Inspect reads."""

    addresses: tuple[str, ...]
    keys: tuple[str, ...] = ()


CLOUDS = {
    "openai/azure": Cloud(
        ("AZUREAI_OPENAI_BASE_URL", "AZURE_OPENAI_BASE_URL", "AZURE_OPENAI_ENDPOINT"),
        ("AZUREAI_OPENAI_API_KEY", "AZURE_OPENAI_API_KEY"),
    ),
    "openai/bedrock": Cloud(
        ("BEDROCK_OPENAI_BASE_URL", "AWS_BEDROCK_BASE_URL"), ("BEDROCK_OPENAI_API_KEY", "AWS_BEARER_TOKEN_BEDROCK")
    ),
    "anthropic/azure": Cloud(
        ("AZUREAI_ANTHROPIC_BASE_URL", "AZURE_ANTHROPIC_BASE_URL"),
        ("AZUREAI_ANTHROPIC_API_KEY", "AZURE_ANTHROPIC_API_KEY"),
    ),
    "anthropic/bedrock": Cloud(
        ("ANTHROPIC_BEDROCK_BASE_URL", "BEDROCK_ANTHROPIC_BASE_URL"), ("AWS_BEARER_TOKEN_BEDROCK",)
    ),
    "anthropic/vertex": Cloud(("ANTHROPIC_VERTEX_BASE_URL", "VERTEX_ANTHROPIC_BASE_URL")),
    "google/vertex": Cloud(("GOOGLE_VERTEX_BASE_URL", "VERTEX_BASE_URL"), ("VERTEX_API_KEY",)),
    "mistral/azure": Cloud(
        ("AZUREAI_MISTRAL_BASE_URL", "AZURE_MISTRAL_BASE_URL"), ("AZUREAI_MISTRAL_API_KEY", "AZURE_MISTRAL_API_KEY")
    ),
    "azureai": Cloud(
        ("AZURE_ENDPOINT_URL", "AZUREAI_ENDPOINT_URL", "AZUREAI_BASE_URL"), ("AZUREAI_API_KEY", "AZURE_API_KEY")
    ),
    "bedrock": Cloud(("BEDROCK_BASE_URL",), ("AWS_BEARER_TOKEN_BEDROCK",)),
    "sagemaker": Cloud(()),
}
"""By provider, or for models such as anthropic/bedrock/MODEL by both."""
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
            "problem": None
            if p.used
            else own_keys.held_problem(p.variable.removesuffix("_API_KEY"))
            or with_reason(f"{p.variable} isn't set.", *p.others),
            "models": list(p.models),
            "source": own_keys.source(p.used) if p.used else None,
            "instead_of": own_keys.instead_of(p.variable.removesuffix("_API_KEY")),
        }
        for p in KEY_PROVIDERS
        if p.used or p.name in ALWAYS_SHOWN
    ]


def local_servers() -> list[dict]:
    """The servers of models that answer on this computer. No other computer is asked."""
    ports = dict.fromkeys(program.port for program in PROGRAMS)
    with ThreadPoolExecutor(max_workers=len(ports) + 1) as pool:
        ollama = pool.submit(_ollama)
        others = {port: pool.submit(_look, port) for port in ports}
    found = []
    if (there := ollama.result()) is not None:
        found.append(
            {
                "name": "Ollama",
                "address": f"{HERE}:{_ollama_port()}",
                "models": [f"ollama/{name}" for name, remote in there.items() if not remote],
                "problem": _ollama_elsewhere(),
                "needs_key": False,
            }
        )
    for port, asked in others.items():
        if there is not None and port == _ollama_port():
            continue
        if (server := asked.result()) is not None:
            found.append(
                {
                    "name": _called(port, server),
                    "address": f"{HERE}:{port}",
                    "models": [f"openai-api/local-{port}/{name}" for name in server.models],
                    "problem": f"It {_wants_key(port)}" if server.needs_key else None,
                    "needs_key": server.needs_key,
                }
            )
    return found


def _called(port: int, server: "_Server") -> str:
    said = {next((p.name for p in PROGRAMS if p.says == owner), None) for owner in server.owners}
    if len(said) == 1 and (name := said.pop()):
        return name
    at_port = [p for p in PROGRAMS if p.port == port]
    alone = len(at_port) == 1 and at_port[0].says is None and not server.as_ollama
    return at_port[0].name if alone else f"Server on port {port}"


def _wants_key(port: int) -> str:
    return (
        f"wants its API key. Add it with the key under Other server in the app, at http://{HERE}:{port}/v1. Or set"
        " GG_EVAL_ONLY_MINE_BASE_URL to that address and GG_EVAL_ONLY_MINE_API_KEY to the key, and name a model"
        " openai-api/mine/MODEL."
    )


def _ollama_elsewhere() -> str | None:
    url = os.environ.get("OLLAMA_BASE_URL", "")
    if not url or is_here(url):
        return None
    return "OLLAMA_BASE_URL is set to another server, so gg-eval would use the Ollama there."


def _ollama_port() -> int:
    """Where the Ollama of this computer listens, which OLLAMA_BASE_URL may say."""
    url = os.environ.get("OLLAMA_BASE_URL", "")
    try:
        return (urlsplit(url).port if is_here(url) else None) or OLLAMA_PORT
    except ValueError:
        return OLLAMA_PORT


def _ollama() -> dict[str, bool] | None:
    """The models Ollama has, and whether each runs on another computer, as its cloud models do. None if it isn't
    running."""
    there = _ollamas(*_ask(_ollama_port(), "/api/tags"))
    return None if there is None else dict([*there.items()][:MOST_MODELS])


def _ollamas(status: int, said: object) -> dict[str, bool] | None:
    models = said.get("models") if status == 200 and isinstance(said, dict) else None
    if not isinstance(models, list):
        return None
    return {
        m["name"]: bool(m.get("remote_host") or m.get("remote_model")) or _is_cloud(m["name"])
        for m in models
        if isinstance(m, dict) and _is_name(m.get("name"))
    }


def _is_cloud(name: str) -> bool:
    return name.rpartition(":")[2] == "cloud" or name.endswith("-cloud")


@dataclass(frozen=True)
class _Server:
    """One that lists its models as OpenAI does, or would with its key."""

    models: list[str]
    owners: set[str]
    """Whom it says they are owned by, which can be the program itself."""
    as_ollama: bool = False
    """Whether it can also be asked as Ollama is."""
    needs_key: bool = False


def _look(port: int) -> _Server | None:
    status, said = _ask(port, "/v1/models")
    if not isinstance(said, dict):
        return None
    if status == 401:
        # Anything can be on these ports, and many programs refuse with an error. Only this is how OpenAI does.
        no = said.get("error")
        as_openai = isinstance(no, dict) and isinstance(no.get("message"), str) and {"type", "code"} <= no.keys()
        return _Server([], set(), needs_key=True) if as_openai else None
    models = said.get("data")
    if status != 200 or not isinstance(models, list):
        return None
    listed = [m for m in models if isinstance(m, dict) and _is_name(m.get("id"))]
    ollamas = None
    # Ollama can be on any port, and its names all have a tag. Only at its own address does it say what it asks
    # elsewhere for. Others aren't asked, as some write each question that they don't know to their log.
    if any(":" in m["id"] for m in listed):
        status, said = _ask(port, "/api/tags")
        if not status:
            return None
        ollamas = _ollamas(status, said)
    away = {name for name, remote in (ollamas or {}).items() if remote}
    here = [m for m in listed if m.get("owned_by") != ELSEWHERE and m["id"] not in away and not _is_cloud(m["id"])]
    here = here[:MOST_MODELS]
    return _Server([m["id"] for m in here], {str(m.get("owned_by")) for m in here}, as_ollama=ollamas is not None)


def _is_name(value: object) -> bool:
    # Models for searching text can't grade or talk.
    return isinstance(value, str) and MODEL_NAME.fullmatch(value) is not None and "embed" not in value.lower()


def _ask(port: int, path: str) -> tuple[int, object]:
    """The status that a server on this computer answers with, or 0 without an answer, and the JSON, or None. Straight
    to it: no proxy, and nowhere that it redirects to."""
    connection, out_of_time = http.client.HTTPConnection(HERE, port, timeout=LOOK_TIMEOUT_S), None
    try:
        connection.connect()
        # A socket's own time limit starts again with each piece that comes.
        out_of_time = threading.Timer(LOOK_TIMEOUT_S, _hang_up, [connection.sock])
        out_of_time.start()
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        data = response.read(MOST_BYTES + 1)
        if len(data) > MOST_BYTES:
            return 0, None
        try:
            return response.status, json.loads(data)
        except (ValueError, RecursionError):
            return response.status, None
    except (OSError, http.client.HTTPException):
        return 0, None
    finally:
        if out_of_time:
            out_of_time.cancel()
        connection.close()


def _hang_up(connected: socket.socket) -> None:
    with suppress(OSError):
        connected.shutdown(socket.SHUT_RDWR)


def _host(url: str) -> str:
    return urlsplit(url if "//" in url else f"//{url}").hostname or ""


def where(url: str) -> str:
    """The host and port of an address, to show: the rest can have a password or a key in it."""
    try:
        said = urlsplit(url if "//" in url else f"//{url}")
        host, port = said.hostname, said.port
    except ValueError:
        host = None
    if not host:
        return "its address"
    host = f"[{host}]" if ":" in host else host
    return f"{host}:{port}" if port else host


def is_here(url: str) -> bool:
    try:
        host = _host(url)
    except ValueError:
        return False
    return host in ("localhost", "::1", "0.0.0.0") or re.fullmatch(r"127(\.\d{1,3}){3}", host) is not None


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
        has = _ollama() or {}
        return "elsewhere" if has.get(model) or has.get(f"{model}:latest") else "local"
    if LOCAL_SERVER.fullmatch(name):
        return "elsewhere" if _is_cloud(name) else "local"
    if provider in RUNS_HERE:
        there = _address_for(provider)
        return "local" if there is None or is_here(there[1]) else "elsewhere"
    if provider in SERVICES:
        there = _address(f"{_variable(model.partition('/')[0])}_BASE_URL")
        if there and is_here(there[1]):
            return "elsewhere" if _is_cloud(name) else "local"
        return "api_key"
    return "elsewhere" if other_address(provider, model) else "api_key"


def _on_a_plans_token(provider: str, model: str) -> bool:
    """Whether a model would be asked with the token of a Claude plan, wherever that was put, or could be."""
    cloud = cloud_of(provider, model)
    if provider == "anthropic" and not cloud and os.environ.get(AUTH_TOKEN, "").strip():
        return True
    named = _service(provider, model)
    # What the providers' own libraries add to every question. Most of Inspect's providers use OpenAI's, which adds
    # nothing for one that was given to gg-eval alone: see own_keys.without_openais.
    library = "ANTHROPIC" if provider == "anthropic" else None if provider in NOT_OPENAIS else "OPENAI"
    if library == "OPENAI" and not cloud and named != "OPENAI" and own_keys.is_given(named):
        library = None
    for line in os.environ.get(f"{library}_CUSTOM_HEADERS", "").splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() == "authorization" or claude_codex.PLAN_TOKEN in value:
            return True
    if cloud:
        keys = cloud.keys
    else:
        keys = (f"{named}_API_KEY", *OTHER_KEYS.get(provider, ()))
    return any(claude_codex.PLAN_TOKEN in os.environ.get(name, "") for name in keys)


NOT_OPENAIS = ("google", "hf", "mockllm")
"""The providers that use neither OpenAI's library nor Anthropic's."""


def _variable(name: str) -> str:
    return name.upper().replace("-", "_")


def _service(provider: str, model: str) -> str:
    """How the variables of who is asked start."""
    return _variable(model.partition("/")[0] if provider in SERVICES else provider)


def cloud_of(provider: str, model: str) -> Cloud | None:
    first, deeper, _ = model.partition("/")
    if provider == "google" and not deeper and os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() == "true":
        first = "vertex"
    return CLOUDS.get(f"{provider}/{first}" if deeper or first == "vertex" else provider) or CLOUDS.get(provider)


def on_a_cloud_account(provider: str, model: str) -> bool:
    """Whether Inspect signs in with the user's account with a cloud, as it can for Google's own API too."""
    keyless = not any(os.environ.get(name) for name in ("GOOGLE_API_KEY", "VERTEX_API_KEY"))
    adc = os.environ.get(own_keys.GOOGLE_ADC, "").lower() in ("true", "1", "yes")
    return cloud_of(provider, model) is not None or (provider == "google" and adc and keyless)


def _address(*names: str, after: tuple[str, ...] = ()) -> tuple[str, str] | None:
    """The first of these variables that gives an address, and the address. Inspect's own for every provider comes after
    a provider's, and before what only its library reads."""
    return next(((name, url) for name in (*names, EVERY_ADDRESS, *after) if (url := os.environ.get(name, ""))), None)


def _address_for(provider: str) -> tuple[str, str] | None:
    """Where one of RUNS_HERE goes instead, if it does."""
    variable = RUNS_HERE[provider]
    return _address(variable) if variable else None


def loaded_by_inspect(provider: str) -> bool:
    """Whether Inspect loads the model itself, so that no server that it doesn't know is asked."""
    return provider in RUNS_HERE and provider != "llama-cpp-python" and _address_for(provider) is None


def other_address(provider: str, model: str) -> str | None:
    """The variable that has another server asked than the provider's own, if one does. Each user of a cloud can have
    an address of their own there, so for those it is one on this computer."""
    if cloud := cloud_of(provider, model):
        there = _address(*cloud.addresses)
        return there[0] if there and is_here(there[1]) else None
    if provider not in OWN_ADDRESS:
        return None
    names = ("XAI_BASE_URL", "GROK_BASE_URL") if provider == "grok" else (f"{_variable(provider)}_BASE_URL",)
    there = _address(*names, after=("GOOGLE_GEMINI_BASE_URL",) if provider == "google" else ())
    if there is None:
        return None
    try:
        own = f".{_host(there[1])}".endswith(f".{OWN_ADDRESS[provider]}")
    except ValueError:
        own = False
    return None if own else there[0]


def prepare(name: str) -> None:
    """Makes a model on this computer ready to be used by its name, or says in plain words why it can't be."""
    provider, _, model = name.partition("/")
    _keep_keys_apart()
    if not cloud_of(provider, model) and (problem := own_keys.held_problem(_service(provider, model))):
        raise ModelError(problem)
    if server := LOCAL_SERVER.fullmatch(name):
        port = int(server[1])
        if not 0 < port < 65536:
            raise ModelError(f"{port} isn't a port.")
        there = _look(port)
        if there is None:
            raise ModelError(f"Nothing that serves models as OpenAI does answers at {HERE}:{port}.")
        if there.needs_key:
            raise ModelError(f"The server at {HERE}:{port} {_wants_key(port)}")
        if server[2] not in there.models:
            raise ModelError(f"The server at {HERE}:{port} doesn't have {server[2]}. It has: {some(there.models)}.")
        # Inspect reads these by the name of the service. Only this one's, and it needs some key.
        os.environ[f"LOCAL_{port}_BASE_URL"] = f"http://{HERE}:{port}/v1"
        os.environ[f"LOCAL_{port}_API_KEY"] = "none"
    elif provider == "ollama" and not _ollama_elsewhere():
        there, port = _ollama(), _ollama_port()
        if there is None:
            raise ModelError(f"Ollama isn't running at {HERE}:{port}. Start it, then try again.")
        if model not in there and f"{model}:latest" not in there:
            raise ModelError(f"Ollama doesn't have {model}. `ollama pull {model}` gets it. It has: {some([*there])}.")
        # The one that was just asked, as `localhost` can be another.
        os.environ["OLLAMA_BASE_URL"] = f"http://{HERE}:{port}/v1"
    elif provider in SERVICES:
        there = _address(f"{_variable(model.partition('/')[0])}_BASE_URL")
        # Inspect would try again without end. Through a proxy, only the question itself can tell.
        if there and (is_here(there[1]) or not getproxies()) and not _listens(there[1]):
            raise ModelError(f"Nothing answers at {where(there[1])}. Check the address and that the server is running.")
        if there and is_here(there[1]):
            for variable, value in _no_proxy([HERE, "localhost", "::1"]).items():
                own_keys.only_here(variable, value)
        return
    else:
        return
    # A proxy that is set for everything else would be sent what is meant for this computer.
    os.environ.update(_no_proxy([HERE, "localhost"]))


def _no_proxy(hosts: list[str]) -> dict[str, str]:
    """The variables that say what is asked without a proxy, with these hosts too."""
    env = {name: os.environ[name] for name in ("NO_PROXY", "no_proxy") if name in os.environ}
    for variable in ("NO_PROXY", "no_proxy"):
        kept = env.get(variable) or env.get("no_proxy") or env.get("NO_PROXY") or ""
        if kept != "*":
            env[variable] = ",".join(filter(None, [kept, *hosts]))
    return env


def _listens(url: str) -> bool:
    try:
        said = urlsplit(url)
        port = said.port or (443 if said.scheme == "https" else 80)
        with socket.create_connection((said.hostname or HERE, port), timeout=REACH_TIMEOUT_S):
            return True
    except (OSError, ValueError):
        return False


def _keep_keys_apart() -> None:
    """Has every provider that is asked as OpenAI is, but OpenAI itself, asked without what is OpenAI's own.

    And has what a server says when it refuses a question reach Inspect, and so the run's log, without the key that it
    was asked with, which some repeat."""
    from inspect_ai.model._providers.openai_compatible import OpenAICompatibleAPI

    made, set_up = OpenAICompatibleAPI._create_http_client, OpenAICompatibleAPI._create_client
    if made.__name__ == "without_keys":
        return

    def without_keys(self: OpenAICompatibleAPI):
        client = made(self)

        async def clean(response) -> None:
            key = (self.api_key or "").encode()
            if response.status_code >= 400 and len(key) >= own_keys.SHORTEST_SECRET:
                response._content = (await response.aread()).replace(key, b"[API key]")

        client.event_hooks = {**client.event_hooks, "response": [*client.event_hooks["response"], clean]}
        return client

    def without_openais(self: OpenAICompatibleAPI):
        with own_keys.without_openais(self.service):
            return set_up(self)

    setattr(OpenAICompatibleAPI, "_create_http_client", without_keys)  # noqa: B010
    setattr(OpenAICompatibleAPI, "_create_client", without_openais)  # noqa: B010


def some(names: list[str]) -> str:
    return ", ".join(names[:5]) + (" and more" if len(names) > 5 else "") if names else "none"
