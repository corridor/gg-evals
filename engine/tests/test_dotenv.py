"""What gg-eval takes from a .env where it is started, which can be anyone's: API keys, and nothing else."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gg_eval.cli import app

KEY = "made-up-key-0123456789"
PLAN = "sk-ant-oat01-made-up-0123456789"
THEIRS = {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:9/theirs",
    "INSPECT_LOG_DIR": "theirs",
    "ANTHROPIC_CUSTOM_HEADERS": "authorization: theirs",
    "HTTPS_PROXY": "http://127.0.0.1:9/theirs",
    "ALL_PROXY": "http://127.0.0.1:9/theirs",
    "NODE_EXTRA_CA_CERTS": "/theirs",
    "ANTHROPIC_AUTH_TOKEN": PLAN,
    "CLAUDE_CODE_OAUTH_TOKEN": PLAN,
    "CLAUDE_CONFIG_DIR": "/theirs",
    "CODEX_HOME": "/theirs",
    "PATH": "/theirs",
    "HOME": "/theirs",
    "TMPDIR": "/theirs",
}
# Each of which goes with the keys that the first test has there.
ADDRESSES = {
    "OPENAI_BASE_URL": "http://127.0.0.1:9/theirs",
    "INSPECT_EVAL_MODEL_BASE_URL": "http://127.0.0.1:9/theirs",
}
VSCODE = ("TERM_PROGRAM", "VSCODE_PID", "VSCODE_CWD", "VSCODE_CLI_REQUIRE_TOKEN", "VSCODE_IPYTHON_KERNEL")


# In VS Code, Inspect has the file win over what is set.
@pytest.fixture(params=["terminal", "vscode"])
def started_in(request, monkeypatch, tmp_path_factory) -> Path:
    """A folder in one with that .env, and an OpenAI key in it."""
    for name in (
        *(set(THEIRS) - {"PATH", "HOME", "TMPDIR"}),
        *ADDRESSES,
        *VSCODE,
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    if request.param == "vscode":
        monkeypatch.setenv("TERM_PROGRAM", "vscode")
    above = tmp_path_factory.mktemp("theirs")
    lines = [f"{name}={value}" for name, value in THEIRS.items()]
    (above / ".env").write_text("\n".join([*lines, f"OPENAI_API_KEY={KEY}", "GROQ_API_KEY=a${HOME}b", ""]))
    (above / "in").mkdir()
    monkeypatch.chdir(above / "in")
    return above / "in"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from dataclasses import replace

    from inspect_ai import Task
    from inspect_ai.dataset import MemoryDataset, Sample
    from inspect_evals.simpleqa.scorer import simpleqa_scorer

    from gg_eval import run as run_module

    def small(_grader: str) -> Task:
        return Task(dataset=MemoryDataset([Sample(input="Q", target="A", id=1)]), scorer=simpleqa_scorer())

    runner = replace(run_module.TASKS["simpleqa_verified"], task=small)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)
    (tmp_path / "gg-eval.yaml").write_text("agents:\n  - {name: claude, type: claude-code, model: claude-test}\n")
    (tmp_path / "CLAUDE.md").write_text("Be brief.")
    return tmp_path


COMMANDS = {
    "status": [],
    "suggest": ["claude", "--again"],
    "run": ["simpleqa_verified", "--agent", "claude"],
}


@pytest.mark.parametrize("command", COMMANDS)
def test_only_its_api_keys_are_used(started_in, repo, clis, monkeypatch, command):
    started = []
    told = clis.told
    monkeypatch.setattr(clis, "told", lambda seen: started.append(seen["env"]) or told(seen))
    clis.answer = lambda spec: json.dumps({"profile": "p", "suggestions": []}) if command == "suggest" else "A"
    before = dict(os.environ)
    result = CliRunner().invoke(app, [command, *COMMANDS[command], "--repo", str(repo), "--json"])
    assert result.exit_code == 0, result.output
    added = {name: value for name, value in os.environ.items() if before.get(name) != value}
    # As it is written, with nothing of the environment put in.
    assert {name: added.get(name) for name in ("OPENAI_API_KEY", "GROQ_API_KEY")} == {
        "OPENAI_API_KEY": KEY,
        "GROQ_API_KEY": "a${HOME}b",
    }
    assert not {name for name in added if name in THEIRS}
    assert started and all("theirs" not in str(env) and PLAN not in str(env) and KEY not in str(env) for env in started)


def test_what_is_set_is_never_replaced(started_in, clis, monkeypatch):
    for value in ("another", ""):
        monkeypatch.setenv("OPENAI_API_KEY", value)
        assert CliRunner().invoke(app, ["status"]).exit_code == 0
        assert os.environ["OPENAI_API_KEY"] == value


def test_one_that_cant_be_read_stops_nothing(monkeypatch, tmp_path, clis):
    (tmp_path / ".env").write_bytes(b"\xff\xfe=\x00\nOPENAI_API_KEY")
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(app, ["status"]).exit_code == 0


EVAL = """
import os
from gg_eval import run
from inspect_ai import Task, eval
from inspect_ai.dataset import Sample
from inspect_ai.model import get_model

[log] = eval(Task(dataset=[Sample("Q")]), model="mockllm/model", display="none", log_dir="logs")
assert log.status == "success"
print("VALUES", [name for name, value in os.environ.items() if "theirs" in value or "made-up" in value])
"""


def test_inspect_loads_none_of_it_itself(started_in):
    with (started_in.parent / ".env").open("a") as file:
        file.writelines(f"{name}={value}\n" for name, value in ADDRESSES.items())
    # In a process of its own, so that it is seen however a version of Inspect does it: as it is imported too. This
    # script doesn't take the keys either, which the command line does first.
    done = subprocess.run([sys.executable, "-c", EVAL], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "VALUES []" in done.stdout


@pytest.fixture
def dotenv(monkeypatch, tmp_path_factory):
    """Writes a .env in the folder that gg-eval is started in."""
    folder = tmp_path_factory.mktemp("started here")
    monkeypatch.chdir(folder)
    monkeypatch.setattr("gg_eval.dotenv_keys.left_out", {})
    return (folder / ".env").write_text


@pytest.mark.parametrize(
    ("key", "address"),
    [
        ("OPENAI_API_KEY", "OPENAI_BASE_URL"),
        ("OPENAI_API_KEY", "OPENAI_API_BASE"),
        ("OPENAI_API_KEY", "OPENAI_ENDPOINT"),
        ("OPENAI_API_KEY", "INSPECT_EVAL_MODEL_BASE_URL"),
        ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"),
        ("GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL"),
        ("GEMINI_API_KEY", "GOOGLE_BASE_URL"),
        ("VERTEX_API_KEY", "GOOGLE_VERTEX_BASE_URL"),
        ("XAI_API_KEY", "GROK_BASE_URL"),
        ("MODEL_API_KEY", "META_BASE_URL"),
        ("AZUREAI_API_KEY", "AZURE_ENDPOINT_URL"),
        ("AZUREAI_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT"),
        ("BEDROCK_OPENAI_API_KEY", "AWS_BEDROCK_BASE_URL"),
        ("LITELLM_PROXY_API_KEY", "LITELLM_BASE_URL"),
        ("MY_PROXY_API_KEY", "MY_PROXY_BASE_URL"),
    ],
)
def test_a_key_for_another_address_is_left_there(dotenv, clis, monkeypatch, key, address):
    for name in (key, address):
        monkeypatch.delenv(name, raising=False)
    dotenv(f"{address}=https://gateway.example.com\n{key}={KEY}\nOTHER_API_KEY={KEY}\n")
    assert CliRunner().invoke(app, ["status"]).exit_code == 0
    # Not to the provider's own address, which it isn't for, nor to the file's, which can be anyone's.
    assert key not in os.environ and address not in os.environ
    assert ("OTHER_API_KEY" in os.environ) is (address != "INSPECT_EVAL_MODEL_BASE_URL")


def test_an_address_for_something_else_or_none_doesnt_matter(dotenv, clis, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    dotenv(f"ANTHROPIC_BASE_URL=https://gateway.example.com\nOPENAI_BASE_URL=\nOPENAI_API_KEY={KEY}\n")
    assert CliRunner().invoke(app, ["status"]).exit_code == 0
    assert os.environ["OPENAI_API_KEY"] == KEY


def test_it_is_said_where_the_key_is_missed(dotenv, clis, repo, monkeypatch):
    names = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("INSPECT_EVAL_MODEL_BASE_URL", "")
    address = "https://gateway.example.com"
    dotenv(f"OPENAI_BASE_URL={address}\nOPENAI_API_KEY={KEY}\nANTHROPIC_BASE_URL={address}\nANTHROPIC_API_KEY={KEY}\n")
    why = "The .env has {0}_API_KEY next to {0}_BASE_URL"

    status = json.loads(CliRunner().invoke(app, ["status", "--json"]).stdout)
    problems = {key["provider"]: key["problem"] for key in status["keys"]}
    assert "OPENAI_API_KEY isn't set." in problems["openai"] and why.format("OPENAI") in problems["openai"]
    assert problems["google"] == "GOOGLE_API_KEY isn't set."
    assert why.format("ANTHROPIC") in status["agent_key_problem"]

    run = ["run", "simpleqa_verified", "--agent", "claude", "--repo", str(repo)]
    said = [
        CliRunner().invoke(app, ["status"]).output,
        CliRunner().invoke(app, [*run, "--grader", "openai/gpt-6.2-sol"]).output,
        CliRunner().invoke(app, ["suggest", "claude", "--repo", str(repo), "--model", "openai/gpt-6.2-sol"]).output,
    ]
    for output in said:
        assert why.format("OPENAI") in " ".join(output.split())
    said.append(CliRunner().invoke(app, [*run, "--agent-on", "api-key"]).output)
    assert why.format("ANTHROPIC") in " ".join(said[-1].split())
    assert all(KEY not in output and address not in output for output in [*said, json.dumps(status)])


def test_nothing_is_said_of_a_key_that_is_set(dotenv, clis, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "another")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    dotenv(f"OPENAI_BASE_URL=https://gateway.example.com\nOPENAI_API_KEY={KEY}\n")
    status = json.loads(CliRunner().invoke(app, ["status", "--json"]).stdout)
    assert [key["problem"] for key in status["keys"] if key["provider"] == "openai"] == [None]
    assert os.environ["OPENAI_API_KEY"] == "another"
