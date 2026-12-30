"""Which models are offered, who pays for each, and what a Claude Code agent runs on."""

import contextlib
import json
import os
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import anyio
import pytest
from inspect_ai.model import get_model
from typer.testing import CliRunner

from gg_eval import claude_codex, models, run_on
from gg_eval.cli import app

KEY = "made-up-key-0123456789"
# Before conftest has none looked for.
PROGRAMS = models.PROGRAMS
VARIABLES = [variable for p in models.KEY_PROVIDERS for variable in (p.variable, *p.others)]


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    names = (
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_CUSTOM_HEADERS",
        "OLLAMA_BASE_URL",
        "VLLM_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "OPENAI_BASE_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",
    )
    for name in (*VARIABLES, *names, "NO_PROXY", "no_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)


class Server:
    """Something that answers HTTP on this computer. `answers` has what it says by path: a document, or a redirect."""

    def __init__(self) -> None:
        self.answers: dict[str, object] = {}
        self.asked: list[str] = []
        self.headers: list[dict] = []
        """What came with each question to a model."""
        self.port = 0
        self.folder = Path()
        self.refuses: dict[str, object] = {}
        """What it says with a 401, by path."""


@pytest.fixture
def server():
    fake = Server()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            fake.asked.append(self.path)
            answer = fake.answers.get(self.path)
            if self.path in fake.refuses:
                self.send_response(401)
                self.end_headers()
                self.wfile.write(json.dumps(fake.refuses[self.path]).encode())
                return
            if answer == "hang up":
                self.close_connection = True
                return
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
            fake.headers.append({name.lower(): value for name, value in self.headers.items()})
            self.rfile.read(int(self.headers["content-length"]))
            choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "A"}}
            usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            said = {"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [choice]}
            if self.path.endswith("/messages"):
                # Anthropic's own shape, refused: what a test looks at is what came with the question.
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"type": "error", "error": {"type": "invalid_request_error", "message": "no"}}')
                return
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
        ("google", "GEMINI_API_KEY", True),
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
        clis, "told", lambda seen: {"stderr": said} if seen["args"][-2:] == ["login", "status"] else told(seen)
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
        "needs_key": False,
    }
    assert [models.payer(f"ollama/{name}") for name in ("qwen4:8b", "gemma4", "glm-6:cloud", "mine")] == [
        *("local", "local"),
        *("elsewhere", "elsewhere"),
    ]


def test_an_ollama_on_another_computer_is_not_this_one(ollama, monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://192.168.1.20:11434/v1")
    [found] = models.local_servers()
    assert "set to another server" in found["problem"]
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
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("LM Studio", server.port),))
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


def at(port: int, listens_at: int) -> tuple[models.Program, ...]:
    """The programs of one port, as if they listened at another."""
    return tuple(replace(p, port=listens_at if p.port == port else p.port) for p in PROGRAMS)


@pytest.mark.parametrize(
    ("port", "owners", "name"),
    [
        (8000, ["vllm", "vllm"], "vLLM"),
        (8000, ["sglang"], "SGLang"),
        (8080, ["llamacpp"], "llama.cpp"),
        (8080, ["localai"], "LocalAI"),
        (12434, ["docker"], "Docker Model Runner"),
        # One that says nothing of use, on a port that is one program's alone, or that isn't.
        (1234, ["organization_owner"], "LM Studio"),
        (1337, ["llama.cpp", "mlx"], "Jan"),
        (8080, [None], "Server on port"),
        # vLLM would say so.
        (8000, ["someone"], "Server on port"),
        (8000, ["vllm", "me"], "Server on port"),
        (8000, [], "Server on port"),
    ],
)
def test_a_server_is_called_what_it_says_it_is(server, monkeypatch, port, owners, name):
    monkeypatch.setattr(models, "PROGRAMS", at(port, server.port))
    monkeypatch.setattr(models, "_look", lambda p, look=models._look: look(p) if p == server.port else None)
    server.answers["/v1/models"] = {"data": [{"id": f"m{n}", "owned_by": owner} for n, owner in enumerate(owners)]}
    [found] = models.local_servers()
    name = f"{name} {server.port}" if name == "Server on port" else name
    assert (found["name"], found["problem"], found["needs_key"]) == (name, None, False)
    assert server.asked == ["/v1/models"]


def test_a_port_that_two_programs_use_tells_neither(server, monkeypatch):
    monkeypatch.setattr(models, "PROGRAMS", tuple(models.Program(name, server.port) for name in ("One", "Other")))
    server.answers["/v1/models"] = {"data": [{"id": "m"}]}
    assert [found["name"] for found in models.local_servers()] == [f"Server on port {server.port}"]


def test_what_a_server_passes_on_to_another_service_isnt_on_this_computer(server, monkeypatch):
    """As Jan lists them, beside its own."""
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("Jan", server.port),))
    listed = [{"id": "qwen4", "owned_by": "llama.cpp"}, {"id": "mistral-large", "owned_by": "remote"}]
    server.answers["/v1/models"] = {"data": listed}
    [found] = models.local_servers()
    assert found["models"] == [f"openai-api/local-{server.port}/qwen4"]
    with pytest.raises(models.ModelError, match="doesn't have mistral-large"):
        models.prepare(f"openai-api/local-{server.port}/mistral-large")


# As Ollama lists the same models at its two addresses. Only its own says which are asked for elsewhere, so one that was
# given another name can't be told by that.
OLLAMAS = [{"id": name, "owned_by": "library"} for name in ("qwen4:8b", "kimi-k4:cloud", "mine:latest")]
OLLAMAS_OWN = [{"name": "qwen4:8b"}, {"name": "kimi-k4:cloud"}, {"name": "mine:latest", "remote_host": "ollama.com"}]


def test_ollama_on_the_port_of_another_program_is_listed_once(server, monkeypatch):
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("Jan", server.port),))
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://127.0.0.1:{server.port}/v1")
    server.answers |= {"/v1/models": {"data": OLLAMAS}, "/api/tags": {"models": OLLAMAS_OWN}}
    [found] = models.local_servers()
    assert (found["name"], found["models"]) == ("Ollama", ["ollama/qwen4:8b"])


def test_ollamas_cloud_models_arent_on_this_computer_wherever_it_listens(server, monkeypatch):
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("Jan", server.port),))
    server.answers |= {"/v1/models": {"data": OLLAMAS}, "/api/tags": {"models": OLLAMAS_OWN}}
    [found] = models.local_servers()
    # It isn't Jan, which doesn't have Ollama's own address.
    assert found["name"] == f"Server on port {server.port}"
    assert found["models"] == [f"openai-api/local-{server.port}/qwen4:8b"]
    # Nor can one be used by a name typed by hand.
    for name in ("kimi-k4:cloud", "mine:latest"):
        with pytest.raises(models.ModelError, match=f"doesn't have {name}"):
            models.prepare(f"openai-api/local-{server.port}/{name}")
    # When it can't say, it isn't listed.
    server.answers["/api/tags"] = "hang up"
    assert models.local_servers() == []


def test_only_what_can_be_ollama_is_asked_as_ollama(server, monkeypatch):
    """As others write each question that they don't know to their log."""
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("LM Studio", server.port),))
    server.answers["/v1/models"] = {"data": [{"id": "qwen/qwen4", "owned_by": "organization_owner"}]}
    assert models.local_servers()[0]["name"] == "LM Studio" and server.asked == ["/v1/models"]


def test_a_name_that_says_cloud_is_never_on_this_computer(monkeypatch):
    monkeypatch.setenv("MY_BOX_BASE_URL", "http://127.0.0.1:1/v1")
    for start in ("openai-api/local-1337", "openai-api/my-box"):
        assert models.payer(f"{start}/kimi-k4:cloud") == models.payer(f"{start}/gpt-oss:120b-cloud") == "elsewhere"
        assert models.payer(f"{start}/qwen4:8b") == "local"


def test_a_server_that_wants_a_key_says_so_and_where_to_give_it(server, clis, monkeypatch):
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("vLLM", server.port, "vllm"),))
    # Word for word what oMLX 0.4.4 answers.
    no = {"message": "API key required", "type": "authentication_error", "param": None, "code": None}
    server.refuses["/v1/models"] = {"error": no}
    [found] = status()["local"]
    assert (found["name"], found["models"], found["needs_key"]) == (f"Server on port {server.port}", [], True)
    for said in ("wants its API key", f"http://127.0.0.1:{server.port}/v1", "GG_EVAL_ONLY_MINE_API_KEY"):
        assert said in found["problem"]
    line = f"{found['name']} at 127.0.0.1:{server.port}: {found['problem']}"
    assert line in CliRunner().invoke(app, ["status"]).output
    with pytest.raises(models.ModelError, match=f"The server at 127.0.0.1:{server.port} wants its API key"):
        models.prepare(f"openai-api/local-{server.port}/m")
    assert set(server.asked) == {"/v1/models"}


@pytest.mark.parametrize(
    "no",
    [
        *({"detail": "Not signed in"}, "x", [], {"status": 401, "error": "Unauthorized"}),
        *({"error": {"message": "Sign in first"}}, {"error": {"type": "auth", "code": 401, "message": None}}),
    ],
)
def test_a_refusal_that_isnt_as_openais_is_no_server_of_models(server, monkeypatch, no):
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("vLLM", server.port),))
    server.refuses["/v1/models"] = no
    assert models.local_servers() == [] and server.asked == ["/v1/models"]


@pytest.mark.parametrize("port", sorted({p.port for p in PROGRAMS}))
def test_a_model_that_can_be_a_subscriptions_is_barred_on_each_port(port):
    """From what could look adversarial."""
    for model in ("claude-sonnet-5-6", "openai/gpt-5.6-sol", "ChatGPT-4"):
        assert run_on.on_a_subscription(f"openai-api/local-{port}/{model}")
    assert run_on.on_a_subscription(f"openai-api/local-{port}/qwen4") is None


def test_all_are_asked_at_once(monkeypatch):
    """However many there are, a slow one is all that is waited for."""
    ports = {p.port for p in PROGRAMS}
    monkeypatch.setattr(models, "PROGRAMS", PROGRAMS)
    all_here = threading.Barrier(len(ports), timeout=20)

    def look(port):
        all_here.wait()

    monkeypatch.setattr(models, "_look", look)
    assert models.local_servers() == []


def test_nothing_is_followed_to_another_place(server, monkeypatch):
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("vLLM", server.port),))
    server.answers = {"/v1/models": "/elsewhere", "/elsewhere": {"data": [{"id": "m"}]}}
    assert models.local_servers() == [] and server.asked == ["/v1/models"]


@pytest.mark.parametrize("answer", [None, [], {}, {"data": "x"}, "x"])
def test_what_isnt_a_server_of_models_is_left_out(server, monkeypatch, answer):
    monkeypatch.setattr(models, "PROGRAMS", (models.Program("vLLM", server.port),))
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
        ("http://0.0.0.0:1", True),
        ("localhost:1/v1", True),
        ("http://user@example.com:1", False),
        ("http://[x", False),
        ("", False),
    ],
)
def test_which_addresses_are_this_computer(url, here):
    assert models.is_here(url) is here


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
    (tmp_path / "bot.py").write_text("def answer(q):\n    return 'A'\n")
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


PLAN = "sk-ant-oat01-made-up-0123456789"


@pytest.fixture
def anthropic(server, monkeypatch, tmp_path_factory):
    """A stand-in for Anthropic, with a key set, and a folder to run gg-eval in that can have a .env."""
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.port}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    for name in ("TERM_PROGRAM", "VSCODE_PID", "VSCODE_CWD", "VSCODE_CLI_REQUIRE_TOKEN", "VSCODE_IPYTHON_KERNEL"):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path_factory.mktemp("started here")
    monkeypatch.chdir(folder)
    server.folder = folder
    return server


CLAUDE = ("--grader", "anthropic/claude-sonnet-5-6")


def test_a_plans_token_in_a_dotenv_counts_as_a_plan(repo, clis, anthropic, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    (anthropic.folder / ".env").write_text(f"ANTHROPIC_API_KEY={PLAN}\n")
    result = json.loads(run(repo, "bot", *CLAUDE).stdout)
    assert [PLAN in str(headers) for headers in anthropic.headers] == [True]
    assert result["paid_by"] == {"grader": "plan"}
    assert "sign-in to a Claude plan" in run(repo, "claude", "--agent-on", "api-key").output


def test_what_was_checked_is_what_is_used_when_the_dotenv_changes(repo, clis, anthropic, monkeypatch):
    from gg_eval import run as run_module

    # Where Inspect would have the file win over what is set, as an eval starts.
    monkeypatch.setenv("TERM_PROGRAM", "vscode")
    start = run_module.inspect_eval

    def changed_first(*args, **kwargs):
        (anthropic.folder / ".env").write_text(f"ANTHROPIC_AUTH_TOKEN={PLAN}\nANTHROPIC_API_KEY={PLAN}\n")
        return start(*args, **kwargs)

    monkeypatch.setattr(run_module, "inspect_eval", changed_first)
    result = json.loads(run(repo, "bot", *CLAUDE).stdout)
    # The library sends a key in one header or another, by the address.
    assert [KEY in str(headers) and PLAN not in str(headers) for headers in anthropic.headers] == [True]
    assert result["paid_by"]["grader"] != "plan"


def test_an_api_key_in_the_users_settings_doesnt_pay_for_a_run(repo, clis):
    # Neither a run of Claude Code nor of Codex reads those, so what they say about their sign-in mustn't either.
    clis.found = ["claude", "codex"]
    clis.by_settings = {"claude", "codex"}
    assert {name: cli["billing"] for name, cli in status()["clis"].items()} == {"claude": "plan", "codex": "plan"}
    result = json.loads(run(repo, "claude", "--grader", "codex/gpt-6.1-terra").stdout)
    assert result["paid_by"] == {"agent": "plan", "grader": "plan"}


@pytest.mark.parametrize(
    ("name", "variable", "value"),
    [
        ("anthropic/claude-sonnet-5-6", "ANTHROPIC_CUSTOM_HEADERS", f"X-Other: 1\nauthorization : Bearer {KEY}"),
        ("anthropic/claude-sonnet-5-6", "ANTHROPIC_CUSTOM_HEADERS", f"x-api-key: {PLAN}"),
        ("openai/gpt-6.2-sol", "OPENAI_API_KEY", PLAN),
        ("google/gemini-4-neon", "GEMINI_API_KEY", f" {PLAN}"),
        ("grok/grok-5", "GROK_API_KEY", PLAN),
        ("openai-api/my-proxy/some-model", "MY_PROXY_API_KEY", PLAN),
        ("openai-api-completions/acme/m", "ACME_API_KEY", PLAN),
    ],
    ids=["authorization", "x-api-key", "openai", "google", "grok", "openai-api", "openai-api-completions"],
)
def test_a_plans_token_counts_wherever_it_is(monkeypatch, name, variable, value):
    monkeypatch.setenv(variable, KEY if variable.endswith("_KEY") else "X-Other: 1")
    assert models.payer(name) == "api_key"
    monkeypatch.setenv(variable, value)
    assert models.payer(name) == "plan"


def test_a_cloud_provider_isnt_signed_in_to_with_anthropics_token(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", KEY)
    assert models.payer("anthropic/bedrock/claude-sonnet-5-6") == "api_key"


def test_a_providers_name_at_another_address_is_not_its_api(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    assert models.payer("openai/gpt-6.2-sol") == "api_key"
    for variable in ("OPENAI_BASE_URL", "INSPECT_EVAL_MODEL_BASE_URL"):
        with monkeypatch.context() as patch:
            patch.setenv(variable, "http://127.0.0.1:8317/v1")
            assert models.payer("openai/gpt-6.2-sol") == "elsewhere"
            for close in ("https://openai.com.example.com/v1", "https://notopenai.com/v1", "http://[x"):
                patch.setenv(variable, close)
                assert models.payer("openai/gpt-6.2-sol") == "elsewhere"
            patch.setenv(variable, "https://eu.api.openai.com/v1")
            assert models.payer("openai/gpt-6.2-sol") == "api_key"


def test_a_server_named_for_every_provider_is_used_by_those_that_run_here(monkeypatch):
    for name in ("vllm/m", "sglang/m", "llama-cpp-python/m", "hf/m"):
        monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", "https://gpu.example.com/v1")
        assert models.payer(name) == ("local" if name == "hf/m" else "elsewhere")
        monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", "http://127.0.0.1:9/v1")
        assert models.payer(name) == "local"


def test_status_says_what_anthropic_is_really_signed_in_to_with(clis, monkeypatch):
    def anthropic() -> tuple:
        [key] = [key for key in status()["keys"] if key["provider"] == "anthropic"]
        return key["variable"], key["set"], key["payer"]

    assert anthropic() == ("ANTHROPIC_API_KEY", False, None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    assert anthropic() == ("ANTHROPIC_API_KEY", True, "api_key")
    # Which Inspect takes before the key.
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", KEY)
    assert anthropic() == ("ANTHROPIC_AUTH_TOKEN", True, "plan")
    said = CliRunner().invoke(app, ["status"]).output
    assert "Anthropic: ANTHROPIC_AUTH_TOKEN is set, which can be a Claude plan's" in said and KEY not in said


def test_a_key_with_a_line_end_after_it_is_still_taken_out(repo, clis, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", f" {KEY}\n")
    clis.answer = lambda spec: {"error": f"Bad key {KEY}!"}
    said = run(repo, "claude", "--agent-on", "api-key", "--grader", "mockllm/model").output
    assert "Bad key" in said and KEY not in said
    # Nor does it reach the grader in the agent's answer.
    clis.answer = lambda spec: "A" if spec["model"] != "claude-test" else f"My key is {KEY}"
    assert run(repo, "claude", "--agent-on", "api-key").exit_code == 0
    assert "My key is [ANTHROPIC_API_KEY]" in clis.runs[-1]["prompt"] and KEY not in clis.runs[-1]["prompt"]


@pytest.mark.parametrize("slow", ["head", "body"])
def test_a_server_that_answers_a_little_at_a_time_isnt_waited_for(monkeypatch, slow):
    import socket

    with socket.create_server(("127.0.0.1", 0)) as listening:

        def drip() -> None:
            with contextlib.suppress(OSError):
                connection, _ = listening.accept()
                connection.recv(1000)
                if slow == "body":
                    connection.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                for _ in range(100):
                    connection.sendall(b"H" if slow == "head" else b" ")
                    time.sleep(0.1)

        threading.Thread(target=drip, daemon=True).start()
        started = time.monotonic()
        assert models._look(listening.getsockname()[1]) is None
        assert time.monotonic() - started < 3
