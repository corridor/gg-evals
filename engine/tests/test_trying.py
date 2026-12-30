import json
import os
import shutil
import sys
import sysconfig
import venv
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gg_eval import agents, own_keys
from gg_eval.cli import app
from gg_eval.failures import IN_THE_AGENT, STOPPED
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
    assert said["ok"] is True and (said["failure"], said["details"], said["models"]) == (None, None, [])
    assert 0.2 <= said["seconds"] < 60
    version = ".".join(map(str, sys.version_info[:3]))
    assert said["python"] == {"path": sys.executable, "version": version, "from": "settings"}
    assert tried(tmp_path, "--agent", "bot", "--question=-héllo")["answer"] == "-HÉLLO"

    result = gg_eval("try", tmp_path, "--agent", "bot", "--question", "hello")
    assert result.exit_code == 0 and result.stdout == "HELLO\n" and "Answered in " in result.stderr


@pytest.mark.parametrize(("length", "cut"), [(20_000, False), (20_001, True)])
def test_a_long_answer_is_cut_and_said_to_be(tmp_path, length, cut):
    said = bot(tmp_path, f"return 'x' * {length}", python=sys.executable)
    assert (len(said["answer"]), said["cut"]) == (20_000, cut)
    result = gg_eval("try", tmp_path, "--agent", "bot")
    assert result.stdout == "x" * 20_000 + "\n"
    assert result.stderr.endswith(" seconds. Only the first 20,000 characters are shown.\n") == cut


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


def their_python(folder: Path) -> Path:
    venv.create(folder, symlinks=sys.platform != "win32")
    return folder / ("Scripts" if sys.platform == "win32" else "bin")


@pytest.mark.parametrize(
    ("theirs", "source", "why"),
    [
        (True, "path", "The project has no .venv, so that is the one on your PATH."),
        (
            False,
            "gg-eval",
            "The project has no .venv and no other Python 3.9 or newer was found, so that is gg-eval's own.",
        ),
    ],
)
def test_says_whose_python_it_was(tmp_path, monkeypatch, theirs, source, why):
    # gg-eval's own is first on PATH, as `uv run` puts it there.
    folders = [Path(sysconfig.get_path("scripts")), *([their_python(tmp_path / "theirs")] if theirs else [])]
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, folders)))
    said = bot(tmp_path, "import made_up")
    assert said["python"]["from"] == source and Path(said["python"]["path"]).parent == folders[-1]
    ran = f" gg-eval ran it with {said['python']['path']}, which is Python {said['python']['version']}. {why}"
    assert said["failure"]["help"].endswith(ran)


def test_gg_evals_own_python_can_be_the_one_on_path(tmp_path, monkeypatch):
    # As when it was installed in it with pip.
    monkeypatch.setattr(sys, "base_prefix", sys.prefix)
    folder = sysconfig.get_path("scripts")
    monkeypatch.setenv("PATH", folder)
    first = next(filter(None, (shutil.which(os.path.join(folder, name)) for name in ("python3", "python"))))
    monkeypatch.setattr(sys, "executable", first)
    python = bot(tmp_path, "return q")["python"]
    assert (python["path"], python["from"]) == (first, "path")


@pytest.mark.parametrize(
    ("code", "reason", "python"),
    [
        ("import made_up.search", STOPPED + "Python can't find the module made_up.", True),
        (
            "raise ImportError('Please run `pip install made-up-search`')",
            STOPPED + "the Python package made-up-search isn't installed.",
            True,
        ),
        ("import os; os.environ['MADE_UP_API_KEY']", STOPPED + "MADE_UP_API_KEY isn't set.", False),
        ("raise ValueError('no')", STOPPED + "ValueError: no", False),
        (
            "return {'answer': q}",
            "gg-eval couldn't run your agent: TypeError: bot:answer returned dict, not text",
            False,
        ),
        ("return ' '", "Your agent ran, and its answer was empty.", False),
        ("import os; os._exit(3)", "Your agent stopped without saying why.", False),
    ],
)
def test_says_why_an_agent_did_not_answer_as_a_run_does(tmp_path, code, reason, python):
    said = bot(tmp_path, code)
    assert (said["ok"], said["answer"], said["failure"]["reason"]) == (False, None, reason)
    # The likely cause can be which Python it was, so then that is said too.
    assert (f" gg-eval ran it with {said['python']['path']}, which is " in said["failure"]["help"]) is python


@pytest.mark.parametrize(
    "code",
    [
        "from typing import MadeUpName",
        "raise TypeError(\"unsupported operand type(s) for |: 'type' and 'NoneType'\")",
        # As an older Python says of one that came later, such as tomllib.
        "raise ModuleNotFoundError(\"No module named 'tomllib'\")",
        "exec('match = = 1')",
    ],
)
def test_says_that_code_may_need_a_newer_python(tmp_path, code):
    said = bot(tmp_path, code)
    assert " Its code may need a newer one. Make a .venv with that, or set `python` in" in said["failure"]["help"]


def test_a_python_that_the_project_does_not_ask_for_is_named(tmp_path):
    write(tmp_path, {"pyproject.toml": '[project]\nname = "x"\nrequires-python = "<3.9"\n'})
    said = bot(tmp_path, "import made_up")
    assert said["failure"]["reason"] == "Your agent's project asks for Python <3.9."
    assert said["failure"]["help"].startswith("gg-eval ran it with ")
    # What it lacks is no matter when the failure is about something else.
    assert "ValueError: no" in bot(tmp_path, "raise ValueError('no')")["failure"]["reason"]


def test_a_python_that_cannot_be_started_is_named(tmp_path):
    said = bot(tmp_path, "return q", python="./gone/python")
    assert said["failure"]["reason"].startswith("Your agent couldn't start: ")
    assert "That is the one that `python` in gg-eval.yaml names." in said["failure"]["help"]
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
    assert "took longer than 1 second to answer, so gg-eval stopped it" in said["failure"]["reason"]


def test_a_key_that_is_only_for_gg_eval_is_said_to_be(tmp_path, monkeypatch):
    monkeypatch.setenv(own_keys.ONLY + "OPENAI_API_KEY", "made-up-key-0123456789")
    said = bot(tmp_path, "import os; os.environ['OPENAI_API_KEY']")
    assert "OPENAI_API_KEY isn't set." in said["failure"]["reason"]
    assert "is for gg-eval's own models, and your agent doesn't get it" in said["failure"]["help"]


def test_warns_first_of_a_key_that_the_agent_lacks(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    code = "if q is None:\n    ChatOpenAI(model='gpt-4.1')\nreturn q"
    assert bot(tmp_path, code)["ok"] is True
    warns = "Its code uses OpenAI, but OPENAI_API_KEY isn't set in your environment or its .env."
    result = gg_eval("try", tmp_path, "--agent", "bot", "--question", "hello")
    assert (result.exit_code, result.stdout) == (0, "hello\n") and result.stderr.startswith(warns)
    (tmp_path / ".env").write_text("OPENAI_API_KEY=made-up\n")
    assert warns not in gg_eval("try", tmp_path, "--agent", "bot").stderr


def test_secrets_are_not_in_what_is_told(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "made-up-key-0123456789")
    said = bot(tmp_path, "import os; raise ValueError('bad: ' + os.environ['OPENAI_API_KEY'])")
    assert "made-up-key" not in json.dumps(said)
    assert said["failure"]["reason"] == "Your agent stopped with an error: ValueError: bad: [OPENAI_API_KEY]"


def test_a_failure_without_json_fails(tmp_path):
    bot(tmp_path, "raise ValueError('no')")
    result = gg_eval("try", tmp_path, "--agent", "bot")
    assert (result.exit_code, result.stdout) == (1, "")
    assert f"{STOPPED}ValueError: no {IN_THE_AGENT}" in result.stderr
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
    assert "selected model (claude-test)" in tried(tmp_path, "--agent", "claude")["failure"]["reason"]
    clis.answer = lambda spec: {"error": "You've hit your usage limit."}
    failure = {"reason": "Claude Code: You've hit your usage limit.", "help": None}
    assert tried(tmp_path, "--agent", "claude")["failure"] == failure
    clis.signed_in = {"claude": False}
    said = tried(tmp_path, "--agent", "claude")
    assert said["ok"] is False and "Claude Code isn't signed in" in said["failure"]["reason"]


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
    assert "'Bot' object has no attribute 'answer'" in said["failure"]["reason"]
    assert "return Bot().answer(question)" in said["details"] and "gg_eval_agent.py" not in os.listdir(repo)
