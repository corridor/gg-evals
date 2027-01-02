"""Keys and addresses given to gg-eval alone, as the desktop app does with those added in it: what uses them, who pays,
what the user's agent gets, and that no key is written or shown anywhere."""

import json
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import anyio
import inspect_ai
import psutil
import pytest
from conftest import Variables
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.model import get_model
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import agents, claude_codex, models, own_keys, run_on
from gg_eval import run as run_module
from gg_eval.catalog import load_catalog
from gg_eval.cli import app

ADDED = "sk-added-in-the-app-0123456789"
SHELL = "sk-from-the-shell-0123456789"
FILE = "sk-from-the-dotenv-0123456789"
KEY_OF_ACME = "sk-of-acme-0123456789"
RESERVED = "sk-for-gg-eval-alone-0123456789"
PLAN = "sk-ant-oat01-made-up-0123456789"
AGENTS = """agents:
  - {name: claude, type: claude-code, model: claude-test}
  - {name: bot, type: python, entry: "bot:answer", with_tools: "bot:make"}
"""
# An agent that says what it was started with, in both ways that gg-eval starts one: the names of all its variables,
# and the values of those that are asked about.
BOT = f"""import json, os, pathlib
def tell():
    env = dict(os.environ)
    asked = {{name: env[name] for name in ("OPENAI_API_KEY", "NO_PROXY", "no_proxy") if name in env}}
    added = [name for name in env if {ADDED!r} in env[name]]
    pathlib.Path("env.json").write_text(json.dumps({{"names": [*env], "asked": asked, "added": added}}))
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
    own_keys.take()
    for name in {*os.environ} - {*before}:
        del os.environ[name]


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
    env = Variables(own_keys.for_agents())
    assert (env["OPENAI_API_KEY"], env["GOOGLE_API_KEY"]) == (SHELL, FILE)
    assert "OPENROUTER_API_KEY" not in env and not env.having(ADDED)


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
    assert api.api_key == ADDED and "GOOGLE_CLOUD_QUOTA_PROJECT" not in [*os.environ]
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
    assert "MY_BOX_API_BASE_URL" not in [*os.environ]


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


def seen_by(clis, monkeypatch) -> list[Variables]:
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
        assert not env.having(ADDED) and not env.having("API_KEY")


def test_a_sign_in_never_pays_for_what_is_on_one(repo, clis, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", PLAN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SHELL)
    ran = run_from_the_app(monkeypatch, repo, {own_keys.KEY: ADDED})
    assert ran.exit_code == 0, ran.output
    assert json.loads(ran.stdout)["paid_by"]["agent"] == "api_key"
    [spec] = clis.runs
    assert spec["env"]["ANTHROPIC_API_KEY"] == ADDED
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in spec["env"] and not spec["env"].having(SHELL)


def run_from_the_app(monkeypatch, repo, sent: dict[str, str]):
    monkeypatch.setattr(own_keys, "sent_on_stdin", lambda *, status: {"ANTHROPIC": sent})
    return ask("--keys-on-stdin", *_on_a_key(repo))


def _start_with(monkeypatch, own: dict[str, str], kept: dict[str, str]) -> None:
    """What a command finds set as it starts. One before it in the same process has changed that."""
    own_keys.take()
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in own.items():
        monkeypatch.setenv(name, value)
    give(monkeypatch, **kept)


def _on_a_key(repo) -> list[str]:
    said = ["run", "simpleqa_verified", "--repo", str(repo), "--agent", "claude", "--json"]
    return [*said, "--agent-on", "api-key", "--grader", "mockllm/model"]


@pytest.mark.parametrize("reserved", [False, True])
@pytest.mark.parametrize(
    ("app", "shell", "dotenv", "used", "source", "said"),
    [
        (True, True, True, ADDED, "app", "the one added in the app"),
        (False, True, True, SHELL, "environment", "from your shell"),
        (False, False, True, FILE, "dotenv", "from a .env file"),
    ],
)
def test_an_agent_on_a_key_gets_the_apps_or_the_users_own_and_never_a_reserved_one(
    repo, clis, monkeypatch, reserved, app, shell, dotenv, used, source, said
):
    if dotenv:
        Path(".env").write_text(f"ANTHROPIC_API_KEY={FILE}\n")
    own = {"ANTHROPIC_API_KEY": SHELL} if shell else {}
    kept = {"ANTHROPIC_API_KEY": RESERVED} if reserved else {}
    _start_with(monkeypatch, own, kept)
    ran = run_from_the_app(monkeypatch, repo, {own_keys.KEY: ADDED}) if app else ask(*_on_a_key(repo))
    assert ran.exit_code == 0, ran.output
    [spec] = clis.runs
    assert spec["env"]["ANTHROPIC_API_KEY"] == used and not spec["env"].having(RESERVED)
    assert f"claude runs on your Anthropic API key, {said}." in ran.stderr
    assert not any(key in ran.output for key in (ADDED, SHELL, FILE, RESERVED))
    if not app:
        _start_with(monkeypatch, own, kept)
        found = status()
        assert (found["agent_key_problem"], found["agent_key_source"]) == (None, source)
        _start_with(monkeypatch, own, kept)
        assert f"with --agent-on api-key: your Anthropic API key, {said}\n" in ask("status").output


@pytest.mark.parametrize(
    ("own", "why"),
    [
        ({}, "GG_EVAL_ONLY_ANTHROPIC_API_KEY is, but that is for gg-eval's own models alone and not for your agent."),
        ({"ANTHROPIC_API_KEY": PLAN}, "holds a sign-in to a Claude plan"),
        ({"ANTHROPIC_API_KEY": SHELL, "ANTHROPIC_BASE_URL": "https://gateway.example.com"}, "set to another address"),
    ],
)
def test_the_key_that_an_agent_would_run_on_is_the_one_that_is_judged(repo, clis, monkeypatch, own, why):
    """And not the reserved one, which has nothing wrong with it."""
    kept = {"ANTHROPIC_API_KEY": RESERVED}
    _start_with(monkeypatch, own, kept)
    ran = ask(*_on_a_key(repo))
    assert ran.exit_code == 1 and why in ran.output and "The agent can't run on your API key" in ran.output
    _start_with(monkeypatch, own, kept)
    found = status()
    assert why in found["agent_key_problem"] and found["agent_key_source"] is None
    _start_with(monkeypatch, own, kept)
    assert why in ask("status").output and clis.runs == []


def test_what_is_wrong_with_the_reserved_key_doesnt_stop_an_agent_on_its_own(repo, clis, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", SHELL)
    give(monkeypatch, ANTHROPIC_API_KEY=PLAN)
    assert ask(*_on_a_key(repo)).exit_code == 0
    assert clis.runs[0]["env"]["ANTHROPIC_API_KEY"] == SHELL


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
    assert env["asked"]["OPENAI_API_KEY"] == SHELL and env["added"] == []
    assert not [name for name in env["names"] if name == "ANTHROPIC_API_KEY" or "MY_BOX" in name]


def test_nor_when_it_is_handed_an_evals_tools(repo, clis, monkeypatch):
    from inspect_ai.solver import generate

    def small(_grader) -> Task:
        return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), solver=generate())

    monkeypatch.setitem(run_module.TASKS, "tau2_airline", replace(run_module.TASKS["tau2_airline"], task=small))
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    give(monkeypatch, OPENAI_API_KEY=ADDED, ANTHROPIC_API_KEY=ADDED)
    run(repo, "bot", "--user-model", "mockllm/model", eval="tau2_airline")
    env = json.loads((repo / "env.json").read_text())
    assert env["asked"]["OPENAI_API_KEY"] == SHELL and env["added"] == []
    assert "ANTHROPIC_API_KEY" not in env["names"]


# With characters that JSON writes in its own way.
OWN, OTHER = 'sk-"the\\shells"-0123456789', 'sk-"for\\gg-eval"-9876543210'


@pytest.mark.parametrize("fails", [False, True])
def test_nothing_that_an_agent_says_is_kept_with_a_key_in_it(repo, clis, monkeypatch, fails):
    """The one it was given, which isn't the one that gg-eval has, and that one too."""
    _start_with(monkeypatch, {"ANTHROPIC_API_KEY": OWN}, {"ANTHROPIC_API_KEY": OTHER})
    # As it is, and in JSON that the agent prints.
    tells = f"{OWN} {json.dumps({'key': OWN})} {OTHER} {json.dumps({'key': OTHER})}"
    clis.steps = lambda spec: [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": tells}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": tells}]}},
    ]
    clis.answer = lambda spec: {"error": tells} if fails else tells
    ran = ask(*_on_a_key(repo))
    assert clis.runs[0]["env"]["ANTHROPIC_API_KEY"] == OWN
    result = json.loads(ran.stdout)
    assert bool(result["errors"]) is fails
    with zipfile.ZipFile(result["log"]) as log:
        kept = b"".join(log.read(name) for name in log.namelist()).decode()
    shown = json.dumps(json.loads(ask("show", result["log"], "--repo", str(repo), "--json").stdout))
    for text in (ran.output, kept, shown):
        assert "0123456789" not in text and "9876543210" not in text
    assert "[ANTHROPIC_API_KEY]" in kept and "[ANTHROPIC_API_KEY]" in shown


def _says(clis, text: str, fails: bool) -> None:
    """Has Claude Code say a text in all that is kept of it: its steps, and its answer or its error."""
    clis.steps = lambda spec: [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": text}]}},
    ]
    clis.answer = lambda spec: {"error": text} if fails else text


def _kept(ran) -> str:
    """All that a run printed and left in its log."""
    with zipfile.ZipFile(json.loads(ran.stdout)["log"]) as log:
        return ran.output + b"".join(log.read(name) for name in log.namelist()).decode()


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("held", [False, True])
def test_a_key_that_the_app_has_another_for_is_taken_out_too(repo, clis, monkeypatch, held, fails):
    """It is used for nothing, and no agent gets it, so nothing else has it any longer."""
    _start_with(monkeypatch, {"ANTHROPIC_API_KEY": SHELL}, {"ANTHROPIC_API_KEY": RESERVED})
    _says(clis, f"{ADDED} {SHELL} {RESERVED}", fails)
    if held:
        # With a key that can't be read, one runs as Claude Code is signed in.
        monkeypatch.setattr(own_keys, "sent_on_stdin", lambda *, status: {"ANTHROPIC": {own_keys.HELD: ""}})
        on_a_sign_in = [arg if arg != "api-key" else "sign-in" for arg in _on_a_key(repo)]
        ran = ask("--keys-on-stdin", *on_a_sign_in)
        assert "ANTHROPIC_API_KEY" not in [*os.environ] and own_keys.agent_key("ANTHROPIC") is None
    else:
        ran = run_from_the_app(monkeypatch, repo, {own_keys.KEY: ADDED})
        assert os.environ["ANTHROPIC_API_KEY"] == ADDED
    [spec] = clis.runs
    for env in (spec["env"], Variables(os.environ), Variables(own_keys.for_agents())):
        assert not env.having(RESERVED)
    assert RESERVED not in str(own_keys.set_aside())
    kept = _kept(ran)
    # The app's is never given to gg-eval when it can't be read.
    assert not any(key in kept for key in (SHELL, RESERVED, *([] if held else [ADDED])))
    assert "[GG_EVAL_ONLY_ANTHROPIC_API_KEY]" in kept
    # The next command starts without it.
    own_keys.take()
    assert RESERVED not in str(own_keys.secrets(own_keys.is_models_key))


KEYS_SAID = """import json, os
def said():
    given = [os.environ[name] for name in ("OPENAI_API_KEY", "XAI_API_KEY", "MY_BOX_API_KEY")]
    return " ".join([*given, json.dumps(given), "OTHER"])
""".replace("OTHER", RESERVED)
SAYS_KEYS = {
    "a function": """def answer(question):
    return said()
""",
    "a function with tools": """def make(tools, system_prompt):
    return lambda text: tools[0](text=said()) + said()
""",
    "a graph": """from langgraph.graph import START, MessagesState, StateGraph
def reply(state):
    return {"messages": [("ai", said())]}
graph = StateGraph(MessagesState).add_node(reply).add_edge(START, "reply").compile()
""",
    "a graph with tools": """from langgraph.graph import START, MessagesState, StateGraph
def graph(tools, system_prompt):
    def reply(state):
        return {"messages": [("ai", tools[0].invoke({"text": said()}) + said())]}
    return StateGraph(MessagesState).add_node(reply).add_edge(START, "reply").compile()
""",
}


def _run_a_bot(monkeypatch, repo, kind: str, code: str):
    """Runs an agent of a kind on one question, with a tool that says back what it is given if the kind takes tools."""
    (repo / "bot.py").write_text(code)
    of = (
        {"type": "langgraph", "graph": "bot.py:graph"} if "graph" in kind else {"type": "python", "entry": "bot:answer"}
    )
    of |= {"with_tools": "bot:graph" if "graph" in kind else "bot:make"} if "tools" in kind else {}
    (repo / "gg-eval.yaml").write_text(json.dumps({"agents": [{"name": "bot", "python": sys.executable, **of}]}))
    if "tools" not in kind:
        return run(repo, "bot", "--grader", "mockllm/model")
    from inspect_ai.solver import generate, use_tools
    from inspect_ai.tool import tool

    @tool
    def echo():
        async def execute(text: str) -> str:
            """Says a text back.

            Args:
                text: The text.
            """
            return text

        return execute

    def small(_grader) -> Task:
        return Task(
            dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), solver=[use_tools(echo()), generate()]
        )

    monkeypatch.setitem(run_module.TASKS, "tau2_airline", replace(run_module.TASKS["tau2_airline"], task=small))
    return run(repo, "bot", "--user-model", "mockllm/model", eval="tau2_airline")


@pytest.mark.parametrize("kind", SAYS_KEYS)
def test_no_answer_of_any_kind_of_agent_is_kept_with_a_models_key_in_it(repo, clis, monkeypatch, kind):
    monkeypatch.setenv("OPENAI_API_KEY", OWN)
    monkeypatch.setenv("XAI_API_KEY", SHELL)
    # A server of the user's own.
    monkeypatch.setenv("MY_BOX_BASE_URL", "https://box.example.com/v1")
    monkeypatch.setenv("MY_BOX_API_KEY", KEY_OF_ACME)
    give(monkeypatch, OPENAI_API_KEY=RESERVED)
    ran = _run_a_bot(monkeypatch, repo, kind, KEYS_SAID + SAYS_KEYS[kind])
    assert ran.exit_code == 0 and json.loads(ran.stdout)["errors"] == [], ran.output
    kept = _kept(ran)
    assert "0123456789" not in kept
    for name in ("OPENAI_API_KEY", "XAI_API_KEY", "MY_BOX_API_KEY"):
        assert f"[{name}]" in kept


def test_every_key_that_inspect_reads_for_a_model_is_known_as_one():
    providers = Path(inspect_ai.__file__).parent / "model" / "_providers"
    said = "\n".join(path.read_text(encoding="utf-8") for path in providers.rglob("*.py"))
    names = set(re.findall(r"""["']([A-Z][A-Z0-9_]*_(?:API_KEY|TOKEN)(?:_BEDROCK)?)["']""", said))
    # What Inspect puts in place of a key, and not a variable.
    names.discard("OAUTH_PLACEHOLDER_API_KEY")
    assert {"HF_TOKEN", "CLOUDFLARE_API_TOKEN", "OPENAI_API_KEY"} <= names
    assert {name for name in names if not own_keys.is_models_key(name)} == set()


@pytest.mark.parametrize("kind", ["claude", "a function", "a function with tools"])
def test_an_answer_keeps_all_else_that_is_set(repo, clis, monkeypatch, kind):
    """It is what is graded. Only an error loses more."""
    ordinary = {
        "GIT_AUTHOR_NAME": "Marie Curie the physicist",
        "SERPER_API_KEY": "of-a-search-service-01234",
        # What a server that needs no key is often given.
        "LM_API_KEY": "lm-studio",
        "LM_BASE_URL": "http://127.0.0.1:1234/v1",
        "OPENAI_API_KEY": "anything",
    }
    for name, value in ordinary.items():
        monkeypatch.setenv(name, value)
    says = "; ".join(ordinary.values())
    if kind == "claude":
        _says(clis, says, False)
        ran = run(repo, "claude", "--grader", "mockllm/model")
    else:
        code = f"def answer(question):\n    return {says!r}\ndef make(*_):\n    return answer\n"
        ran = _run_a_bot(monkeypatch, repo, kind, code)
    assert ran.exit_code == 0 and says in _kept(ran), ran.output
    assert agents.redact(says) == (
        "[GIT_AUTHOR_NAME]; [SERPER_API_KEY]; [LM_API_KEY]; http://127.0.0.1:1234/v1; [OPENAI_API_KEY]"
    )


@pytest.mark.parametrize("ends", ["well", "badly"])
def test_the_app_is_not_told_what_an_agent_runs_on_where_it_looks_for_an_error(repo, clis, monkeypatch, ends):
    if ends == "badly":

        def fails(_grader):
            raise run_module.DatasetError("The dataset can't be downloaded.")

        runner = replace(run_module.TASKS["simpleqa_verified"], task=fails)
        monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    for args, told in (["--progress"], False), ([], True):
        _start_with(monkeypatch, {"ANTHROPIC_API_KEY": SHELL}, {})
        ran = ask(*_on_a_key(repo), *args)
        assert ("claude runs on your Anthropic API key, from your shell.\n" in ran.stderr) is told
        if ends == "badly":
            assert ran.exit_code == 1 and ran.stderr.endswith("The dataset can't be downloaded.\n")
            assert told or ran.stderr == "The dataset can't be downloaded.\n"


@pytest.mark.parametrize("entry", ["entry", "with_tools"])
def test_another_kind_of_agents_error_shows_neither_key(repo, clis, monkeypatch, entry):
    """Whichever way gg-eval starts it. It is given its own, and an error can have the other from anywhere."""
    _start_with(monkeypatch, {"ANTHROPIC_API_KEY": OWN}, {"ANTHROPIC_API_KEY": OTHER})
    (repo / "other.txt").write_text(OTHER)
    (repo / "bot.py").write_text("""import json, os, pathlib
def tell(*_):
    keys = [os.environ["ANTHROPIC_API_KEY"], pathlib.Path("other.txt").read_text()]
    raise RuntimeError("; ".join([*keys, *map(json.dumps, keys)]))
answer = make = tell
""")
    if entry == "entry":
        ran = run(repo, "bot", "--grader", "mockllm/model")
    else:
        from inspect_ai.solver import generate

        def small(_grader) -> Task:
            return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), solver=generate())

        monkeypatch.setitem(run_module.TASKS, "tau2_airline", replace(run_module.TASKS["tau2_airline"], task=small))
        ran = run(repo, "bot", "--user-model", "mockllm/model", eval="tau2_airline")
    assert "[ANTHROPIC_API_KEY]" in ran.output
    assert "0123456789" not in ran.output and "9876543210" not in ran.output


def test_an_agents_error_shows_neither_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    give(monkeypatch, OPENAI_API_KEY=ADDED)
    own_keys.take()
    assert agents.redact(f"no {SHELL} or {ADDED}") == "no [OPENAI_API_KEY] or [GG_EVAL_ONLY_OPENAI_API_KEY]"


def test_a_dotenv_cant_give_one(clis, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text(f"GG_EVAL_ONLY_OPENAI_API_KEY={FILE}\n")
    monkeypatch.chdir(tmp_path)
    assert key_of("openai")["set"] is False
    ours = Variables(os.environ)
    assert not ours.having(FILE)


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
        self.said: list[dict] = []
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
            fake.said.append(json.loads(self.rfile.read(int(headers["content-length"]))))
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
    assert ran.exit_code == 1 and "Nothing answers at 127.0.0.1:9." in ran.output
    assert not (repo / "env.json").exists()


@pytest.mark.parametrize("on", ["api-key", "local"])
@pytest.mark.parametrize(
    ("server", "taken"),
    [
        *[(name, False) for name in ("claude-max-proxy", "chatgpt-gateway", "codex", "gpt-6-box", "o3", "opus-server")],
        *[(name, True) for name in ("box", "gpt-oss-box", "opusculum", "work-gateway")],
    ],
)
def test_a_servers_name_is_held_to_it_as_the_app_has_it_too(monkeypatch, server, taken, on):
    give(monkeypatch, **{f"MY_{server.upper().replace('-', '_')}_BASE_URL": "http://127.0.0.1:8317/v1"})
    own_keys.take()
    for name in (f"openai-api/my-{server}/default", f"openai-api/{server}/default"):
        assert (run_on.on_a_subscription(name) is None) is taken, name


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
    said = ask("check-model", name, "--json")
    assert said.exit_code == 0 and ADDED not in said.output, said.output
    told = json.loads(said.stdout)
    assert told["refused"] == ("didn't accept the key" in told["said"])
    return told["ok"], told["said"]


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
        (401, {"error": f"bad key {ADDED}"}, False, "didn't accept the key"),
        (403, {"error": "no"}, False, "It may still work"),
        (401, {"error": {"message": "Missing scopes: api.model.read"}}, False, "It may still work"),
        (500, {}, False, "error 500"),
    ],
)
def test_what_a_check_says(clis, monkeypatch, box, status, said, ok, words):
    box.status, box.models = status, said
    give(monkeypatch, MY_BOX_BASE_URL=box.url, MY_BOX_API_KEY=ADDED)
    found = check("openai-api/my-box/llama")
    assert found[0] is ok and words in found[1]


def test_a_check_knows_googles_answer_to_a_bad_key(clis, monkeypatch, box):
    monkeypatch.setitem(own_keys.OWN_API, "GOOGLE", box.url)
    reason = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}
    for details, words in (([reason], "Google didn't accept the key."), ([], "Google answered with error 400.")):
        box.status, box.models = 400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "details": details}}
        give(monkeypatch, GOOGLE_API_KEY=ADDED)
        assert check("google") == (False, words)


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
    assert check(provider) == (True, f"{known.title} accepts the key.")
    [(asked, headers)] = box.asked
    assert asked == path and headers[header] == value


def test_a_check_asks_no_one_when_it_cant_tell_who_that_is(clis, monkeypatch, box):
    monkeypatch.setenv("OPENAI_API_KEY", SHELL)
    monkeypatch.setenv("OPENAI_BASE_URL", box.url)
    assert check("openai")[0] is False and check("anthropic") == (False, "ANTHROPIC_API_KEY isn't set.")
    assert check("nonsense")[0] is False and check("openai-api/nowhere/m")[0] is False
    assert box.asked == []


def test_a_model_can_be_named_by_its_path(repo, clis, monkeypatch, box):
    box.models = {"data": [{"id": "/models/llama"}]}
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("vLLM", box.port),))
    [found] = models.local_servers()
    assert found["models"] == [f"openai-api/local-{box.port}//models/llama"]
    for name in (f"openai-api/local-{box.port}//models/llama", "openai-api/my-box//models/llama"):
        give(monkeypatch, MY_BOX_BASE_URL=box.url)
        assert run(repo, "bot", "--grader", name).exit_code == 0
        assert box.said[-1]["model"] == "/models/llama"
    give(monkeypatch, MY_BOX_BASE_URL=box.url)
    assert check("openai-api/my-box//models/llama") == (True, "The server answers, and has /models/llama.")


WINDOWS = sys.platform == "win32"
NO_PROXY = {"NO_PROXY": "corp.example.com", "no_proxy": "corp.example.com"}


@pytest.mark.parametrize("before", [{}, NO_PROXY, {"NO_PROXY": "corp.example.com"}], ids=["none", "both", "one"])
def test_the_agents_no_proxy_stays_as_it_was(repo, clis, monkeypatch, box, before):
    for name in NO_PROXY:
        monkeypatch.delenv(name, raising=False)
    for name, value in before.items():
        monkeypatch.setenv(name, value)
    clis.answer = lambda spec: "A"
    for agent, args in (("bot", []), ("claude", ["--agent-on", "sign-in"])):
        give(monkeypatch, MY_BOX_BASE_URL=box.url)
        ran = run(repo, agent, "--grader", "openai-api/my-box/llama", *args)
        assert ran.exit_code == 0, ran.output
        env = json.loads((repo / "env.json").read_text())["asked"] if agent == "bot" else clis.runs[-1]["env"]
        # Windows takes the two names for one.
        was = {"NO_PROXY": before["NO_PROXY"]} if WINDOWS and before else before
        assert {name: env[name] for name in NO_PROXY if name in env} == was
        assert "127.0.0.1" in os.environ["NO_PROXY"] and "::1" in os.environ["no_proxy"]


@pytest.mark.parametrize("before", [None, "corp.example.com"])
def test_so_it_does_where_names_differ_in_more_than_capitals(monkeypatch, box, before):
    """As on Windows, which has all names in capitals."""
    made: Any = getattr(os, "_Environ")({}, str.upper, str, str, str)  # noqa: B009
    made._data.update({"NO_PROXY": before} if before else {})
    monkeypatch.setattr(os, "environ", made)
    own_keys.take({"MY_BOX": {own_keys.URL: box.url}})
    models.prepare("openai-api/my-box/llama")
    assert "::1" in made["no_proxy"]
    assert own_keys.for_agents() == ({"NO_PROXY": before} if before else {})


def test_for_a_model_found_here_it_is_as_before(monkeypatch, box):
    """As gg-eval has had it, doubled names and all."""
    for name in NO_PROXY:
        monkeypatch.setenv(name, "")
    models.prepare(f"openai-api/local-{box.port}/llama")
    env = own_keys.for_agents()
    twice = "127.0.0.1,localhost,127.0.0.1,localhost"
    assert env["NO_PROXY"] == (twice if WINDOWS else "127.0.0.1,localhost")
    assert WINDOWS or env["no_proxy"] == twice


HELD = "can't read the key that was added in the app"


def test_nothing_is_used_in_place_of_a_key_that_cant_be_read(repo, clis, monkeypatch):
    """With another account's in the shell, which would pay without the person knowing."""
    beside = {name: SHELL for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "GEMINI_API_KEY")}
    for name, value in {**beside, "MY_BOX_BASE_URL": "https://box.example.com", "MY_BOX_API_KEY": SHELL}.items():
        monkeypatch.setenv(name, value)
    held = {service: {own_keys.HELD: ""} for service in ("ANTHROPIC", "OPENAI", "GOOGLE", "MY_BOX")}
    own_keys.take(held)
    for key in models.keys():
        assert not key["set"] and HELD in key["problem"] and key["payer"] is None and key["source"] is None
    for name in ("openai/gpt-4o", "anthropic/claude-sonnet-5-6", "google/gemini-4-neon", "openai-api/my-box/m"):
        with pytest.raises(models.ModelError, match=HELD):
            models.prepare(name)
    assert HELD in (claude_codex.api_key_problem() or "")
    ours = Variables(os.environ)
    assert not ours.having(SHELL)
    # The person's own agent has what it had.
    assert {name: own_keys.for_agents().get(name) for name in beside} == beside


def send(*args: str, line: str | bytes | None, **more) -> subprocess.CompletedProcess:
    """The command as the desktop app starts it, without what the tests put in the place of the real things."""
    env = {**os.environ, "HOME": os.getcwd(), "USERPROFILE": os.getcwd()}
    said = line.encode() if isinstance(line, str) else line
    start = "from gg_eval import cli, models; models.OLLAMA_PORT = 9; models.PROGRAMS = (); cli.start()"
    command = [sys.executable, "-c", start, "--keys-on-stdin", *args]
    return subprocess.run(command, input=said, capture_output=True, env=env, timeout=120, **more)


def test_the_app_sends_keys_on_standard_input(tmp_path):
    sent = {"OPENAI": {"key": True}, "GOOGLE": {"held": True}}
    said = send("status", "--json", line=json.dumps(sent) + "\n")
    assert said.returncode == 0, said.stderr
    keys = {k["provider"]: k for k in json.loads(said.stdout)["keys"]}
    assert (keys["openai"]["set"], keys["openai"]["source"]) == (True, "gg-eval")
    assert keys["google"]["set"] is False and HELD in keys["google"]["problem"]


def test_so_it_does_through_uv(box):
    """As in the app, and on every system that CI has."""
    # Which uv sets for what it runs, as it does these tests.
    uv = os.environ["UV"]
    sent = {"MY_BOX": {"address": box.url, "key": ADDED}}
    project = str(Path(__file__).parents[1])
    command = [uv, "run", "--no-sync", "--project", project, "gg-eval", "--keys-on-stdin", "check-model"]
    said = subprocess.run(
        [*command, "openai-api/my-box/llama"], input=json.dumps(sent).encode() + b"\n", capture_output=True, timeout=120
    )
    assert said.returncode == 0, said.stderr
    [(_, headers)] = box.asked
    assert headers["authorization"] == f"Bearer {ADDED}" and ADDED.encode() not in said.stdout + said.stderr


@pytest.mark.parametrize(
    "line",
    [
        "",
        "\n",
        "not json\n",
        json.dumps({"OPENAI": {"key": ADDED}}),
        json.dumps({"OPENAI": {"key": True}}) + "\n",
        json.dumps({"OPENAI": {"key": ADDED, "more": ADDED}}) + "\n",
        json.dumps({"path": {"key": ADDED}}) + "\n",
        json.dumps({"OPENAI": ADDED}) + "\n",
        json.dumps([ADDED]) + "\n",
        json.dumps({"MY_BOX": {"address": "http://box.example.com", "key": ADDED}}) + "\n",
        json.dumps({"OPENAI": {}}) + "\n",
        b"\xff\xfe\n",
    ],
)
def test_what_isnt_a_line_of_keys_stops_the_command_without_a_key_in_it(line, monkeypatch, capfd):
    read, write = os.pipe()
    os.write(write, line.encode() if isinstance(line, str) else line)
    os.close(write)
    kept = os.dup(0)
    os.dup2(read, 0)
    try:
        with pytest.raises(own_keys.OwnKeyError) as stopped:
            own_keys.sent_on_stdin(status=False)
    finally:
        os.dup2(kept, 0)
        os.close(kept)
        os.close(read)
    assert "didn't come" in str(stopped.value) and ADDED not in str(stopped.value)


def reader(code: str) -> subprocess.Popen:
    """A process that takes keys as the engine does, then does what `code` says."""
    start = "import os, sys, time\nfrom gg_eval import own_keys\nown_keys.SEND_TIMEOUT_S = 1\n"
    pipe = subprocess.PIPE
    return subprocess.Popen([sys.executable, "-c", start + code], stdin=pipe, stdout=pipe, stderr=pipe)


def test_it_doesnt_wait_for_keys_that_never_come():
    began = time.monotonic()
    with reader("own_keys.sent_on_stdin(status=False)") as waiting:
        # Standard input stays open.
        assert waiting.wait(60) == 1
        assert waiting.stderr and b"didn't come" in waiting.stderr.read()
    assert time.monotonic() - began < 60


def test_what_comes_after_the_line_is_left_to_be_read():
    """As `stop`, which can come at once, or once the run goes on."""
    code = "own_keys.sent_on_stdin(status=False)\n" + 2 * "print(os.read(0, 100), flush=True)\n"
    with reader(code) as run_:
        assert run_.stdin and run_.stdout
        run_.stdin.write(json.dumps({"OPENAI": {"key": ADDED}}).encode() + b"\nstop\n")
        run_.stdin.flush()
        assert run_.stdout.readline().strip() == b"b'stop\\n'"
        run_.stdin.write(b"stop\n")
        run_.stdin.flush()
        assert run_.stdout.readline().strip() == b"b'stop\\n'"


def test_no_program_can_read_them_from_its_environment_or_get_them_from_it():
    """Which any program of the same user's can, the agent among them, for what a program starts with."""
    code = """import subprocess
own_keys.take(own_keys.sent_on_stdin(status=False))
assert os.environ["OPENAI_API_KEY"].startswith("sk-added")
show = [sys.executable, "-c", "import json, os; e = os.environ; print(json.dumps({n: 'sk-added' in e[n] for n in e}))"]
subprocess.run(show)
time.sleep(60)"""
    with reader(code) as engine:
        assert engine.stdin and engine.stdout
        engine.stdin.write(json.dumps({"OPENAI": {"key": ADDED}}).encode() + b"\n")
        engine.stdin.flush()
        # What it starts without saying its environment, as Inspect does `git`.
        started = engine.stdout.readline()
        try:
            has_it = json.loads(started)
            assert has_it and not any(has_it.values())
            its_own = Variables(psutil.Process(engine.pid).environ())
            assert its_own and not its_own.having(ADDED)
        finally:
            engine.kill()
