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
    "OPENAI_BASE_URL": "http://127.0.0.1:9/theirs",
    "INSPECT_EVAL_MODEL_BASE_URL": "http://127.0.0.1:9/theirs",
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
VSCODE = ("TERM_PROGRAM", "VSCODE_PID", "VSCODE_CWD", "VSCODE_CLI_REQUIRE_TOKEN", "VSCODE_IPYTHON_KERNEL")


# In VS Code, Inspect has the file win over what is set.
@pytest.fixture(params=["terminal", "vscode"])
def started_in(request, monkeypatch, tmp_path_factory) -> Path:
    """A folder in one with that .env, and an OpenAI key in it."""
    for name in (*(set(THEIRS) - {"PATH", "HOME", "TMPDIR"}), *VSCODE, "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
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
    # In a process of its own, so that it is seen however a version of Inspect does it: as it is imported too. This
    # script doesn't take the keys either, which the command line does first.
    done = subprocess.run([sys.executable, "-c", EVAL], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "VALUES []" in done.stdout
