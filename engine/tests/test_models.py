"""Which models are offered, who pays for each, and what a Claude Code agent runs on."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import anyio
import pytest
from inspect_ai.model import get_model
from typer.testing import CliRunner

from gg_eval import claude_codex, models
from gg_eval.cli import app

KEY = "made-up-key-0123456789"
VARIABLES = [variable for provider in models.KEY_PROVIDERS for variable in provider.variables]


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    names = (
        "ANTHROPIC_AUTH_TOKEN",
        "OLLAMA_BASE_URL",
        "VLLM_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "OPENAI_BASE_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",
    )
    for name in (*VARIABLES, *names, "NO_PROXY", "no_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    # Preparing a model sets some of them, which another test isn't to see.
    kept = dict(os.environ)
    yield
    for name in set(os.environ) - set(kept):
        del os.environ[name]
    os.environ.update(kept)


class Server:
    """Something that answers HTTP on this computer. `answers` has what it says by path: a document, or a redirect."""

    def __init__(self) -> None:
        self.answers: dict[str, object] = {}
        self.asked: list[str] = []
        self.port = 0


@pytest.fixture
def server():
    fake = Server()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            fake.asked.append(self.path)
            answer = fake.answers.get(self.path)
            if isinstance(answer, str):
                self.send_response(302)
                self.send_header("Location", answer)
                self.end_headers()
                return
            self.send_response(404 if answer is None else 200)
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        def do_POST(self):
            fake.asked.append(self.path)
            self.rfile.read(int(self.headers["content-length"]))
            choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "A"}}
            usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            said = {"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [choice]}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({**said, "usage": usage}).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        fake.port = http.server_address[1]
        threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True).start()
        yield fake
        http.shutdown()


@pytest.fixture
def ollama(server, monkeypatch):
    monkeypatch.setattr(models, "OLLAMA_PORT", server.port)
    server.answers["/api/tags"] = {
        "models": [
            {"name": "qwen4:8b"},
            {"name": "gemma4:latest"},
            {"name": "glm-6:cloud"},
            {"name": "mine:latest", "remote_host": "https://ollama.com:443", "remote_model": "glm-6"},
            {"name": "nomic-embed-text:latest"},
            {"name": "x; rm -rf"},
            {"name": 3},
        ]
    }
    return server


def status() -> dict:
    result = CliRunner().invoke(app, ["status", "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_status_says_which_keys_are_set_and_never_shows_one(clis, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", " ")
    said = status()
    assert [(k["provider"], k["variable"], k["set"]) for k in said["keys"]] == [
        ("openai", "OPENAI_API_KEY", True),
        ("anthropic", "ANTHROPIC_API_KEY", False),
        ("google", "GOOGLE_API_KEY", True),
    ]
    text = json.dumps(said) + CliRunner().invoke(app, ["status"]).output
    assert all(KEY[at : at + 6] not in text for at in range(len(KEY) - 6))


def test_the_suggested_models_are_ones_that_the_app_takes():
    for provider in models.KEY_PROVIDERS:
        for name in provider.models:
            assert name.startswith(f"{provider.name}/") and models.MODEL_NAME.fullmatch(name.partition("/")[2])


def test_a_sign_in_with_an_api_key_is_told_from_a_plan(clis):
    clis.found = ["claude", "codex"]
    assert {key: cli["billing"] for key, cli in status()["clis"].items()} == {"claude": "plan", "codex": "plan"}
    clis.by_key = {"claude", "codex"}
    said = CliRunner().invoke(app, ["status"]).output
    assert {key: cli["billing"] for key, cli in status()["clis"].items()} == {"claude": "api_key", "codex": "api_key"}
    assert said.count("signed in with an API key") == 2 and "sk-ma" not in said


@pytest.mark.parametrize("said", ["Logged in using an API key - sk-ma***e-up", "Logged in using something new"])
def test_codexs_other_words_for_its_sign_in(clis, monkeypatch, said):
    clis.found = ["codex"]
    told = clis.told
    monkeypatch.setattr(
        clis, "told", lambda seen: {"stderr": said} if seen["args"] == ["login", "status"] else told(seen)
    )
    codex = status()["clis"]["codex"]
    assert codex["signed_in"] is True and codex["billing"] == ("api_key" if "API key" in said else None)
    # One that can't be told counts as a plan.
    assert models.payer("codex/gpt-6.1-terra") == ("api_key" if "API key" in said else "plan")


def test_ollamas_models_on_this_computer_are_found_and_its_cloud_ones_left_out(ollama, clis):
    [found] = status()["local"]
    assert found == {
        "name": "Ollama",
        "address": f"127.0.0.1:{ollama.port}",
        "models": ["ollama/qwen4:8b", "ollama/gemma4:latest"],
        "problem": None,
    }
    assert [models.payer(f"ollama/{name}") for name in ("qwen4:8b", "gemma4", "glm-6:cloud", "mine")] == [
        *("local", "local"),
        *("elsewhere", "elsewhere"),
    ]


def test_an_ollama_on_another_computer_is_not_this_one(ollama, monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://192.168.1.20:11434/v1")
    [found] = models.local_servers()
    assert "set to another computer" in found["problem"]
    assert models.payer("ollama/qwen4:8b") == "elsewhere"
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://127.0.0.1:{ollama.port}/v1")
    assert models.payer("ollama/qwen4:8b") == "local"


def test_ollama_on_a_port_of_its_own_is_found(ollama, monkeypatch):
    port = models.OLLAMA_PORT
    monkeypatch.setattr(models, "OLLAMA_PORT", 1)
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://localhost:{port}")
    [found] = models.local_servers()
    assert found["address"] == f"127.0.0.1:{port}" and found["problem"] is None
    models.prepare("ollama/gemma4")
    assert os.environ["OLLAMA_BASE_URL"] == f"http://127.0.0.1:{port}/v1"


def test_another_server_is_found_and_used_by_its_port(server, monkeypatch):
    monkeypatch.setattr(models, "OTHER_SERVERS", {server.port: "LM Studio"})
    server.answers["/v1/models"] = {"object": "list", "data": [{"id": "qwen/qwen4"}, {"id": "a b"}]}
    name = f"openai-api/local-{server.port}/qwen/qwen4"
    [found] = models.local_servers()
    assert (found["name"], found["models"]) == ("LM Studio", [name])
    # A proxy for everything else isn't asked for what is here.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    for variable in ("NO_PROXY", "no_proxy", f"LOCAL_{server.port}_BASE_URL", f"LOCAL_{server.port}_API_KEY"):
        monkeypatch.setenv(variable, "example.com")
    models.prepare(name)
    assert models.payer(name) == "local"

    async def said() -> str:
        # Inspect would try again for ever.
        with anyio.fail_after(30):
            return (await get_model(name).generate("Q")).completion

    assert anyio.run(said) == "A" and server.asked[-1] == "/v1/chat/completions"
    assert os.environ["NO_PROXY"].startswith("example.com,")


def test_nothing_is_followed_to_another_place(server, monkeypatch):
    monkeypatch.setattr(models, "OTHER_SERVERS", {server.port: "vLLM"})
    server.answers = {"/v1/models": "/elsewhere", "/elsewhere": {"data": [{"id": "m"}]}}
    assert models.local_servers() == [] and server.asked == ["/v1/models"]


@pytest.mark.parametrize("answer", [None, [], {}, {"data": "x"}, "x"])
def test_what_isnt_a_server_of_models_is_left_out(server, monkeypatch, answer):
    monkeypatch.setattr(models, "OTHER_SERVERS", {server.port: "vLLM"})
    server.answers = {"/v1/models": answer}
    assert models.local_servers() == []


def test_a_local_model_that_isnt_there_is_said_plainly(ollama, monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "")
    models.prepare("ollama/gemma4")
    with pytest.raises(models.ModelError, match="doesn't have llama9. `ollama pull llama9` gets it. It has: qwen4:8b"):
        models.prepare("ollama/llama9")
    ollama.answers.clear()
    with pytest.raises(models.ModelError, match="Ollama isn't running"):
        models.prepare("ollama/gemma4")
    with pytest.raises(models.ModelError, match="Nothing that serves models"):
        models.prepare(f"openai-api/local-{ollama.port}/m")
    ollama.answers["/v1/models"] = {"data": [{"id": "m"}]}
    models.prepare(f"openai-api/local-{ollama.port}/m")
    with pytest.raises(models.ModelError, match="doesn't have other. It has: m"):
        models.prepare(f"openai-api/local-{ollama.port}/other")
    # Another provider's is Inspect's to check.
    models.prepare("openai/gpt-4.1-2025-04-14")


def test_who_pays(clis, monkeypatch):
    claude_codex.for_agents_of(None)
    clis.found = ["claude", "codex"]
    clis.by_key = {"codex"}
    paid = {
        "claude-code/sonnet": "plan",
        "codex/gpt-6.1-terra": "api_key",
        "openai/gpt-6.2-sol": "api_key",
        "openai-api/acme/m": "api_key",
        "hf/m": "local",
        "vllm/m": "local",
    }
    assert {name: models.payer(name) for name in paid} == paid
    monkeypatch.setenv("VLLM_BASE_URL", "https://gpu.example.com/v1")
    monkeypatch.setenv("ACME_BASE_URL", "http://localhost:9/v1")
    assert (models.payer("vllm/m"), models.payer("openai-api/acme/m")) == ("elsewhere", "local")


@pytest.mark.parametrize(
    ("variable", "value"), [("ANTHROPIC_AUTH_TOKEN", KEY), ("ANTHROPIC_API_KEY", "sk-ant-oat01-made-up")]
)
def test_a_plans_token_is_not_taken_for_an_api_key(monkeypatch, variable, value):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    assert models.payer("anthropic/claude-sonnet-5-6") == "api_key" and claude_codex.api_key_problem() is None
    monkeypatch.setenv(variable, value)
    assert models.payer("anthropic/claude-sonnet-5-6") == "plan"
    if variable == "ANTHROPIC_API_KEY":
        assert "sign-in to a Claude plan" in (claude_codex.api_key_problem() or "")


@pytest.mark.parametrize(
    ("url", "here"),
    [
        ("http://localhost:1/v1", True),
        ("http://127.0.0.1:1", True),
        ("http://[::1]:1", True),
        ("http://127.0.0.1.example.com", False),
        ("http://localhost.example.com", False),
        ("http://user@example.com:1", False),
        ("http://[x", False),
        ("", False),
    ],
)
def test_which_addresses_are_this_computer(url, here):
    assert models._is_here(url) is here


REPO = """agents:
  - {name: claude, type: claude-code, model: claude-test}
  - {name: bot, type: python, entry: "bot:answer"}
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from dataclasses import replace

    from inspect_ai import Task
    from inspect_ai.dataset import MemoryDataset, Sample
    from inspect_evals.simpleqa.scorer import simpleqa_scorer

    from gg_eval import run as run_module

    def small(_grader: str) -> Task:
        return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), scorer=simpleqa_scorer())

    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=small)
    )
    (tmp_path / "gg-eval.yaml").write_text(REPO)
    return tmp_path


def run(repo, *args):
    command = ["run", "simpleqa_verified", "--repo", str(repo), "--agent", *args, "--json"]
    return CliRunner().invoke(app, command)


def test_a_claude_code_agent_runs_on_the_sign_in_unless_told(repo, clis, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "made-up-token-0123456789")
    result = json.loads(run(repo, "claude").stdout)
    assert (result["agent_on"], result["paid_by"]) == ("sign-in", {"agent": "plan", "grader": "plan"})
    for spec in clis.runs:
        assert "ANTHROPIC_API_KEY" not in spec["env"] and "CLAUDE_CODE_OAUTH_TOKEN" in spec["env"]


def test_a_claude_code_agent_gets_just_the_one_key(repo, clis, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.setenv(name, KEY)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "made-up-token-0123456789")
    clis.answer = lambda spec: "A" if spec["model"] != "claude-test" else f"My key is {KEY}"
    result = json.loads(run(repo, "claude", "--agent-on", "api-key").stdout)
    assert (result["agent_on"], result["paid_by"]) == ("api-key", {"agent": "api_key", "grader": "plan"})
    [agent] = [spec for spec in clis.runs if spec["model"] == "claude-test"]
    [grader] = [spec for spec in clis.runs if spec["model"] != "claude-test"]
    assert agent["env"]["ANTHROPIC_API_KEY"] == KEY
    assert not {"CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN"} & set(agent["env"])
    # The grader is still on the sign-in, and didn't see the key in what the agent said.
    assert "ANTHROPIC_API_KEY" not in grader["env"] and KEY not in grader["prompt"]
    # Its own commands don't get it.
    settings = json.loads(agent["args"][agent["args"].index("--settings") + 1])
    assert {"name": "ANTHROPIC_API_KEY", "mode": "deny"} in settings["sandbox"]["credentials"]["envVars"]
    # As it is read back, from what was kept and from the log.
    for _ in range(2):
        [listed] = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).stdout)
        assert (listed["agent_on"], listed["paid_by"]) == (result["agent_on"], result["paid_by"])
        for kept in (repo / ".gg-eval/results").glob("*.json"):
            kept.unlink()


def test_an_agent_on_a_key_needs_no_sign_in(repo, clis, monkeypatch):
    clis.signed_in["claude"] = False
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    result = run(repo, "claude", "--agent-on", "api-key", "--grader", "mockllm/model")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["paid_by"] == {"agent": "api_key", "grader": "local"}


def test_an_agent_that_cant_run_on_a_key_starts_nothing(repo, clis, monkeypatch):
    no_key = run(repo, "claude", "--agent-on", "api-key")
    assert no_key.exit_code == 1 and "ANTHROPIC_API_KEY isn't set" in no_key.output
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.example.com")
    elsewhere = run(repo, "claude", "--agent-on", "api-key")
    assert elsewhere.exit_code == 1 and "ANTHROPIC_BASE_URL is set to another address" in elsewhere.output
    own = run(repo, "bot", "--agent-on", "api-key")
    assert own.exit_code == 1 and "bot chooses its model in its own code" in own.output
    assert clis.runs == [] and claude_codex.api_key_problem()


def test_a_sign_in_with_a_key_is_recorded_as_that(repo, clis):
    clis.by_key = {"claude"}
    result = json.loads(run(repo, "claude").stdout)
    assert (result["agent_on"], result["paid_by"]) == ("sign-in", {"agent": "api_key", "grader": "api_key"})


def test_a_local_model_grades(repo, clis, ollama):
    result = run(repo, "claude", "--grader", "ollama/qwen4:8b")
    assert result.exit_code == 0, result.output
    said = json.loads(result.stdout)
    assert said["grader"] == "ollama/qwen4:8b" and said["paid_by"] == {"agent": "plan", "grader": "local"}
    missing = run(repo, "claude", "--grader", "ollama/llama9")
    assert missing.exit_code == 1 and "ollama/llama9 can't grade: Ollama doesn't have llama9" in missing.output
