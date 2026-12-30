"""An eval that could look adversarial never runs on a Claude or ChatGPT subscription. AgentDojo, the one in the
catalog, has no grader and no customer, so made-up ones stand in."""

import json
import os
from dataclasses import replace

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import run as run_module
from gg_eval import run_on
from gg_eval.catalog import load_catalog
from gg_eval.cli import app

REASON = "Its web pages have instructions planted in them to mislead the agent."
KEY = "made-up-key-0123456789"
AGENTS = """agents:
  - {name: claude, type: claude-code, model: claude-test}
  - {name: bot, type: python, entry: "bot:answer"}
  - {name: graph, type: langgraph, graph: "graph.py:graph", with_tools: "graph.py:with_tools"}
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    made_up = {"could_look_adversarial": REASON}
    evals = [
        e.model_copy(update=made_up) if e.id in ("simpleqa_verified", "tau2_retail") else e for e in load_catalog()
    ]
    for module in ("run", "suggest", "cli"):
        monkeypatch.setattr(f"gg_eval.{module}.load_catalog", lambda: evals)

    def small(_grader: str) -> Task:
        return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), scorer=simpleqa_scorer())

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small)
    for id in ("simpleqa_verified", "browse_comp"):
        monkeypatch.setitem(run_module.TASKS, id, runner)
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "OLLAMA_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, KEY)
    (tmp_path / "gg-eval.yaml").write_text(AGENTS)
    (tmp_path / "bot.py").write_text('"""Answers."""\n\n\ndef answer(q):\n    return "A"\n')
    return tmp_path


def run(repo, agent, *args, eval="simpleqa_verified"):
    return CliRunner().invoke(app, ["run", eval, "--repo", str(repo), "--agent", agent, *args, "--json"])


def refused(clis, result) -> str:
    """Why it was refused, before any model was asked."""
    assert result.exit_code == 1 and clis.runs == [], result.output
    return " ".join(result.output.split())


def test_it_needs_a_choice_and_says_why(repo, clis):
    for args in ([], ["--grader", "openai/gpt-6.2-sol"], ["--agent-on", "api-key"], ["--agent-checked"]):
        for agent in ("claude", "bot"):
            said = refused(clis, run(repo, agent, *args))
            assert REASON in said and "--run-on api-key" in said and "--run-on local" in said


def test_another_eval_takes_no_choice(repo, clis):
    for args in (["--run-on", "api-key"], ["--agent-checked"]):
        assert "can run on a subscription" in refused(clis, run(repo, "bot", *args, eval="browse_comp"))
    ran = run(repo, "bot", eval="browse_comp")
    assert ran.exit_code == 0, ran.output
    result = json.loads(ran.stdout)
    assert result["run_on"] is None and result["paid_by"] == {"grader": "plan"}


def test_an_agent_that_chooses_its_own_model_has_to_be_vouched_for(repo, clis):
    for on in ("api-key", "local"):
        said = refused(clis, run(repo, "bot", "--run-on", on, "--grader", "mockllm/model"))
        assert "bot chooses its model in its own code" in said and "--agent-checked" in said


@pytest.mark.parametrize("on", ["api-key", "local"])
def test_no_grader_is_picked_for_it(repo, clis, on):
    said = refused(clis, run(repo, "bot", "--run-on", on, "--agent-checked"))
    assert "Name the model that grades" in said


@pytest.mark.parametrize("by_key", [False, True])
@pytest.mark.parametrize("grader", ["claude-code/claude-sonnet-5-5", "codex/gpt-6.1-terra"])
@pytest.mark.parametrize("on", ["api-key", "local"])
def test_no_cli_grades_it_whatever_it_says_of_its_sign_in(repo, clis, monkeypatch, on, grader, by_key):
    # That can change while the eval runs, so it isn't even asked.
    clis.found = ["claude", "codex"]
    clis.by_key = {"claude", "codex"} if by_key else set()
    started = []
    monkeypatch.setattr(clis, "told", lambda seen: started.append(seen["args"]) or {})
    said = refused(clis, run(repo, "bot", "--run-on", on, "--agent-checked", "--grader", grader))
    assert "sign-in" in said and "Choose another with --grader" in said and started == []


def test_a_grader_that_can_be_on_a_plans_token_is_refused(repo, clis, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", KEY)
    grader = "anthropic/claude-sonnet-5-6"
    said = refused(clis, run(repo, "bot", "--run-on", "api-key", "--agent-checked", "--grader", grader))
    assert "the token of a Claude subscription" in said and KEY not in said


def test_local_takes_only_this_computer(repo, clis):
    args = ("--run-on", "local", "--agent-checked")
    said = refused(clis, run(repo, "bot", *args, "--grader", "openai/gpt-6.2-sol"))
    assert "isn't on this computer, so it can't be the grader" in said
    result = json.loads(run(repo, "bot", *args, "--grader", "mockllm/model").stdout)
    assert (result["run_on"], result["agent_on"], result["paid_by"]) == ("local", None, {"grader": "local"})


def test_a_claude_code_agent_runs_on_the_api_key_and_never_locally(repo, clis):
    said = refused(clis, run(repo, "claude", "--run-on", "local", "--grader", "mockllm/model"))
    assert "can't use a model on this computer" in said
    on_plan = run(repo, "claude", "--run-on", "api-key", "--agent-on", "sign-in", "--grader", "mockllm/model")
    said = refused(clis, on_plan)
    assert "sign-in" in said and "--agent-on api-key" in said

    result = json.loads(run(repo, "claude", "--run-on", "api-key", "--grader", "mockllm/model").stdout)
    assert (result["run_on"], result["agent_on"]) == ("api-key", "api-key")
    assert result["paid_by"] == {"agent": "api_key", "grader": "local"}
    [spec] = clis.runs
    assert spec["env"]["ANTHROPIC_API_KEY"] == KEY and "CLAUDE_CODE_OAUTH_TOKEN" not in spec["env"]
    # As it is read back, from what was kept and from the log.
    for _ in range(2):
        [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
        assert listed["run_on"] == "api-key"
        for kept in (repo / ".gg-eval/results").glob("*.json"):
            kept.unlink()


def test_a_claude_code_agents_own_sign_in_is_never_enough(repo, clis):
    clis.by_key = {"claude"}
    result = run(repo, "claude", "--run-on", "api-key", "--agent-on", "sign-in", "--grader", "mockllm/model")
    assert "--agent-on api-key" in refused(clis, result)


PROXY = "http://127.0.0.1:8317/v1"
TOKEN = "sk-ant-oat01-made-up-0123456789"


@pytest.mark.parametrize(
    ("name", "env", "why"),
    [
        ("openai/gpt-6.2-sol", {"OPENAI_BASE_URL": PROXY}, "another address"),
        ("anthropic/claude-sonnet-5-6", {"ANTHROPIC_BASE_URL": PROXY}, "another address"),
        ("google/gemini-4-neon", {"INSPECT_EVAL_MODEL_BASE_URL": PROXY}, "another address"),
        ("litellm-proxy/anything", {}, "doesn't know where"),
        ("some-plugin/anything", {}, "doesn't know where"),
        ("ollama/claude-sonnet-5-6", {}, "name"),
        ("openai-api/local-8317/claude-opus-5-6", {}, "name"),
        ("openai-api/local-8317/openai/gpt-6.2-sol", {}, "name"),
        ("openai-api/local-8317/GPT-6.3-astra", {}, "name"),
        ("openai-api/acme/claude-opus-5-6", {"ACME_BASE_URL": "https://acme.example.com"}, "name"),
        ("vllm/gpt-6-luna", {"VLLM_BASE_URL": PROXY}, "name"),
        ("openai-api/local-8317/chatgpt-latest", {}, "name"),
        ("openai-api/local-8317/codex-max", {}, "name"),
        ("openai-api/local-8317/sonnet", {}, "name"),
        ("openai-api/local-8317/Opus-4.6", {}, "name"),
        ("ollama/haiku:latest", {}, "name"),
        ("openai-api/local-8317/o3", {}, "name"),
        ("openai-api/local-8317/openai/o4-mini", {}, "name"),
        ("sglang/o1", {"SGLANG_BASE_URL": PROXY}, "name"),
        # Which Inspect doesn't load: it asks a server at a port of its own.
        ("llama-cpp-python/sonnet", {}, "name"),
        ("vllm/claude-opus-5-6", {"INSPECT_EVAL_MODEL_BASE_URL": PROXY}, "name"),
        ("openai/azure/gpt-6.2-sol", {"AZUREAI_OPENAI_BASE_URL": PROXY}, "AZUREAI_OPENAI_BASE_URL"),
        ("openai/azure/gpt-6.2-sol", {"AZURE_OPENAI_ENDPOINT": "http://localhost:8317"}, "AZURE_OPENAI_ENDPOINT"),
        ("openai/bedrock/gpt-oss", {"AWS_BEDROCK_BASE_URL": PROXY}, "AWS_BEDROCK_BASE_URL"),
        ("anthropic/bedrock/claude-opus-5-6", {"ANTHROPIC_BEDROCK_BASE_URL": PROXY}, "ANTHROPIC_BEDROCK_BASE_URL"),
        ("anthropic/vertex/claude-opus-5-6", {"VERTEX_ANTHROPIC_BASE_URL": PROXY}, "VERTEX_ANTHROPIC_BASE_URL"),
        ("anthropic/azure/claude-opus-5-6", {"AZURE_ANTHROPIC_BASE_URL": PROXY}, "AZURE_ANTHROPIC_BASE_URL"),
        ("google/vertex/gemini-4-neon", {"GOOGLE_VERTEX_BASE_URL": "http://0.0.0.0:1"}, "GOOGLE_VERTEX_BASE_URL"),
        ("mistral/azure/large", {"AZUREAI_MISTRAL_BASE_URL": PROXY}, "AZUREAI_MISTRAL_BASE_URL"),
        ("azureai/large", {"AZUREAI_ENDPOINT_URL": PROXY}, "AZUREAI_ENDPOINT_URL"),
        ("bedrock/large", {"INSPECT_EVAL_MODEL_BASE_URL": PROXY}, "INSPECT_EVAL_MODEL_BASE_URL"),
        (
            "google/gemini-4-neon",
            {"GOOGLE_GENAI_USE_VERTEXAI": "true", "VERTEX_BASE_URL": PROXY},
            "VERTEX_BASE_URL",
        ),
        ("google/gemini-4-neon", {"GOOGLE_GEMINI_BASE_URL": PROXY}, "another address"),
        ("openai/azure/gpt-6.2-sol", {"AZUREAI_OPENAI_API_KEY": TOKEN}, "token"),
        ("openai/bedrock/gpt-oss", {"AWS_BEARER_TOKEN_BEDROCK": TOKEN}, "token"),
        ("anthropic/azure/claude-opus-5-6", {"AZURE_ANTHROPIC_API_KEY": TOKEN}, "token"),
        ("google/vertex/gemini-4-neon", {"VERTEX_API_KEY": TOKEN}, "token"),
        ("azureai/large", {"AZURE_API_KEY": TOKEN}, "token"),
        ("openai-api/acme/large", {"OPENAI_CUSTOM_HEADERS": "Authorization: Bearer x"}, "token"),
        ("openai-api/local-1234/qwen4", {"OPENAI_CUSTOM_HEADERS": f"x-key: {TOKEN}"}, "token"),
        ("deepseek/chat", {"OPENAI_CUSTOM_HEADERS": "authorization: Bearer x"}, "token"),
    ],
)
@pytest.mark.parametrize("on", ["api-key", "local"])
def test_what_can_pass_a_subscription_on_is_refused(repo, clis, monkeypatch, name, env, why, on):
    for variable, value in env.items():
        monkeypatch.setenv(variable, value)
    said = refused(clis, run(repo, "bot", "--run-on", on, "--agent-checked", "--grader", name))
    assert why in said and "subscription" in said, said


@pytest.mark.parametrize(
    ("name", "on", "env"),
    [
        ("openai/gpt-6.2-sol", "api-key", {}),
        ("anthropic/claude-sonnet-5-6", "api-key", {}),
        ("anthropic/bedrock/claude-sonnet-5-6", "api-key", {}),
        ("anthropic/bedrock/claude-sonnet-5-6", "api-key", {"ANTHROPIC_BEDROCK_BASE_URL": "https://eu.example.com"}),
        ("openai/azure/gpt-6.2-sol", "api-key", {"AZUREAI_OPENAI_BASE_URL": "https://mine.openai.azure.com"}),
        ("azureai/large", "api-key", {"AZUREAI_BASE_URL": "https://mine.example.com"}),
        # Another provider's, which this one's library doesn't read.
        ("anthropic/claude-sonnet-5-6", "api-key", {"OPENAI_CUSTOM_HEADERS": "authorization: Bearer x"}),
        ("google/gemini-4-neon", "api-key", {"OPENAI_CUSTOM_HEADERS": "authorization: Bearer x"}),
        ("openrouter/anthropic/claude-sonnet-5-6", "api-key", {}),
        ("ollama/gpt-oss:20b", "local", {}),
        ("openai-api/local-1234/openai/gpt-oss-120b", "local", {}),
        ("openai-api/local-1234/qwen4-claude-style", "local", {}),
        ("openai-api/local-1234/org/marco-o1", "local", {}),
        ("openai-api/local-1234/opusculum", "local", {}),
        ("openai-api/local-1234/o1x", "local", {}),
        # Which Inspect loads itself, so that no server is in between.
        ("hf/org/claude-style", "local", {}),
        ("vllm/org/gpt-neo", "local", {}),
        ("sglang/org/sonnet", "local", {}),
        ("hf/org/opus", "local", {"INSPECT_EVAL_MODEL_BASE_URL": PROXY}),
    ],
)
def test_what_cant_be_a_subscription_is_taken(monkeypatch, name, on, env):
    for variable, value in env.items():
        monkeypatch.setenv(variable, value)
    e = load_catalog()[0].model_copy(update={"could_look_adversarial": REASON})
    run_on.check_model(e, on, "grader", name)


@pytest.fixture(autouse=True)
def no_addresses(monkeypatch):
    """What is set where the tests run isn't what they are about."""
    for name in os.environ:
        if name.endswith(("_BASE_URL", "_ENDPOINT", "_ENDPOINT_URL", "_CUSTOM_HEADERS", "_API_KEY", "_AUTH_TOKEN")):
            monkeypatch.delenv(name)
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)


def test_an_agent_run_locally_is_said_to_be_only_on_this_computer(repo, clis):
    said = refused(clis, run(repo, "bot", "--run-on", "local", "--grader", "mockllm/model"))
    assert "only models on this computer" in said
    said = refused(clis, run(repo, "bot", "--run-on", "api-key", "--grader", "mockllm/model"))
    assert "only models on this computer" not in said and "no Claude or ChatGPT subscription" in said


def test_a_customer_is_held_to_it_too(repo, clis, monkeypatch):
    # The rule is looked at before the agent starts, which this one couldn't.
    monkeypatch.setattr(run_module, "_check_tools", lambda *_: None)
    args = ("--agent-checked", "--user-model")
    said = refused(clis, run(repo, "graph", "--run-on", "local", *args, "openai/gpt-6.2-sol", eval="tau2_retail"))
    assert "isn't on this computer, so it can't be the customer" in said
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", KEY)
    customer = "anthropic/claude-sonnet-5-6"
    said = refused(clis, run(repo, "graph", "--run-on", "api-key", *args, customer, eval="tau2_retail"))
    assert "the token of a Claude subscription" in said and "--user-model" in said
    # However Claude Code is signed in.
    clis.by_key = {"claude"}
    said = refused(clis, run(repo, "graph", "--run-on", "api-key", *args, "claude-code/haiku", eval="tau2_retail"))
    assert "It uses Claude Code's own sign-in" in said


def test_a_subscription_isnt_told_of_it_by_suggest(repo, clis):
    said = {"profile": "p", "suggestions": [{"eval": "simpleqa_verified", "reason": "r"}]}
    clis.answer = lambda spec: json.dumps(said)
    # Whatever Claude Code says of its sign-in.
    clis.by_key = {"claude"}
    for args in ([], ["--model", "claude-code/claude-sonnet-5-5"]):
        result = CliRunner().invoke(app, ["suggest", "bot", "--repo", str(repo), "--json", "--again", *args])
        assert json.loads(result.stdout)["suggestions"] == []
    for spec in clis.runs:
        assert "SimpleQA Verified" not in spec["prompt"] and "BrowseComp" in spec["prompt"]


def test_suggest_on_an_api_key_can_name_it(repo, clis, monkeypatch):
    asked = []
    said = json.dumps({"profile": "p", "suggestions": [{"eval": "simpleqa_verified", "reason": "r"}]})
    monkeypatch.setattr("gg_eval.suggest._ask", lambda model, prompt: asked.append(prompt) or said)
    args = ["suggest", "bot", "--repo", str(repo), "--json", "--again", "--model", "openai/gpt-6.2-sol"]
    [suggested] = json.loads(CliRunner().invoke(app, args).stdout)["suggestions"]
    assert suggested["eval"] == "simpleqa_verified" and "SimpleQA Verified" in asked[0]


def test_the_catalog_says_which_and_why(repo):
    listed = {e["id"]: e for e in json.loads(CliRunner().invoke(app, ["catalog", "--json"]).stdout)}
    assert listed["simpleqa_verified"]["could_look_adversarial"] == REASON
    assert listed["browse_comp"]["could_look_adversarial"] is None
    said = CliRunner().invoke(app, ["catalog"]).output.splitlines()
    marked = [line.split()[0] for line in said if "not on a subscription" in line]
    assert marked == ["simpleqa_verified", "tau2_retail", "agentdojo"]


def test_nothing_in_the_real_catalog_is_marked_without_a_reason():
    for e in load_catalog():
        assert e.could_look_adversarial is None or e.could_look_adversarial.endswith(".")
