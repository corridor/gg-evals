"""Keys and addresses given to gg-eval alone, as the desktop app does with those added in it: what uses them, who pays,
what the user's agent gets, and that no key is written or shown anywhere."""

import json
import os
import threading
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

import anyio
import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.model import get_model
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import agents, models, own_keys, run_on
from gg_eval import run as run_module
from gg_eval.catalog import load_catalog
from gg_eval.cli import app

ADDED = "sk-added-in-the-app-0123456789"
SHELL = "sk-from-the-shell-0123456789"
FILE = "sk-from-the-dotenv-0123456789"
KEY_OF_ACME = "sk-of-acme-0123456789"
PLAN = "sk-ant-oat01-made-up-0123456789"
AGENTS = """agents:
  - {name: claude, type: claude-code, model: claude-test}
  - {name: bot, type: python, entry: "bot:answer", with_tools: "bot:make"}
"""
# An agent that says what it was started with, in both ways that gg-eval starts one.
BOT = """import json, os, pathlib
def tell():
    pathlib.Path("env.json").write_text(json.dumps(dict(os.environ)))
def answer(question):
    tell()
    return "A"
def make(tools, system_prompt):
    tell()
    return lambda text: "It comes to 5.0"
"""


@pytest.fixture(autouse=True)
def nothing_set(monkeypatch, tmp_path_factory):
    endings = ("_API_KEY", "_BASE_URL", "_CUSTOM_HEADERS", "_AUTH_TOKEN", "_ENDPOINT", "_OAUTH_TOKEN")
    for name in [*os.environ]:
        if name.endswith(endings) or name.startswith(own_keys.ONLY):
            monkeypatch.delenv(name)
    before = dict(os.environ)
    monkeypatch.chdir(tmp_path_factory.mktemp("started in"))
    yield
    for name in {*os.environ} - {*before}:
        del os.environ[name]
    own_keys.take()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def small(_grader: str) -> Task:
        return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), scorer=simpleqa_scorer())

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    (tmp_path / "gg-eval.yaml").write_text(AGENTS)
    (tmp_path / "CLAUDE.md").write_text("Be brief.")
    (tmp_path / "bot.py").write_text(BOT)
    return tmp_path


def give(monkeypatch, **said: str) -> None:
    for name, value in said.items():
        monkeypatch.setenv(own_keys.ONLY + name, value)


def ask(*args: str):
    return CliRunner().invoke(app, list(args))


def status() -> dict:
    said = ask("status", "--json")
    assert said.exit_code == 0, said.output
    assert not any(key in said.output for key in (ADDED, SHELL, FILE, PLAN))
    return json.loads(said.stdout)


def run(repo, agent, *args, eval="simpleqa_verified"):
    return ask("run", eval, "--repo", str(repo), "--agent", agent, "--json", *args)


def key_of(provider: str) -> dict:
    return next(k for k in status()["keys"] if k["provider"] == provider)


def test_one_is_used_in_place_of_the_shells_and_the_dotenvs(clis, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text(f"GOOGLE_API_KEY={FILE}\nDEEPSEEK_API_KEY={FILE}\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    give(monkeypatch, OPENAI_API_KEY=ADDED, GOOGLE_API_KEY=ADDED, OPENROUTER_API_KEY=ADDED)
    said = {k["provider"]: (k["source"], k["instead_of"]) for k in status()["keys"] if k["set"]}
    assert said == {
        "openai": ("gg-eval", "environment"),
        "google": ("gg-eval", "dotenv"),
        "openrouter": ("gg-eval", None),
        "deepseek": ("dotenv", None),
    }
    assert [os.environ[name] for name in ("OPENAI_API_KEY", "GOOGLE_API_KEY")] == [ADDED, ADDED]
    # And the agent has what it would have without them.
    env = own_keys.for_agents()
    assert (env["OPENAI_API_KEY"], env["GOOGLE_API_KEY"]) == (SHELL, FILE)
    assert "OPENROUTER_API_KEY" not in env and ADDED not in str(env)


def test_one_is_never_sent_to_another_keys_address_or_mixed_with_its_sign_in(clis, monkeypatch):
    beside = {
        "OPENAI_BASE_URL": "https://gateway.example.com/v1",
        "OPENAI_ORG_ID": "org-of-the-shells-key",
        "ANTHROPIC_BASE_URL": "https://gateway.example.com",
        "ANTHROPIC_AUTH_TOKEN": PLAN,
        "ANTHROPIC_CUSTOM_HEADERS": f"authorization: Bearer {PLAN}",
        "GEMINI_API_KEY": SHELL,
        "GOOGLE_GENAI_USE_VERTEXAI": "true",
    }
    for name, value in beside.items():
        monkeypatch.setenv(name, value)
    assert key_of("openai")["payer"] is None and key_of("anthropic")["payer"] == "plan"
    give(monkeypatch, OPENAI_API_KEY=ADDED, ANTHROPIC_API_KEY=ADDED, GOOGLE_API_KEY=ADDED)
    keys = {k["provider"]: k for k in status()["keys"]}
    assert [keys[name]["payer"] for name in ("openai", "anthropic", "google")] == ["api_key"] * 3
    assert keys["anthropic"]["variable"] == "ANTHROPIC_API_KEY" and keys["anthropic"]["instead_of"] == "environment"
    assert not {*beside} & {*os.environ}
    openai: object = get_model("openai/gpt-6.2-sol", memoize=False).api
    client = openai.client  # ty: ignore[missing-attribute]
    assert (client.api_key, client.base_url.host, client.organization) == (ADDED, "api.openai.com", None)
    assert {name: own_keys.for_agents().get(name) for name in beside} == beside


OPENAIS = {
    "OPENAI_ORG_ID": "org-of-the-shells-key",
    "OPENAI_PROJECT_ID": "project-of-the-shells-key",
    "OPENAI_ADMIN_KEY": SHELL + "-admin",
    "OPENAI_CUSTOM_HEADERS": f"x-gateway: {SHELL}-header\nauthorization: Bearer {SHELL}-bearer",
}


def test_what_is_openais_own_goes_to_openai_alone(repo, clis, monkeypatch, box):
    """With OpenAI on the shell's key and a server that was added, both used by one process."""
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    monkeypatch.setenv("OPENAI_BASE_URL", box.url)
    for name, value in OPENAIS.items():
        monkeypatch.setenv(name, value)
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED, DEEPSEEK_API_KEY=ADDED)
    monkeypatch.setitem(own_keys.OWN_API, "DEEPSEEK", box.url)
    monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", box.url)
    own_keys.take()

    async def ask_all() -> None:
        for name in ("openai-api/my-box/m", "openai/gpt-4o", "deepseek/m", "openai-api/my-box/n"):
            models.prepare(name)
            await get_model(name).generate("Q")

    anyio.run(ask_all)
    openai, *others = sorted((headers for _, headers in box.asked), key=lambda h: h.get("openai-organization") is None)
    assert openai["openai-organization"] == OPENAIS["OPENAI_ORG_ID"] and openai["x-gateway"] == f"{SHELL}-header"
    assert len(others) == 3
    for headers in others:
        assert headers["authorization"] == f"Bearer {ADDED}"
        assert SHELL not in str(headers) and "the-shells-key" not in str(headers)
    # The agent has all of it, and so has what asks OpenAI next.
    assert {name: own_keys.for_agents().get(name) for name in OPENAIS} == OPENAIS
    assert {name: os.environ.get(name) for name in OPENAIS} == OPENAIS
    assert models.payer("openai/gpt-4o") == "plan" and models.payer("openai-api/my-box/m") == "local"


def test_openais_account_goes_to_no_other_provider_even_from_the_shell(monkeypatch, box):
    monkeypatch.setenv("ACME_API_KEY", KEY_OF_ACME)
    monkeypatch.setenv("ACME_BASE_URL", box.url)
    for name, value in OPENAIS.items():
        monkeypatch.setenv(name, value)
    models.prepare("openai-api/acme/m")
    anyio.run(get_model("openai-api/acme/m").generate, "Q")
    [(_, headers)] = box.asked
    assert "openai-organization" not in headers and "openai-project" not in headers
    # The user may have set these for that server, so they stay, and the rule on subscriptions counts them.
    assert headers["x-gateway"] == f"{SHELL}-header" and models.payer("openai-api/acme/m") == "plan"


@pytest.mark.parametrize("sign_in", ["GOOGLE_USE_ADC", "GOOGLE_GENAI_USE_ENTERPRISE", "GOOGLE_GENAI_USE_VERTEXAI"])
def test_googles_other_sign_ins_dont_take_its_place(monkeypatch, sign_in):
    monkeypatch.setenv(sign_in, "true")
    monkeypatch.setenv("GOOGLE_CLOUD_QUOTA_PROJECT", "the-shells-project")
    give(monkeypatch, GOOGLE_API_KEY=ADDED)
    own_keys.take()
    api = get_model("google/gemini-4-neon", memoize=False).api
    assert api.api_key == ADDED and "GOOGLE_CLOUD_QUOTA_PROJECT" not in os.environ
    assert own_keys.for_agents()[sign_in] == "true"


BOTH_WAYS = pytest.mark.parametrize("turned", [False, True], ids=["", "turned"])


def give_in_order(monkeypatch, turned: bool, *said: dict[str, str]) -> None:
    for each in reversed(said) if turned else said:
        give(monkeypatch, **each)


@BOTH_WAYS
def test_each_keeps_its_own_key_and_address(monkeypatch, turned):
    monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", "https://everyone.example.com/v1")
    for name in ("MY_ONE_BASE_URL", "MY_TWO_API_BASE", "OPENAI_API_BASE", "MY_TWO_URL"):
        monkeypatch.setenv(name, "https://theirs.example.com/v1")
    one = {"MY_ONE_BASE_URL": "https://one.example.com/v1", "MY_ONE_API_KEY": ADDED + "1"}
    two = {"MY_TWO_BASE_URL": "https://two.example.com/v1", "MY_TWO_API_KEY": ADDED + "2"}
    give_in_order(monkeypatch, turned, one, two, {"OPENAI_API_KEY": ADDED})
    own_keys.take()
    both = {**one, **two, "OPENAI_API_KEY": ADDED, "OPENAI_BASE_URL": own_keys.OWN_API["OPENAI"]}
    assert {name: os.environ.get(name) for name in both} == both
    assert not {"MY_TWO_API_BASE", "OPENAI_API_BASE", "MY_TWO_URL"} & {*os.environ}


@BOTH_WAYS
@pytest.mark.parametrize(("one", "other"), [("MY_BOX", "MY_BOX_API"), ("GOOGLE", "GEMINI")])
def test_two_that_can_be_taken_for_each_other_stop_the_command(clis, monkeypatch, turned, one, other):
    said = []
    for name in (one, other):
        address = {} if one == "GOOGLE" else {f"{name}_BASE_URL": f"https://{name[-3:].lower()}.example.com"}
        said.append({f"{name}_API_KEY": ADDED, **address})
    give_in_order(monkeypatch, turned, *said)
    result = ask("status")
    assert result.exit_code == 1 and "can be taken for each other" in result.output and ADDED not in result.output


@BOTH_WAYS
def test_clearing_for_one_never_takes_what_another_was_given(monkeypatch, turned):
    # Were such names let through.
    monkeypatch.setattr(own_keys, "_check_names", lambda _: None)
    monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", "https://everyone.example.com/v1")
    one = {"MY_BOX_BASE_URL": "https://box.example.com/v1", "MY_BOX_API_KEY": ADDED + "1"}
    other = {"MY_BOX_API_BASE_URL": "https://api.example.com/v1", "MY_BOX_API_API_KEY": ADDED + "2"}
    give_in_order(monkeypatch, turned, one, other)
    own_keys.take()
    assert {name: os.environ.get(name) for name in one | other} == one | other


def test_one_whose_name_ends_as_an_address_does_keeps_its_own(monkeypatch):
    # Which is read as MY_BOX's by the names that addresses have.
    monkeypatch.setenv("MY_BOX_API_BASE_URL", "https://theirs.example.com/v1")
    give(monkeypatch, MY_BOX_API_BASE_URL="https://box.example.com/v1", MY_BOX_API_API_KEY=ADDED)
    own_keys.take()
    assert os.environ["MY_BOX_API_BASE_URL"] == "https://box.example.com/v1"
    assert os.environ["MY_BOX_API_API_KEY"] == ADDED
    give(monkeypatch, MY_BOX_API_API_KEY=ADDED)
    own_keys.take()
    # With no address of its own, the shell's isn't for it either.
    assert "MY_BOX_API_BASE_URL" not in os.environ


def test_a_server_cant_have_a_name_that_means_something_already(clis, monkeypatch):
    from inspect_ai._util.registry import registry_find, registry_info

    get_model("mockllm/model")
    inspects = {registry_info(x).name.rpartition("/")[2] for x in registry_find(lambda i: i.type == "modelapi")}
    # Those that the tests or gg-eval itself made.
    inspects -= {"customer", "gg-agent", "claude-code", "codex", "elsewhere"}
    clouds = [name for cloud in models.CLOUDS.values() for name in (*cloud.addresses, *cloud.keys)]
    ours = {*models.OWN_ADDRESS, *(name for name in models.RUNS_HERE), *(p.name for p in models.KEY_PROVIDERS)}
    names = {name.upper().replace("-", "_") for name in ours | inspects}
    names |= {found[1] for name in clouds if (found := own_keys.NAME.fullmatch(name))}
    names |= {"INSPECT_EVAL_MODEL", "LOCAL_1234", "OPENAI_API", "GOOGLE_GEMINI"}
    for name in sorted(names):
        give(monkeypatch, **{f"{name}_BASE_URL": "https://box.example.com/v1", f"{name}_API_KEY": ADDED})
        with pytest.raises(own_keys.OwnKeyError, match="means another already"):
            own_keys.take()


def test_what_didnt_stay_together_stops_the_command(clis, monkeypatch):
    put = own_keys._set

    def lose(name, value):
        put(name, None if name == "MY_BOX_BASE_URL" else value)

    monkeypatch.setattr(own_keys, "_set", lose)
    give(monkeypatch, MY_BOX_BASE_URL="https://box.example.com/v1", MY_BOX_API_KEY=ADDED)
    said = ask("status")
    assert said.exit_code == 1 and "didn't stay together" in said.output and ADDED not in said.output


def test_a_key_doesnt_follow_a_server_that_sends_a_question_on(repo, clis, monkeypatch, box, elsewhere):
    box.sends_on = f"{elsewhere.url}/chat/completions"
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED)
    run(repo, "bot", "--grader", "openai-api/my-box/llama")
    assert box.asked and all(headers["authorization"] == f"Bearer {ADDED}" for _, headers in box.asked)
    assert elsewhere.asked and ADDED not in str(elsewhere.asked)


@pytest.mark.parametrize("provider", models.KEY_PROVIDERS, ids=lambda p: p.name)
def test_an_address_for_every_provider_doesnt_get_it(monkeypatch, provider):
    monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", "https://gateway.example.com/v1")
    give(monkeypatch, **{provider.variable: ADDED})
    own_keys.take()
    api = get_model(f"{provider.name}/some-model", memoize=False).api
    assert api.api_key == ADDED
    asked = getattr(getattr(api, "client", None), "base_url", None) or api.base_url
    assert str(asked).rstrip("/") == own_keys.OWN_API[provider.variable.removesuffix("_API_KEY")]
    assert models.payer(f"{provider.name}/some-model") == "api_key"


def test_its_own_api_is_where_inspect_has_it(monkeypatch):
    give(monkeypatch, **{p.variable: ADDED for p in models.KEY_PROVIDERS})
    own_keys.take()
    for name in ("openrouter", "together", "fireworks", "deepseek"):
        assert get_model(f"{name}/some-model", memoize=False).api.base_url == own_keys.OWN_API[name.upper()]


def seen_by(clis, monkeypatch) -> list[dict]:
    """The environment of every start of a CLI from here on, looks at its sign-in included."""
    started, told = [], clis.told
    monkeypatch.setattr(clis, "told", lambda seen: started.append(seen["env"]) or told(seen))
    return started


@pytest.mark.parametrize("grader", ["claude-code/claude-sonnet-5-5", "codex/gpt-6.1-terra", None])
def test_one_never_pays_for_what_is_on_a_sign_in(repo, clis, monkeypatch, grader):
    clis.found = ["claude", "codex"]
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", PLAN)
    give(monkeypatch, ANTHROPIC_API_KEY=ADDED, OPENAI_API_KEY=ADDED)
    started = seen_by(clis, monkeypatch)
    ran = run(repo, "claude", *(["--grader", grader] if grader else []))
    assert ran.exit_code == 0, ran.output
    result = json.loads(ran.stdout)
    assert result["paid_by"] == {"agent": "plan", "grader": "plan"} and result["agent_on"] == "sign-in"
    assert len(clis.runs) == 2 and started
    for env in started:
        assert ADDED not in str(env) and "API_KEY" not in str(env)


def test_a_sign_in_never_pays_for_what_is_on_one(repo, clis, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", PLAN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SHELL)
    give(monkeypatch, ANTHROPIC_API_KEY=ADDED)
    ran = run(repo, "claude", "--agent-on", "api-key", "--grader", "mockllm/model")
    assert ran.exit_code == 0, ran.output
    assert json.loads(ran.stdout)["paid_by"]["agent"] == "api_key"
    [spec] = clis.runs
    assert spec["env"]["ANTHROPIC_API_KEY"] == ADDED
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in spec["env"] and SHELL not in str(spec["env"])


def test_one_doesnt_become_the_grader_by_itself(repo, clis, monkeypatch):
    clis.found = []
    give(monkeypatch, ANTHROPIC_API_KEY=ADDED, OPENAI_API_KEY=ADDED)
    ran = run(repo, "bot")
    assert ran.exit_code == 1 and "can't find Claude Code or Codex" in ran.output and "--grader" in ran.output


def test_the_users_own_agent_isnt_given_one(repo, clis, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    give(monkeypatch, OPENAI_API_KEY=ADDED, ANTHROPIC_API_KEY=ADDED, MY_BOX_API_KEY=ADDED)
    give(monkeypatch, MY_BOX_BASE_URL="https://box.example.com/v1")
    ran = run(repo, "bot", "--grader", "mockllm/model")
    assert ran.exit_code == 0, ran.output
    env = json.loads((repo / "env.json").read_text())
    assert env["OPENAI_API_KEY"] == SHELL
    assert ADDED not in str(env) and "ANTHROPIC_API_KEY" not in env and "MY_BOX" not in str(env)


def test_nor_when_it_is_handed_an_evals_tools(repo, clis, monkeypatch):
    from inspect_ai.solver import generate

    def small(_grader) -> Task:
        return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), solver=generate())

    monkeypatch.setitem(run_module.TASKS, "tau2_airline", replace(run_module.TASKS["tau2_airline"], task=small))
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    give(monkeypatch, OPENAI_API_KEY=ADDED, ANTHROPIC_API_KEY=ADDED)
    run(repo, "bot", "--user-model", "mockllm/model", eval="tau2_airline")
    env = json.loads((repo / "env.json").read_text())
    assert env["OPENAI_API_KEY"] == SHELL and ADDED not in str(env) and "ANTHROPIC_API_KEY" not in env


def test_an_agents_error_shows_neither_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    give(monkeypatch, OPENAI_API_KEY=ADDED)
    own_keys.take()
    assert agents.redact(f"no {SHELL} or {ADDED}") == "no [OPENAI_API_KEY] or [OPENAI_API_KEY]"


def test_a_dotenv_cant_give_one(clis, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text(f"GG_EVAL_ONLY_OPENAI_API_KEY={FILE}\n")
    monkeypatch.chdir(tmp_path)
    assert key_of("openai")["set"] is False and FILE not in str(dict(os.environ))


@pytest.mark.parametrize(
    ("address", "why"),
    [
        ("http://box.example.com/v1", "https"),
        ("http://192.168.1.4:8000/v1", "https"),
        ("http://localhost.example.com/v1", "https"),
        ("http://127.0.0.1@box.example.com/v1", "sign-in"),
        ("https://me:secret-word@box.example.com/v1", "sign-in"),
        ("https://box.example.com/v1?key=secret-word", "?"),
        ("ftp://box.example.com", "web address"),
        ("box.example.com/v1", "web address"),
        ("https://[::1", "web address"),
    ],
)
def test_an_address_a_key_cant_go_to_stops_the_command(clis, monkeypatch, address, why):
    give(monkeypatch, MY_BOX_BASE_URL=address, MY_BOX_API_KEY=ADDED)
    said = ask("status")
    assert said.exit_code == 1 and why in said.output
    assert ADDED not in said.output and "secret-word" not in said.output


def test_only_keys_and_addresses_are_taken(monkeypatch):
    give(monkeypatch, PATH="/theirs")
    said = ask("status")
    assert said.exit_code == 1 and "GG_EVAL_ONLY_PATH" in said.output and os.environ["PATH"] != "/theirs"


class Box:
    """A server that works like OpenAI's API, for a test to look at what it was sent."""

    def __init__(self) -> None:
        self.port = 0
        self.asked: list[tuple[str, dict[str, str]]] = []
        self.models: object = {"data": [{"id": "llama"}]}
        self.status = 200
        self.location: str | None = None
        self.repeats_key = False
        self.sends_on: str | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


@pytest.fixture
def box(monkeypatch):
    # Inspect keeps the models it made, with the address of another test's server.
    monkeypatch.setattr("inspect_ai.model._model._models", {})
    with serving() as fake:
        yield fake


@pytest.fixture
def elsewhere():
    with serving() as fake:
        yield fake


@contextmanager
def serving():
    fake = Box()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def answer(self, status: int, said: object):
            self.send_response(status)
            if fake.location:
                self.send_header("Location", fake.location)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(said).encode())

        def do_GET(self):
            fake.asked.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
            self.answer(fake.status, fake.models)

        def do_POST(self):
            headers = {k.lower(): v for k, v in self.headers.items()}
            fake.asked.append((self.path, headers))
            self.rfile.read(int(headers["content-length"]))
            if fake.sends_on:
                self.send_response(307)
                self.send_header("Location", fake.sends_on)
                self.end_headers()
                return
            if fake.repeats_key:
                return self.answer(401, {"error": {"message": f"No such key: {headers['authorization']}"}})
            choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "A"}}
            usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            said = {"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [choice]}
            self.answer(200, said | {"usage": usage})

    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        fake.port = http.server_address[1]
        threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True).start()
        yield fake
        http.shutdown()


def everything_kept(repo) -> bytes:
    """All that a run left in the repository, with what is in its log, which is a zip file."""
    import zipfile

    kept = b""
    for file in (repo / ".gg-eval").rglob("*"):
        if file.is_file():
            kept += file.read_bytes()
        if file.suffix == ".eval":
            with zipfile.ZipFile(file) as log:
                kept += b"".join(log.read(name) for name in log.namelist())
    return kept


@pytest.mark.parametrize("key", [ADDED, None])
def test_another_server_grades(repo, clis, monkeypatch, box, key):
    # A proxy for everything else isn't asked for what is on this computer.
    for name in ("HTTP_PROXY", "http_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    # Set for the same name, for another address.
    monkeypatch.setenv("MY_BOX_API_KEY", SHELL)
    give(monkeypatch, MY_BOX_BASE_URL=box.url, **({"MY_BOX_API_KEY": key} if key else {}))
    ran = run(repo, "bot", "--grader", "openai-api/my-box/llama")
    assert ran.exit_code == 0, ran.output
    assert json.loads(ran.stdout)["paid_by"] == {"grader": "local"}
    assert {path for path, _ in box.asked} == {"/v1/chat/completions"}
    assert {headers["authorization"] for _, headers in box.asked} == {f"Bearer {key or 'none'}"}
    assert ADDED.encode() not in everything_kept(repo) and ADDED not in ran.output


def test_a_key_that_the_server_repeats_is_kept_nowhere(repo, clis, monkeypatch, box):
    box.repeats_key = True
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED)
    ran = run(repo, "bot", "--grader", "openai-api/my-box/llama")
    assert box.asked and "No such key: Bearer [API key]" in ran.output
    kept = everything_kept(repo)
    assert b"[API key]" in kept and ADDED.encode() not in kept and ADDED not in ran.output
    said = ask("suggest", "bot", "--repo", str(repo), "--again", "--model", "openai-api/my-box/llama")
    assert said.exit_code == 1 and "[API key]" in said.output and ADDED not in said.output


def test_nor_one_that_a_provider_repeats(repo, clis, monkeypatch, box):
    box.repeats_key = True
    # Its own address, as Inspect has it for every provider, is this one here.
    monkeypatch.setitem(own_keys.OWN_API, "DEEPSEEK", box.url)
    monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", box.url)
    give(monkeypatch, DEEPSEEK_API_KEY=ADDED)
    ran = run(repo, "bot", "--grader", "deepseek/deepseek-chat")
    assert box.asked and ADDED.encode() not in everything_kept(repo) and ADDED not in ran.output


def test_a_server_that_isnt_running_is_said_before_the_run(repo, clis, monkeypatch):
    give(monkeypatch, MY_BOX_BASE_URL="http://127.0.0.1:9/v1")
    ran = run(repo, "bot", "--grader", "openai-api/my-box/llama")
    assert ran.exit_code == 1 and "Nothing answers at http://127.0.0.1:9/v1" in ran.output
    assert not (repo / "env.json").exists()


@pytest.mark.parametrize(
    ("address", "model", "on", "why"),
    [
        ("http://127.0.0.1:8000/v1", "llama", "local", None),
        ("http://localhost:8000/v1", "llama", "local", None),
        ("http://[::1]:8000/v1", "llama", "local", None),
        ("https://box.example.com/v1", "llama", "api-key", None),
        ("https://box.example.com/v1", "llama", "local", "isn't on this computer"),
        ("https://localhost.example.com/v1", "llama", "local", "isn't on this computer"),
        # As in programs that offer a subscription as a server of models.
        ("http://127.0.0.1:8317/v1", "claude-opus-5-6", "local", "subscription"),
        ("https://box.example.com/v1", "gpt-6.2-sol", "api-key", "subscription"),
    ],
)
def test_one_that_could_look_adversarial_is_held_to_the_same_rule(monkeypatch, address, model, on, why):
    give(monkeypatch, MY_BOX_BASE_URL=address, MY_BOX_API_KEY=ADDED)
    own_keys.take()
    e = load_catalog()[0].model_copy(update={"could_look_adversarial": "It has bait."})
    if why is None:
        return run_on.check_model(e, on, "grader", f"openai-api/my-box/{model}")
    with pytest.raises(run_on.RunOnError, match=why):
        run_on.check_model(e, on, "grader", f"openai-api/my-box/{model}")


def test_a_plans_token_given_as_a_key_is_still_a_plans(monkeypatch):
    give(monkeypatch, ANTHROPIC_API_KEY=PLAN, MY_BOX_API_KEY=PLAN, MY_BOX_BASE_URL="https://box.example.com/v1")
    own_keys.take()
    for name in ("anthropic/claude-sonnet-5-6", "openai-api/my-box/llama"):
        assert models.payer(name) == "plan"


def check(name: str) -> tuple[bool, str]:
    said = ask("check", name, "--json")
    assert said.exit_code == 0 and ADDED not in said.output, said.output
    return tuple(json.loads(said.stdout).values())


def test_a_server_is_asked_what_it_has_only_when_it_is_checked(clis, monkeypatch, box):
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED)
    status()
    assert box.asked == []
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED)
    assert check("openai-api/my-box/llama") == (True, "The server answers, and has llama.")
    [(path, headers)] = box.asked
    assert path == "/v1/models" and headers["authorization"] == f"Bearer {ADDED}"


@pytest.mark.parametrize(
    ("status", "said", "ok", "words"),
    [
        (200, {"data": [{"id": "other"}, {"id": "x\ny"}]}, False, "llama isn't among its models. It has: other."),
        (200, "hello", True, "no list of its models"),
        (404, {}, True, "no list of its models"),
        (401, {"error": f"bad key {ADDED}"}, False, "didn't take the key"),
        (500, {}, False, "error 500"),
    ],
)
def test_what_a_check_says(clis, monkeypatch, box, status, said, ok, words):
    box.status, box.models = status, said
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED)
    found = check("openai-api/my-box/llama")
    assert found[0] is ok and words in found[1]


def test_a_check_doesnt_follow_a_redirect(clis, monkeypatch, box):
    box.status, box.location = 302, f"http://127.0.0.1:{box.port}/elsewhere"
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED)
    found = check("openai-api/my-box/llama")
    assert found[0] is False and "another address" in found[1]
    assert [path for path, _ in box.asked] == ["/v1/models"]


@pytest.mark.parametrize(
    ("provider", "path", "header", "value"),
    [
        ("openai", "/v1/models", "authorization", f"Bearer {ADDED}"),
        ("anthropic", "/v1/models", "x-api-key", ADDED),
        ("google", "/v1beta/models", "x-goog-api-key", ADDED),
        ("openrouter", "/v1/key", "authorization", f"Bearer {ADDED}"),
    ],
)
def test_a_providers_key_is_checked_where_the_provider_is(clis, monkeypatch, box, provider, path, header, value):
    known = next(p for p in models.KEY_PROVIDERS if p.name == provider)
    base = f"http://127.0.0.1:{box.port}" + ("" if provider in ("anthropic", "google") else "/v1")
    monkeypatch.setitem(own_keys.OWN_API, known.variable.removesuffix("_API_KEY"), base)
    give(monkeypatch, **{known.variable: ADDED})
    assert check(provider) == (True, f"{known.title} takes the key.")
    [(asked, headers)] = box.asked
    assert asked == path and headers[header] == value


def test_a_check_asks_no_one_when_it_cant_tell_who_that_is(clis, monkeypatch, box):
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    monkeypatch.setenv("OPENAI_BASE_URL", box.url)
    assert check("openai")[0] is False and check("anthropic") == (False, "ANTHROPIC_API_KEY isn't set.")
    assert check("nonsense")[0] is False and check("openai-api/nowhere/m")[0] is False
    assert box.asked == []
