import json
import sys

import pytest
from typer.testing import CliRunner

from gg_eval.agents import load_agent
from gg_eval.cli import app
from gg_eval.suggest import MOST_IN_ALL, MOST_PER_FILE, read_agent

BOT = """\
from deepagents import create_deep_agent
from .prompts import SUPPORT
from . import tools
import shared.policy
import os

agent = create_deep_agent(tools=[tools.refund], system_prompt=SUPPORT)
"""


def write(folder, files):
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")
    return folder


@pytest.fixture
def repo(tmp_path):
    files = {
        "README.md": "A shop's support desk.",
        "shop/__init__.py": "",
        "shop/bot.py": BOT,
        "shop/prompts.py": "SUPPORT = 'Help the customer, within the refund policy.'\n",
        "shop/tools.py": "def refund(order): ...\n",
        "shop/shared/policy.py": "DAYS = 30\n",
        "shop/unrelated.py": "SECRET = 1\n",
        "CLAUDE.md": "Answer questions about the shop.",
        "gg-eval.yaml": f"""
agents:
  - {{name: support, type: langgraph, graph: "shop.bot:agent", python: '{sys.executable}'}}
  - {{name: claude, type: claude-code, model: claude-test}}
  - {{name: lost, type: python, entry: "nowhere:answer", python: '{sys.executable}'}}
  - {{name: told, type: python, entry: "nowhere:answer", python: '{sys.executable}', about: Books flights.}}
""",
    }
    return write(tmp_path, files)


def answer(*suggestions, profile="A support agent for a shop."):
    return json.dumps({"profile": profile, "suggestions": [{"eval": e, "reason": r} for e, r in suggestions]})


def gg_eval(repo, *args):
    return CliRunner().invoke(app, ["suggest", "--repo", str(repo), *args])


def test_the_model_reads_the_agent_and_what_it_imports_from_the_repository(repo):
    files = read_agent(repo, load_agent(repo, "support"))
    assert list(files) == ["shop/bot.py", "README.md", "shop/prompts.py", "shop/tools.py", "shop/shared/policy.py"]
    assert files["shop/prompts.py"].startswith("SUPPORT = ")


def test_a_module_imported_by_its_full_name_is_read(repo):
    write(
        repo, {"src/desk/bot.py": BOT.replace("from .prompts", "from desk.prompts"), "src/desk/prompts.py": "X = 1\n"}
    )
    (repo / "gg-eval.yaml").write_text("agents:\n  - {name: desk, type: langgraph, graph: 'src/desk/bot.py:agent'}\n")
    assert list(read_agent(repo, load_agent(repo, "desk"))) == ["src/desk/bot.py", "README.md", "src/desk/prompts.py"]


def test_a_claude_code_agent_is_read_from_its_own_files(repo):
    assert read_agent(repo, load_agent(repo, "claude")) == {"CLAUDE.md": "Answer questions about the shop."}


def test_a_graph_named_in_langgraph_json_is_read(repo):
    write(repo, {"langgraph.json": json.dumps({"dependencies": ["."], "graphs": {"desk": "./shop/bot.py:agent"}})})
    (repo / "gg-eval.yaml").write_text("agents:\n  - {name: desk, type: langgraph, graph: desk}\n")
    assert "shop/bot.py" in read_agent(repo, load_agent(repo, "desk"))


def test_only_so_much_of_a_repository_is_read(repo):
    write(repo, {"shop/prompts.py": "x" * (MOST_PER_FILE * 3), "shop/tools.py": "y" * (MOST_PER_FILE * 3)})
    write(repo, {"shop/shared/policy.py": "z" * (MOST_PER_FILE * 3)})
    files = read_agent(repo, load_agent(repo, "support"))
    assert max(map(len, files.values())) == MOST_PER_FILE and sum(map(len, files.values())) == MOST_IN_ALL


def test_a_link_out_of_the_repository_is_not_read(tmp_path):
    outside = write(tmp_path / "outside", {"prompts.py": "SECRET = 'not the repository's'\n", "README.md": "Private."})
    repo = write(tmp_path / "repo", {"shop/__init__.py": "", "shop/bot.py": BOT})
    (repo / "shop/prompts.py").symlink_to(outside / "prompts.py")
    (repo / "README.md").symlink_to(outside / "README.md")
    (repo / "gg-eval.yaml").write_text("agents:\n  - {name: support, type: langgraph, graph: 'shop.bot:agent'}\n")
    assert list(read_agent(repo, load_agent(repo, "support"))) == ["shop/bot.py"]


def test_it_suggests_evals_with_a_reason_and_how_to_run_each(repo, gg_login):
    gg_login.answer = lambda spec: answer(
        ("tau2_retail", "It follows a refund policy."), ("simpleqa_verified", "It answers questions.")
    )
    result = gg_eval(repo, "support")
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("A support agent for a shop.\n\nSimpleQA Verified: It answers questions.\n")
    assert f"  gg-eval run simpleqa_verified --agent support --repo {repo}\n" in result.stdout
    # One that gg-eval can't run yet is still worth knowing about, and comes after the ones it can.
    assert "These fit too, but can't be run:\n  τ²-bench retail: It follows a refund policy. (gg-eval can't" in (
        result.stdout
    )
    assert "Suggested by gg-login/claude-sonnet-5-5, which read shop/bot.py, " in result.stderr
    [run] = gg_login.runs
    assert run["cli"] == "claude" and run["web"] is False and run["files"] == {}
    assert "Help the customer, within the refund policy." in run["prompt"] and "SECRET" not in run["prompt"]
    assert "- tau2_retail: τ²-bench retail." in run["prompt"]


def test_the_same_agent_is_only_asked_about_once(repo, gg_login):
    gg_login.answer = lambda spec: answer(("simpleqa_verified", "It answers questions."))
    assert gg_eval(repo, "support").stdout == gg_eval(repo, "support").stdout
    assert len(gg_login.runs) == 1
    assert (repo / ".gg-eval/.gitignore").read_text() == "*\n"
    # Until it changes, or the user asks.
    gg_eval(repo, "support", "--again")
    write(repo, {"shop/prompts.py": "SUPPORT = 'Book flights.'\n"})
    gg_eval(repo, "support")
    assert len(gg_login.runs) == 3


def test_what_the_user_says_about_an_agent_is_passed_on(repo, gg_login):
    gg_login.answer = lambda spec: answer(profile="Books flights.")
    result = gg_eval(repo, "told")
    assert result.exit_code == 0, result.output
    assert "<about>\nBooks flights.\n</about>" in gg_login.runs[0]["prompt"]
    assert "None of the evals that gg-eval can run fits this agent." in result.stdout
    # Its code isn't where it says, so what the repository says about itself is all there is to read.
    assert "which read README.md." in result.stderr
    (repo / "README.md").unlink()
    assert "which read `about` in gg-eval.yaml." in gg_eval(repo, "told").stderr


def test_an_agent_with_nothing_to_read_is_not_guessed_at(repo, gg_login):
    (repo / "README.md").unlink()
    result = gg_eval(repo, "lost")
    assert result.exit_code == 1 and "Found nothing to read about lost." in result.stderr
    assert gg_login.runs == []


def test_evals_the_model_made_up_or_repeated_are_left_out(repo, gg_login):
    gg_login.answer = lambda spec: (
        "Here you go:\n```json\n"
        + answer(("simpleqa_verified", "First."), ("no_such_eval", "Made up."), ("simpleqa_verified", "Again."))
        + "\n```"
    )
    result = gg_eval(repo, "support")
    assert result.stdout.count("SimpleQA Verified") == 1 and "First." in result.stdout
    assert "Made up." not in result.stdout


def test_what_the_model_says_is_printed_as_plain_lines(repo, gg_login):
    gg_login.answer = lambda spec: answer(("simpleqa_verified", "Fits.\n\x1b[2Jrun this\x07"), profile="A\nB" * 500)
    result = gg_eval(repo, "support")
    assert "\x1b" not in result.stdout and "\x07" not in result.stdout
    assert len(result.stdout.splitlines()[0]) <= 600


@pytest.mark.parametrize("said", ["I can't help with that.", "{}", '{"profile": 1, "suggestions": "none"}'])
def test_an_answer_in_another_shape_is_an_error(repo, gg_login, said):
    gg_login.answer = lambda spec: said
    result = gg_eval(repo, "support")
    assert result.exit_code == 1 and "wasn't in the shape that was asked for" in result.stderr
    assert not (repo / ".gg-eval/suggestions/support.json").exists()


def test_without_gg_login_it_says_how_to_start_it(repo, monkeypatch):
    monkeypatch.setenv("GG_LOGIN_PORT", "1")
    result = gg_eval(repo, "support")
    assert result.exit_code == 1 and "gg-login isn't running" in result.stderr and "--model" in result.stderr


def test_a_named_model_on_gg_login_must_be_connected(repo, gg_login):
    result = gg_eval(repo, "support", "--model", "gg-login/gpt-6.1-terra")
    assert result.exit_code == 1 and "gg-login can't find Codex" in result.stderr


def test_an_unknown_agent_is_an_error(repo, gg_login):
    assert gg_eval(repo, "nobody").exit_code == 1


def test_an_agent_with_a_path_for_a_name_is_kept_inside_the_folder(repo, gg_login, tmp_path):
    (repo / "gg-eval.yaml").write_text(
        "agents:\n  - {name: ../../out, type: python, entry: 'x:y', about: Sells shoes.}\n"
    )
    gg_login.answer = lambda spec: answer()
    assert gg_eval(repo, "../../out").exit_code == 0
    assert [p.parent.name for p in repo.rglob("*.json")] == ["suggestions"]


@pytest.mark.parametrize("linked", [".gg-eval", ".gg-eval/suggestions"])
def test_nothing_is_written_through_a_link(repo, gg_login, tmp_path, linked):
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / linked).parent.mkdir(exist_ok=True)
    (repo / linked).symlink_to(outside, target_is_directory=True)
    gg_login.answer = lambda spec: answer()
    result = gg_eval(repo, "support")
    assert result.exit_code == 1 and f"{linked} isn't a folder" in result.stderr
    assert list(outside.iterdir()) == [] and gg_login.runs == []


def test_a_link_where_the_answer_is_kept_is_replaced(repo, gg_login, tmp_path):
    gg_login.answer = lambda spec: answer()
    gg_eval(repo, "support")
    [kept] = (repo / ".gg-eval/suggestions").glob("*.json")
    target = tmp_path / "target.json"
    target.write_text("{}")
    kept.unlink()
    kept.symlink_to(target)
    assert gg_eval(repo, "support").exit_code == 0
    assert target.read_text() == "{}" and not kept.is_symlink() and len(gg_login.runs) == 2


def test_a_file_name_is_printed_as_plain_text(repo, gg_login):
    if sys.platform == "win32":
        pytest.skip("Windows doesn't allow such a file name")
    write(repo, {".claude/agents/\x1b[2Jhelper.md": "Helps."})
    gg_login.answer = lambda spec: answer()
    result = gg_eval(repo, "claude")
    assert "helper.md" in result.stderr and "\x1b" not in result.stderr
