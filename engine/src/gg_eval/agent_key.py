"""Whether an agent's model needs an API key that the agent won't have, as far as its code and files show.

The code is read and never run, and there is only a warning when nothing in it says otherwise: a key can come from
anywhere that the agent's own code looks.
"""

import ast
import os
import re
from collections.abc import Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

from dotenv.parser import parse_stream
from pydantic import ValidationError

from gg_eval import own_keys, store
from gg_eval.agents import LANGGRAPH_FILE, Agent, HttpAgent, LangGraphAgent, LangGraphFile, PythonAgent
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
ASKS = {"create", "parse", "stream", "bind", "with_options", "with_raw_response"}
"""How a client's calls that name a model end."""
CLIENTS = {"OpenAI", "AsyncOpenAI", "Anthropic", "AsyncAnthropic"}
MOST_STEPS = 5
"""From a name to what it stands for, which can be a name too."""
SETTINGS = re.compile(r"\.env(?!.*(?:example|sample|template)).*")
MOST_SETTINGS_BYTES = 100_000


def missing_key(repo: Path, agent: Agent) -> dict[str, str | None] | None:
    """The provider of the agent's model and the variable for its key, if the agent has no key for it. For a web
    address, a variable that its headers name and that isn't set, with no provider. `model` is the one that its code
    names, or None when that can't be told."""
    if isinstance(agent, HttpAgent):
        env = own_keys.for_agents()
        unset = [name for name in agent.variables if not _has(env, (name,))]
        return {"provider": None, "variable": unset[0], "model": None} if unset else None
    if not isinstance(agent, PythonAgent | LangGraphAgent):
        return None
    try:
        env = own_keys.for_agents()
        if isinstance(agent, LangGraphAgent) and ":" not in agent.graph:
            agent, more = _in_langgraph_file(repo, agent)
            env |= more
        provider, model = _model(repo, agent)
        if agent.with_tools:
            # What an eval with tools of its own starts instead. The one warning is for every eval.
            entry = "graph" if isinstance(agent, LangGraphAgent) else "entry"
            other, its_model = _model(repo, agent.model_copy(update={entry: agent.with_tools}))
            if other != provider:
                return None
            model = model if its_model == model else None
        if provider is None:
            return None
        # It asks another address, or an account with a cloud.
        if any(name.startswith(provider.title.upper()) and re.search("BASE|VERTEX", name) for name in env):
            return None
        if _has(env, provider.keys) or _in_settings(repo / agent.folder, provider.keys):
            return None
    except (OSError, RuntimeError, LookupError, ValidationError, SyntaxError, ValueError):
        return None
    return {"provider": provider.title, "variable": provider.keys[0], "model": model}


def _in_langgraph_file(repo: Path, agent: LangGraphAgent) -> tuple[LangGraphAgent, dict[str, str]]:
    """The agent with its graph and folders as langgraph.json has them, and the variables that it gets from there."""
    home = repo / agent.folder
    config = LangGraphFile.model_validate_json(_read(home / LANGGRAPH_FILE, repo))
    graph = config.entry(agent.graph)
    if ":" not in graph:
        raise ValueError(f"{graph} names no file.")
    env = config.env if isinstance(config.env, dict) else _settings(home / config.env, repo)
    return agent.model_copy(update={"graph": graph, "python_path": [*config.dependencies, *agent.python_path]}), env


def _model(repo: Path, agent: Agent) -> tuple[Provider | None, str | None]:
    """The one provider that the agent's code uses and the one model of it that the code names. Each is None if there
    are others, or it can't be told."""
    files = read_agent(repo, agent)
    sizes = [len(text) for text in files.values()]
    # Past these there is more, which wasn't read.
    if len(files) >= MOST_FILES or max(sizes, default=0) >= MOST_PER_FILE or sum(sizes) >= MOST_IN_ALL:
        return None, None
    code = {path: text for path, text in files.items() if path.endswith(".py")}
    if not code or any(ANOTHER_WAY.search(text) for text in code.values()):
        return None, None
    trees = {path: ast.parse(text) for path, text in code.items()}
    found = {provider for tree in trees.values() for provider in _in_code(tree)}
    said = getattr(agent, "uses_model", None)
    if said and (named := _of_model(said)):
        found.add(named)
    if len(found) != 1:
        return None, None
    [provider] = found
    names = {name for path in trees for name in _names(path, trees, provider)}
    if said:
        # What the user says of it counts where the code doesn't tell.
        names = (names - {None}) | {_name(re.sub(f"^{provider.prefix}[:/]", "", said))}
    return provider, names.pop() if len(names) == 1 else None


def _names(path: str, trees: dict[str, ast.Module], provider: Provider) -> Iterator[str | None]:
    """The model at each place where the code picks one, or None where that can't be told from the code alone: the agent
    can be run on the model that this finds, so it must not be another one that the code only mentions. Whatever could
    pick one and can't be read is None too, as finding none only leaves the choice to the person."""
    known = provider.classes | MAKERS

    def named(value: ast.expr) -> Iterator[str | None]:
        place = path
        for _ in range(MOST_STEPS):
            if not isinstance(value, ast.Name) or (found := _bound(value.id, place, trees)) is None:
                break
            value, place = found
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            name = value.value.removeprefix(f"{provider.prefix}:")
            yield name if _name(name) and provider.model.match(name) else None
        elif not (isinstance(value, ast.Call) and _called(value) in known):
            yield None

    for node in ast.walk(trees[path]):
        if isinstance(node, ast.Call):
            given = [k.value for k in node.keywords if k.arg in ("model", "model_name")]
            if _called(node) in MAKERS:
                given = given or node.args[:1]
            for value in given:
                yield from named(value)
            # Its library's default, or what a dictionary has. A client is told the model with each question.
            asks = _called(node) in known - CLIENTS or _called(node) in ASKS
            if asks and (any(k.arg is None for k in node.keywords) or (not given and _called(node) in known)):
                yield None
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "model":
                    yield from named(value)


def _bound(name: str, path: str, trees: dict[str, ast.Module]) -> tuple[ast.expr, str] | None:
    """What a name stands for in a file and the file that says so, or None if it isn't given a value exactly once."""
    values: list[tuple[ast.expr, str]] = []
    # A loop, a parameter and such give it one too.
    given = 0
    for node in ast.walk(trees[path]):
        if isinstance(node, ast.Name):
            given += node.id == name and isinstance(node.ctx, ast.Store)
        elif isinstance(node, ast.arg):
            given += node.arg == name
        elif isinstance(node, ast.Assign | ast.AnnAssign) and node.value:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            values += [(node.value, path) for t in targets if isinstance(t, ast.Name) and t.id == name]
        elif isinstance(node, ast.ImportFrom):
            of = [a.name for a in node.names if (a.asname or a.name) == name]
            given += len(of)
            # Where Python would look: from the file's own folder, or for a whole name from any that it is in.
            above = list(Path(path).parents)
            folders = above[node.level - 1 : node.level] if node.level else above
            module = f"{(node.module or '').replace('.', '/')}.py"
            files = [f for folder in folders if (f := (folder / module).as_posix()) in trees]
            if of and len(files) == 1:
                values.append((ast.Name(of[0], ast.Load()), files[0]))
    return values[0] if given == len(values) == 1 else None


def _name(said: str) -> str | None:
    return said if re.fullmatch(r"[\w.-]+", said) else None


def _called(node: ast.Call) -> str | None:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)


def _in_code(tree: ast.Module) -> Iterator[Provider]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            prefix, colon, model = node.value.partition(":")
            if colon and re.fullmatch(r"[\w.-]+", model):
                yield from (provider for provider in PROVIDERS if provider.prefix == prefix)
        elif isinstance(node, ast.Call):
            called = _called(node)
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
    for folder in (home.resolve(), *home.resolve().parents):
        names = []
        # A folder that can't be read has nothing for the agent either.
        with suppress(OSError):
            names = [name for name in os.listdir(folder) if SETTINGS.fullmatch(name)]
        # Some keep a Python environment in a folder called .env.
        if any(_has(_settings(folder / name), keys) for name in names if not (folder / name).is_dir()):
            return True
    return False


def in_dotenv(home: Path, name: str) -> str | None:
    """What the nearest .env, from the agent's folder up, gives a variable that isn't set."""
    for folder in (home.resolve(), *home.resolve().parents):
        with suppress(OSError):
            if (folder / ".env").is_file():
                return _settings(folder / ".env").get(name)
    return None


def _has(env: Mapping[str, str], keys: tuple[str, ...]) -> bool:
    return any(env.get(name, "").strip() for name in keys)


def _settings(file: Path, repo: Path | None = None) -> dict[str, str]:
    """What a .env gives, or nothing for one that isn't there. Raises OSError as `_read` does."""
    try:
        text = _read(file, repo)
    except FileNotFoundError:
        return {}
    return {said.key: said.value for said in parse_stream(StringIO(text)) if said.key and said.value is not None}


def _read(file: Path, repo: Path | None = None) -> str:
    """The text of an ordinary file, inside `repo` if one is given. Raises OSError for anything else and for a very
    large one: this is read as a folder is opened, and the folder can be anyone's."""
    # By how the path is written first, so that nothing outside the repository is even looked at.
    if repo and not Path(os.path.normpath(file)).is_relative_to(repo):
        raise OSError(f"{file.name} isn't in the repository.")
    real = file.resolve()
    if repo and not real.is_relative_to(repo.resolve()):
        raise OSError(f"{file.name} leads out of the repository.")
    with store.open_file(real) as f:
        data = f.read(MOST_SETTINGS_BYTES + 1)
    if len(data) > MOST_SETTINGS_BYTES:
        raise OSError(f"{file.name} is too large.")
    return data.decode("utf-8", "replace")
