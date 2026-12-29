"""Whether an agent's model needs an API key that the agent won't have, as far as its code and files show.

The code is read and never run, and there is only a warning when nothing in it says otherwise: a key can come from
anywhere that the agent's own code looks.
"""

import ast
import os
import re
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from gg_eval import own_keys
from gg_eval.agents import Agent, AgentError, ClaudeCodeAgent, LangGraphAgent
from gg_eval.suggest import MOST_FILES, MOST_IN_ALL, MOST_PER_FILE, read_agent


@dataclass(frozen=True)
class Provider:
    title: str
    keys: tuple[str, ...]
    """What its libraries sign in with. The first is the one to tell the user to set."""
    prefix: str
    """How LangChain names one of its models, such as openai:gpt-4.1."""
    classes: frozenset[str]
    model: re.Pattern
    """How its models' names start."""


PROVIDERS = (
    Provider(
        "OpenAI",
        ("OPENAI_API_KEY", "OPENAI_ADMIN_KEY"),
        "openai",
        frozenset({"ChatOpenAI", "OpenAI", "AsyncOpenAI"}),
        re.compile(r"(?:gpt-(?!oss)|o[134](?![a-z0-9]))"),
    ),
    Provider(
        "Anthropic",
        ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
        "anthropic",
        frozenset({"ChatAnthropic", "Anthropic", "AsyncAnthropic"}),
        re.compile("claude-"),
    ),
    Provider(
        "Google",
        ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
        "google_genai",
        frozenset({"ChatGoogleGenerativeAI"}),
        re.compile("(?!)"),
    ),
)
# Any of these in the code can have the model asked another way: a key of its own, another address, or another account.
ANOTHER_WAY = re.compile(
    r"api_key|base_url|api_base|auth_token|credentials|http_client|gateway|proxy|azure|bedrock|vertex|openrouter"
    r"|litellm|ollama|secret|keyring|getpass|environ\b.*=[^=]|setdefault|putenv"
    r"|load_dotenv\([^)]|dotenv_values",
    re.IGNORECASE,
)
MAKERS = {"init_chat_model", "create_agent", "create_react_agent", "create_deep_agent", "async_create_deep_agent"}
SETTINGS = re.compile(r"\.env(?!.*(?:example|sample|template)).*")
MOST_SETTINGS_BYTES = 1_000_000


def missing_key(repo: Path, agent: Agent) -> dict[str, str] | None:
    """The provider of the agent's model and the variable for its key, if the agent has no key for it."""
    if isinstance(agent, ClaudeCodeAgent):
        return None
    try:
        env = own_keys.for_agents()
        if isinstance(agent, LangGraphAgent):
            env |= agent._from_langgraph_file(repo)[2] or {}
        provider = _provider(repo, agent)
    except (AgentError, OSError, ValidationError, SyntaxError, ValueError, RecursionError):
        return None
    if provider is None:
        return None
    # It asks another address, or an account with a cloud.
    if any(name.startswith(provider.title.upper()) and re.search("BASE|VERTEX", name) for name in env):
        return None
    if any(env.get(name, "").strip() for name in provider.keys) or _in_settings(repo / agent.folder, provider.keys):
        return None
    return {"provider": provider.title, "variable": provider.keys[0]}


def _provider(repo: Path, agent: Agent) -> Provider | None:
    """The one provider that the agent's code uses, or None if there are others, or it can't be told."""
    files = read_agent(repo, agent)
    sizes = [len(text) for text in files.values()]
    # Past these there is more, which wasn't read.
    if len(files) >= MOST_FILES or max(sizes, default=0) >= MOST_PER_FILE or sum(sizes) >= MOST_IN_ALL:
        return None
    code = [text for path, text in files.items() if path.endswith(".py")]
    if not code or any(ANOTHER_WAY.search(text) for text in code):
        return None
    found = {provider for text in code for provider in _in_code(ast.parse(text))}
    said = getattr(agent, "uses_model", None)
    if said and (named := _of_model(said)):
        found.add(named)
    return found.pop() if len(found) == 1 else None


def _in_code(tree: ast.Module) -> Iterator[Provider]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            prefix, colon, model = node.value.partition(":")
            if colon and re.fullmatch(r"[\w.-]+", model):
                yield from (provider for provider in PROVIDERS if provider.prefix == prefix)
        elif isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            yield from (provider for provider in PROVIDERS if called in provider.classes)
            if called in MAKERS:
                given = [*node.args[:1], *(k.value for k in node.keywords if k.arg == "model")]
                names = [a.value for a in given if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                yield from filter(None, map(_of_model, names))


def _of_model(name: str) -> Provider | None:
    before = re.split("[:/]", name)[0]
    return next((p for p in PROVIDERS if before == p.prefix or p.model.match(name)), None)


def _in_settings(home: Path, keys: tuple[str, ...]) -> bool:
    """Whether a .env that the agent could read, from its folder up, has one of these."""
    has = re.compile(rf"^\s*(?:export\s+)?(?:{'|'.join(keys)})\s*=\s*[^\s#]", re.MULTILINE)
    for folder in (home.resolve(), *home.resolve().parents):
        # A folder that can't be read has nothing for the agent either.
        with suppress(OSError):
            for name in os.listdir(folder):
                file = folder / name
                if SETTINGS.fullmatch(name) and file.is_file() and file.stat().st_size <= MOST_SETTINGS_BYTES:
                    if has.search(file.read_text(encoding="utf-8", errors="replace")):
                        return True
    return False
