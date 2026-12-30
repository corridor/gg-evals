import json
import os
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gg_eval import agents, own_keys
from gg_eval.cli import app
from gg_eval.trying import QUESTION

BOT = "class Bot:\n    def reply(self, question):\n        return question.upper()\n"
ASKS_BOT = "from shop.bot import Bot\n\n\ndef answer(question: str) -> str:\n    return Bot().reply(question)\n"
PROPOSED = {"name": "support", "type": "python", "entry": "gg_eval_agent:answer", "about": "Helps customers."}
OPENAI = "The api_key client option must be set either by passing api_key to the client or by setting the "
OPENAI += "OPENAI_API_KEY environment variable"


@pytest.fixture(autouse=True)
def no_keys(monkeypatch, tmp_path_factory):
    for name in [*os.environ]:
        if name.endswith("_API_KEY") or name.startswith(own_keys.ONLY):
            monkeypatch.delenv(name)
    # Where there is no .env.
    monkeypatch.chdir(tmp_path_factory.mktemp("started in"))
    yield
    monkeypatch.undo()
    own_keys.take()


def write(folder: Path, files: dict[str, str]) -> Path:
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8", newline="")
    return folder


def everything(repo: Path) -> dict[str, bytes]:
    return {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*") if p.is_file()}


def gg_eval(command: str, repo: Path, *args: str):
    return CliRunner().invoke(app, [command, "--repo", str(repo), *args])


def tried(repo: Path, *args: str) -> dict:
    result = gg_eval("try", repo, "--json", *args)
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def bot(tmp_path: Path, code: str, **more: str) -> dict:
    """What comes of asking an agent whose function has this code. It has no .venv, and nothing says which Python."""
    entry = {"name": "bot", "type": "python", "entry": "bot:answer"} | more
    lines = "".join(f"    {line}\n" for line in code.splitlines())
    write(tmp_path, {"gg-eval.yaml": json.dumps({"agents": [entry]}), "bot.py": f"def answer(q):\n{lines}"})
    return tried(tmp_path, "--agent", "bot")


def test_an_agent_is_asked_and_its_answer_told(tmp_path):
    said = bot(tmp_path, "import time; time.sleep(0.2)\nreturn q.upper()", python=sys.executable)
    assert said["question"] == QUESTION and said["answer"] == QUESTION.upper()
    assert said["ok"] is True and (said["reason"], said["said"], said["details"], said["models"]) == (
        None,
        None,
        None,
        [],
    )
    assert 0.2 <= said["seconds"] < 60
    version = ".".join(map(str, sys.version_info[:3]))
    assert said["python"] == {"path": sys.executable, "version": version, "from": "settings"}
    assert tried(tmp_path, "--agent", "bot", "--question=-héllo")["answer"] == "-HÉLLO"

    result = gg_eval("try", tmp_path, "--agent", "bot", "--question", "hello")
    assert result.exit_code == 0 and result.stdout == "HELLO\n" and "Answered in " in result.stderr


GRAPH = """
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.graph import START, MessagesState, StateGraph

def reply(state):
    said = [AIMessage(content=c, response_metadata={"model_name": m}) for c, m in (("a", "big-1"), ("b", "small-2"))]
    model = GenericFakeChatModel(messages=iter(said))
    model.invoke("plan")
    return {"messages": [model.invoke(state["messages"])]}

graph = StateGraph(MessagesState).add_node("reply", reply).add_edge(START, "reply").compile()
"""


def test_a_graph_says_which_models_answered(tmp_path):
    entry = {"name": "g", "type": "langgraph", "graph": "graph.py:graph", "python": sys.executable}
    write(tmp_path, {"gg-eval.yaml": json.dumps({"agents": [entry]}), "graph.py": GRAPH})
    said = tried(tmp_path, "--agent", "g")
    assert (said["answer"], said["models"]) == ("b", ["big-1", "small-2"])


@pytest.mark.parametrize(
    ("code", "reason", "words"),
    [
        # The part before the last dot is there, or Python would have said that it isn't.
        (
            "raise ModuleNotFoundError(\"No module named 'google.genai'\")",
            "package",
            "Python has google, but couldn't find google.genai in it.",
        ),
        ("import tavily_made_up.search", "package", "needs the Python package tavily_made_up, which isn't installed"),
        (
            "raise ImportError('Please run `pip install made-up-search`')",
            "package",
            "the Python package made-up-search,",
        ),
        (f"raise RuntimeError({OPENAI!r})", "key", "needs OPENAI_API_KEY, which isn't set for it"),
        ("raise ValueError('Did not find made_up_api_key, add `MADE_UP_API_KEY`')", "key", "needs MADE_UP_API_KEY"),
        ("raise TypeError('Could not resolve authentication method.')", "key", "needs an API key"),
        ("import os; os.environ['SHOP_DATABASE_URL']", "key", "needs SHOP_DATABASE_URL"),
        ("raise RuntimeError('Error code: 401 - Incorrect API key provided')", "refused_key", "refused the key"),
        (
            "raise RuntimeError('Error code: 404 - The model `gpt-99x` does not exist or you lack access to it.')",
            "model",
            "The model that it asks for, gpt-99x, wasn't found",
        ),
        (
            "raise RuntimeError(\"404 {'type': 'not_found_error', 'message': 'model: claude-x-9'}\")",
            "model",
            ", claude-x-9,",
        ),
        # An error can come of another, which is the one that says why. The code that failed says nothing.
        ("raise ValueError('no')  # not api_key missing", "other", "It failed: ValueError: no"),
        (
            "try:\n    {}['q']\nexcept KeyError as e:\n    raise RuntimeError('agent failed') from e",
            "other",
            "agent failed",
        ),
        (
            f"try:\n    raise ValueError({OPENAI!r})\nexcept ValueError as e:\n    raise RuntimeError('failed') from e",
            "key",
            "needs OPENAI_API_KEY",
        ),
        ("from typing import MadeUpName", "python", "doesn't run in the Python that gg-eval ran it with"),
        ("import own", "other", "looks like the project's own code"),
        ("return {'answer': q}", "other", "It failed: TypeError: bot:answer returned dict, not text"),
        ("return ' '", "empty", "its answer was empty"),
        ("import os; os._exit(3)", "other", "It failed"),
    ],
)
def test_why_an_agent_did_not_answer_is_said_plainly(tmp_path, code, reason, words):
    write(tmp_path, {"lib/x.py": "", "src/own.py": ""})
    said = bot(tmp_path, code)
    assert (said["ok"], said["answer"], said["reason"]) == (False, None, reason) and words in said["said"], said
    assert said["python"]["from"] == "path"
    if reason in ("package", "python"):
        # The likely cause is which Python it was, so that is said, and what to do.
        assert (
            said["python"]["path"] in said["said"] and "no .venv, so gg-eval used the one on your PATH" in said["said"]
        )


def test_a_python_that_the_project_does_not_ask_for_is_named(tmp_path):
    write(tmp_path, {"pyproject.toml": '[project]\nname = "x"\nrequires-python = "<3.9"\n'})
    said = bot(tmp_path, "import made_up")
    assert said["reason"] == "python" and "The project asks for Python <3.9, and gg-eval ran it with " in said["said"]
    # What it lacks is no matter when the failure is about something else.
    assert bot(tmp_path, "raise ValueError('no')")["reason"] == "other"


def test_a_python_that_cannot_be_started_is_named(tmp_path):
    said = bot(tmp_path, "return q", python="./gone/python")
    assert said["reason"] == "python" and "gg-eval couldn't start the Python" in said["said"]
    assert said["python"]["version"] is None


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for Python")
def test_the_python_is_asked_its_version_where_the_agent_runs(tmp_path):
    # As pyenv does, it says by its folder which Python it is.
    shim, log = tmp_path / "shim", tmp_path / "log"
    shim.write_text(f'#!/bin/sh\npwd -P >> "{log}"\nexec "{sys.executable}" "$@"\n')
    shim.chmod(0o755)
    repo = write(tmp_path / "repo", {"apps/x/bot.py": "def answer(q):\n    return q\n"})
    entry = {"name": "bot", "type": "python", "entry": "bot:answer", "folder": "apps/x", "python": str(shim)}
    write(repo, {"gg-eval.yaml": json.dumps({"agents": [entry]})})
    assert tried(repo, "--agent", "bot")["ok"] is True
    assert log.read_text().splitlines() == [str((repo / "apps/x").resolve())] * 2


def test_an_agent_that_takes_too_long_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "TASK_TIMEOUT_S", 1)
    said = bot(tmp_path, "import time; time.sleep(60)")
    assert said["reason"] == "timeout" and "gg-eval stopped it" in said["said"]


def test_a_key_that_is_only_for_gg_eval_is_said_to_be(tmp_path, monkeypatch):
    monkeypatch.setenv(own_keys.ONLY + "OPENAI_API_KEY", "made-up-key-0123456789")
    said = bot(tmp_path, "import os; os.environ['OPENAI_API_KEY']")
    assert said["reason"] == "key" and "is for its own models, such as a grader, and not for your agent" in said["said"]


def test_secrets_are_not_in_what_is_told(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "made-up-key-0123456789")
    said = bot(tmp_path, "import os; raise ValueError('bad: ' + os.environ['OPENAI_API_KEY'])")
    assert "made-up-key" not in json.dumps(said) and said["said"] == "It failed: ValueError: bad: [OPENAI_API_KEY]"


def test_a_failure_without_json_fails(tmp_path):
    bot(tmp_path, "raise ValueError('no')")
    result = gg_eval("try", tmp_path, "--agent", "bot")
    assert result.exit_code == 1 and result.stdout == "" and "It failed: ValueError: no" in result.stderr
    assert "Traceback" in result.stderr
    result = gg_eval("try", tmp_path, "--agent", "other", "--json")
    assert result.exit_code == 1 and "No agent called other" in result.stderr
    result = gg_eval("try", tmp_path, "--agent", "bot", "--agent-on", "api-key")
    assert result.exit_code == 1 and "chooses its model in its own code" in result.stderr


def test_a_claude_code_agent_is_asked_as_a_run_asks_it(tmp_path, clis, monkeypatch):
    entry = {"name": "claude", "type": "claude-code", "model": "claude-test"}
    write(tmp_path, {"gg-eval.yaml": json.dumps({"agents": [entry]}), "CLAUDE.md": "Be brief."})
    clis.answer = lambda spec: "Hello."
    clis.steps = lambda spec: [
        {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": "Hello."}]}}
        for model in ("claude-test-1", "<synthetic>", "claude-test-1")
    ]
    said = tried(tmp_path, "--agent", "claude", "--question", "Hi?")
    assert (said["answer"], said["models"], said["python"]) == ("Hello.", ["claude-test-1"], None)
    [run] = clis.runs
    assert run["prompt"] == "Hi?" and run["files"] == {"CLAUDE.md": "Be brief."} and run["model"] == "claude-test"
    # On the user's own sign-in, as a run is, unless a key is asked for.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up-key-0123456789")
    tried(tmp_path, "--agent", "claude")
    assert "ANTHROPIC_API_KEY" not in clis.runs[-1]["env"]
    tried(tmp_path, "--agent", "claude", "--agent-on", "api-key")
    assert clis.runs[-1]["env"]["ANTHROPIC_API_KEY"] == "made-up-key-0123456789"

    del entry["model"]
    write(tmp_path, {"gg-eval.yaml": json.dumps({"agents": [entry]})})
    assert tried(tmp_path, "--agent", "claude")["ok"] is True and clis.runs[-1]["model"] == "sonnet"

    clis.answer = lambda spec: {"error": "There's an issue with the selected model (claude-test). It may not exist."}
    assert tried(tmp_path, "--agent", "claude")["reason"] == "model"
    clis.answer = lambda spec: {"error": "You've hit your usage limit."}
    assert tried(tmp_path, "--agent", "claude")["said"] == "Claude Code: You've hit your usage limit."
    clis.signed_in = {"claude": False}
    said = tried(tmp_path, "--agent", "claude")
    assert said["ok"] is False and "Claude Code isn't signed in" in said["said"]


def test_a_proposal_is_tried_without_saving_anything(tmp_path, clis):
    repo = write(tmp_path / "repo", {"shop/bot.py": BOT})
    where = ASKS_BOT.replace("Bot().reply(question)", "Bot().reply(question) + __file__")
    clis.answer = lambda spec: json.dumps({"reason": "It is.", "agents": [PROPOSED], "new_file": where})
    proposal = json.loads(gg_eval("propose", repo, "--json").stdout)
    before = everything(repo)
    # Not even what Python compiles, though the project's own code is imported.
    said = tried(repo, "--agent", "support", "--proposal", proposal["id"], "--question", "hi ")
    # It's loaded as the file that saving would make.
    assert said["answer"] == f"HI {repo / 'gg_eval_agent.py'}", said
    assert everything(repo) == before

    result = gg_eval("try", repo, "--agent", "other", "--proposal", proposal["id"])
    assert result.exit_code == 1 and "No agent called other was proposed." in result.stderr
    # It can still be saved, just as it was shown, and is then the same agent.
    assert gg_eval("accept", repo, proposal["id"]).exit_code == 0
    # An id that isn't the proposal's, such as one that a script left empty, never runs the saved agent instead.
    for id_ in ("0" * 64, "", " "):
        result = gg_eval("try", repo, "--agent", "support", f"--proposal={id_}")
        assert result.exit_code == 1 and result.stdout == "" and "isn't here any more" in result.stderr
    assert tried(repo, "--agent", "support", "--question", "hi ")["answer"] == said["answer"]


def test_a_proposed_file_that_fails_shows_its_own_lines(tmp_path, clis):
    repo = write(tmp_path / "repo", {"shop/bot.py": BOT})
    broken = ASKS_BOT.replace("Bot().reply(question)", "Bot().answer(question)")
    clis.answer = lambda spec: json.dumps({"reason": "It is.", "agents": [PROPOSED], "new_file": broken})
    proposal = json.loads(gg_eval("propose", repo, "--json").stdout)
    said = tried(repo, "--agent", "support", "--proposal", proposal["id"])
    assert said["reason"] == "other" and "'Bot' object has no attribute 'answer'" in said["said"]
    assert "return Bot().answer(question)" in said["details"] and "gg_eval_agent.py" not in os.listdir(repo)
