import importlib
import json
import os
import sys
from dataclasses import replace

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import claude_codex
from gg_eval import run as run_module
from gg_eval.cli import app


# Made up for these tests: the eval's own questions must not be in this repository.
def small_eval(_grader: str) -> Task:
    samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 4)]
    return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())


@pytest.fixture(autouse=True)
def use_small_eval(monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    n = int(q.split()[2])\n    return str(n + n)\n")
    (tmp_path / "broken.py").write_text("def answer(q):\n    raise RuntimeError('no key')\n")
    (tmp_path / "CLAUDE.md").write_text("Be brief.")
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
  - {{name: broken, type: python, entry: "broken:answer", python: '{sys.executable}'}}
  - {{name: claude, type: claude-code, model: claude-test}}
""")
    return tmp_path


def gg_eval(repo, *args):
    return CliRunner().invoke(app, ["run", "simpleqa_verified", "--repo", str(repo), *args])


def test_python_agent_graded_by_claude_code(repo, clis):
    result = gg_eval(repo, "--agent", "bot")
    assert result.exit_code == 0, result.output
    assert "3 of 3 correct, 0 wrong, 0 not attempted" in result.output
    assert "only a first look" in result.output
    assert "meant for agents without web search" in result.output
    # 15 tokens a call, 3 calls, and the eval has 1,000 tasks.
    assert "Tokens: agent not reported, grader 45\n" in result.output
    assert "All 1,000 tasks would take about 15,000 tokens for grading." in result.output
    assert len(clis.runs) == 3
    assert (repo / ".gg-eval/.gitignore").read_text() == "*\n"


def test_claude_code_agent_gets_its_own_files(repo, clis):
    def grading(spec: dict) -> bool:
        return spec["model"] != "claude-test"

    clis.answer = lambda spec: "B" if grading(spec) else "7"
    result = gg_eval(repo, "--agent", "claude")
    assert "0 of 3 correct, 3 wrong" in result.output
    assert "Tokens: agent 45, grader 45\n" in result.output
    assert "All 1,000 tasks would take about 30,000 tokens." in result.output
    asked = [r for r in clis.runs if not grading(r)]
    graded = [r for r in clis.runs if grading(r)]
    assert [r["files"] for r in asked] == [{"CLAUDE.md": "Be brief."}] * 3
    assert [r["files"] for r in graded] == [{}] * 3
    # The agent works with its tools, and the grader only reads.
    assert ["--tools" in r["args"] for r in [*asked, *graded]] == [False] * 3 + [True] * 3
    assert len({r["folder"] for r in clis.runs}) == 6


def test_limit_picks_the_same_tasks_every_time(repo, clis):
    for _ in range(2):
        gg_eval(repo, "--agent", "claude", "--limit", "1")
    first, _, second, _ = clis.runs
    assert first["prompt"] == second["prompt"]


def test_full_and_limit_together_are_refused(repo, clis):
    result = gg_eval(repo, "--agent", "bot", "--full", "--limit", "1")
    assert result.exit_code == 2
    assert clis.runs == []


def test_the_users_own_ignore_rules_are_kept(repo, clis):
    (repo / ".gg-eval").mkdir()
    (repo / ".gg-eval/.gitignore").write_text("logs\n")
    assert gg_eval(repo, "--agent", "bot").exit_code == 0
    assert (repo / ".gg-eval/.gitignore").read_text() == "logs\n"


def test_no_estimate_when_some_tasks_failed(repo, clis):
    failed = {"error": "Usage limit reached"}
    clis.answer = lambda spec: failed if "What is 2" in spec["prompt"] else "A"
    result = gg_eval(repo, "--agent", "bot")
    assert "2 of 2 correct" in result.output
    assert "would take" not in result.output


def test_agent_tokens_count_when_grading_fails(repo, clis):
    failed = {"error": "Usage limit reached"}
    clis.answer = lambda spec: "4" if spec["model"] == "claude-test" else failed
    assert "Tokens: agent 45, grader 0\n" in gg_eval(repo, "--agent", "claude").output


def test_failed_tasks_are_reported_and_not_graded(repo, clis):
    result = gg_eval(repo, "--agent", "broken")
    assert result.exit_code == 1
    assert "No score, as no task was graded.\n" in result.output
    # Which only mean something with a score.
    for said in ("0 of 0 correct", "would take", "Fewer than", "published", "differs"):
        assert said not in result.output
    assert "3 tasks failed and were not graded." in result.output
    assert "Your agent stopped with an error: RuntimeError: no key\n" in result.output
    assert "Traceback" not in result.output and "AgentError" not in result.output
    assert clis.runs == []


def test_an_agents_secrets_are_left_out_of_its_errors(repo, clis, monkeypatch):
    import json
    import zipfile

    key = "made-up-key-0123456789"
    monkeypatch.setenv("MADE_UP_API_KEY", key)
    (repo / "tells.py").write_text("import os\ndef answer(q):\n    raise RuntimeError(os.environ['MADE_UP_API_KEY'])\n")
    with (repo / "gg-eval.yaml").open("a") as f:
        f.write(f"  - {{name: tells, type: python, entry: 'tells:answer', python: '{sys.executable}'}}\n")
    result = gg_eval(repo, "--agent", "tells", "--json")
    run = json.loads(result.stdout)
    assert "RuntimeError: [MADE_UP_API_KEY]" in run["errors"][0]
    assert key not in result.output
    with zipfile.ZipFile(run["log"]) as log:
        assert all(key.encode() not in log.read(name) for name in log.namelist())


def test_an_empty_answer_is_still_graded(repo, clis):
    clis.answer = lambda spec: "" if spec["model"] == "claude-test" else "C"
    assert "3 not attempted" in gg_eval(repo, "--agent", "claude").output


def test_claude_codes_own_error_is_shown(repo, clis):
    clis.answer = lambda spec: {"error": "Usage limit reached"}
    result = gg_eval(repo, "--agent", "claude")
    assert result.exit_code == 1
    assert "Usage limit reached" in result.output


def test_says_when_claude_code_is_missing(repo, clis):
    clis.found = ["codex"]
    assert "can't find Claude Code." in gg_eval(repo, "--agent", "claude").output
    assert "can't find Claude Code." in gg_eval(repo, "--agent", "bot", "--grader", "claude-code/sonnet").output


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("gg-login/claude-sonnet-5-5", "claude-code/claude-sonnet-5-5"),
        ("gg-login/gpt-6.1-terra", "codex/gpt-6.1-terra"),
    ],
)
def test_the_name_a_model_had_before_starts_nothing(repo, clis, old, new):
    clis.found = ["claude", "codex"]
    result = gg_eval(repo, "--agent", "bot", "--grader", old)
    assert result.exit_code == 1 and f"so {old} is called {new}." in result.output
    assert clis.runs == [] and not (repo / ".gg-eval").exists()


def test_a_claude_code_agent_on_a_model_with_an_odd_name_starts_nothing(repo, clis):
    (repo / "gg-eval.yaml").write_text("agents:\n  - {name: odd, type: claude-code, model: 'sonnet & calc'}\n")
    result = gg_eval(repo, "--agent", "odd")
    assert result.exit_code == 1 and "'sonnet & calc' isn't the name of a model" in result.output
    assert clis.runs == []


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_a_run_says_when_its_agent_couldnt_run_commands(repo, clis, monkeypatch, platform):
    monkeypatch.setattr(claude_codex, "PLATFORM", platform)
    clis.answer = lambda spec: "A"
    said = "On Windows a Claude Code agent can't run commands"
    assert (said in gg_eval(repo, "--agent", "claude", "--limit", "1").output) is (platform == "win32")
    # Not for an agent of another kind, which Claude Code only grades.
    assert said not in gg_eval(repo, "--agent", "bot", "--limit", "1").output
    # As it was where it ran, both kept and read from its log.
    monkeypatch.setattr(claude_codex, "PLATFORM", "linux")
    for _ in range(2):
        notes = {run.agent: run.note or "" for run in run_module.results(repo)}
        assert (said in notes["claude"], said in notes["bot"]) == (platform == "win32", False)
        for kept in (repo / ".gg-eval/results").glob("*.json"):
            kept.unlink()


def test_says_when_claude_code_is_signed_out(repo, clis):
    clis.signed_in["claude"] = False
    result = gg_eval(repo, "--agent", "bot")
    assert result.exit_code == 1 and "Claude Code isn't signed in. Run `claude` in a terminal" in result.output
    assert "--grader openai/gpt-4.1-2025-04-14" in result.output and "jane" not in result.output
    assert clis.runs == []


def test_codex_grades_when_claude_code_is_missing(repo, clis):
    clis.found = ["codex"]
    result = gg_eval(repo, "--agent", "bot")
    assert result.exit_code == 0, result.output
    assert "3 of 3 correct" in result.output
    assert "Graded by codex/gpt-6.1-terra." in result.output
    assert "grader 45\n" in result.output
    assert {(r["cli"], r["model"]) for r in clis.runs} == {("codex", "gpt-6.1-terra")}


def test_claude_code_grades_when_both_are_installed(repo, clis):
    clis.found = ["claude", "codex"]
    assert "Graded by claude-code/claude-sonnet-5-5." in gg_eval(repo, "--agent", "bot").output


def says_model(name: str, **more) -> dict:
    return {"type": "assistant", "message": {"model": name, "content": []}, **more}


def listed(repo) -> list[tuple]:
    """The runs as they are kept, and then as their logs alone say them."""
    from_kept = [(r.grader, r.agent_model, r.note) for r in run_module.results(repo)]
    for kept in (repo / ".gg-eval/results").glob("*.json"):
        kept.unlink()
    from_logs = [(r.grader, r.agent_model, r.note) for r in run_module.results(repo)]
    assert from_kept == from_logs
    return from_logs


def test_a_result_has_the_model_that_really_ran(repo, clis):
    result = gg_eval(repo, "--agent", "claude", "--limit", "1", "--grader", "claude-code/opus")
    assert "Graded by claude-code/claude-opus-5-6." in result.output
    # What it was asked for is what Claude Code was started with.
    assert [r["model"] for r in clis.runs] == ["claude-test", "opus"]
    [(grader, agent, _)] = listed(repo)
    assert (grader, agent) == ("claude-code/claude-opus-5-6", "claude-test")
    # The other way to say it is for agents that choose in their own code.
    assert run_module.results(repo)[0].agent_models is None


def test_a_model_is_the_one_whose_message_was_the_answer(repo, clis):
    clis.steps = lambda spec: [
        says_model("claude-first"),
        says_model("claude-sonnet-5-5-20260901"),
        # A subagent's, and one that Claude Code wrote itself.
        says_model("claude-haiku-5-5", parent_tool_use_id="t"),
        says_model("<synthetic>"),
    ]
    gg_eval(repo, "--agent", "claude", "--limit", "1")
    [(grader, agent, _)] = listed(repo)
    # As Claude Code says it, whatever each was asked for.
    assert (grader, agent) == ("claude-code/claude-sonnet-5-5-20260901", "claude-sonnet-5-5-20260901")


def test_a_run_on_two_models_says_so(repo, clis):
    def steps(spec: dict) -> list[dict]:
        moved = spec["model"] == "sonnet" and "What is 3" in spec["prompt"]
        return [says_model("claude-sonnet-5-7" if moved else "claude-sonnet-5-6")]

    clis.steps = steps
    gg_eval(repo, "--agent", "bot", "--grader", "claude-code/sonnet")
    [(grader, _, note)] = listed(repo)
    assert grader == "claude-code/claude-sonnet-5-6"
    assert note.endswith("The grader ran on more than one model: claude-sonnet-5-6 (2), claude-sonnet-5-7 (1).")


def test_the_user_chooses_the_model_of_an_agent_that_names_none(repo, clis):
    with (repo / "gg-eval.yaml").open("a") as f:
        f.write("  - {name: open, type: claude-code}\n")
    for args, asked, ran in (([], "sonnet", "claude-sonnet-5-6"), (["opus"], "opus", "claude-opus-5-6")):
        clis.runs.clear()
        chosen = [f"--agent-model={name}" for name in args]
        result = gg_eval(repo, "--agent", "open", "--limit", "1", "--grader", "mockllm/model", *chosen)
        assert result.exit_code == 0, result.output
        assert [r["model"] for r in clis.runs] == [asked]
        assert run_module.results(repo)[0].agent_model == ran


@pytest.mark.parametrize(
    ("agent", "model", "said"),
    [
        ("claude", "opus", "claude runs on claude-test, as gg-eval.yaml says. Leave out --agent-model."),
        ("bot", "opus", "bot chooses its model in its own code. Leave out --agent-model."),
        ("open", "sonnet & calc", "'sonnet & calc' isn't the name of a model"),
        ("open", "", "--agent-model is empty. Name a model, such as opus, or leave it out."),
        ("claude", " ", "--agent-model is empty."),
        ("bot", "", "--agent-model is empty."),
    ],
)
def test_a_model_that_an_agent_cant_be_given_starts_nothing(repo, clis, agent, model, said):
    with (repo / "gg-eval.yaml").open("a") as f:
        f.write("  - {name: open, type: claude-code}\n")
    result = gg_eval(repo, "--agent", agent, "--agent-model", model)
    assert result.exit_code == 1 and said in result.output and clis.runs == []


def test_an_agent_whose_model_is_empty_starts_nothing(repo, clis):
    with (repo / "gg-eval.yaml").open("a") as f:
        f.write('  - {name: open, type: claude-code, model: ""}\n')
    result = gg_eval(repo, "--agent", "open")
    assert result.exit_code == 1 and clis.runs == []
    assert "open has an empty model in gg-eval.yaml. Name one, such as opus, or take the line out" in result.output


def test_offers_an_api_key_when_neither_is_installed(repo):
    result = gg_eval(repo, "--agent", "bot")
    assert result.exit_code == 1
    assert "can't find Claude Code or Codex" in result.output
    assert "--grader openai/gpt-4.1-2025-04-14" in result.output


def test_another_grader_needs_neither(repo):
    result = gg_eval(repo, "--agent", "bot", "--grader", "mockllm/model")
    assert result.exit_code == 0, result.output
    assert "0 of 3 correct, 0 wrong, 3 not attempted" in result.output


@pytest.mark.parametrize("eval_id", ["simpleqa_verified", "browse_comp"])
def test_a_grader_with_no_api_key_is_an_error_in_plain_words(repo, monkeypatch, eval_id):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # The package has a function of the same name, which hides the module from an ordinary import.
    monkeypatch.setattr(importlib.import_module("inspect_evals.browse_comp.browse_comp"), "download", lambda *a: None)
    args = ["run", eval_id, "--repo", str(repo), "--agent", "bot", "--grader", "openai/gpt-4.1-2025-04-14"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert "openai/gpt-4.1-2025-04-14 can't grade: " in result.output and "OPENAI_API_KEY" in result.output


def test_recommends_the_published_grader_only_when_another_was_used(repo, monkeypatch, clis):
    recommendation = "To compare with the published results, use their grader"
    output = gg_eval(repo, "--agent", "bot").output
    assert recommendation in output
    assert "--grader openai/gpt-4.1-2025-04-14\n" in output
    published = run_module.find_eval("simpleqa_verified").model_copy(update={"published_grader": "mockllm/model"})
    monkeypatch.setattr(run_module, "find_eval", lambda _: published)
    assert recommendation not in gg_eval(repo, "--agent", "bot", "--grader", "mockllm/model").output


def test_an_eval_that_cannot_run_yet(repo):
    result = CliRunner().invoke(app, ["run", "agent_bench_os", "--repo", str(repo), "--agent", "bot"])
    assert result.exit_code == 1
    assert "gg-eval can't run AgentBench OS yet." in result.output


@pytest.mark.parametrize("linked", [".gg-eval", ".gg-eval/logs"])
def test_logs_are_not_written_through_a_link(repo, clis, tmp_path_factory, linked):
    if sys.platform == "win32":
        pytest.skip("links need a permission on Windows")
    outside = tmp_path_factory.mktemp("outside")
    (repo / linked).parent.mkdir(exist_ok=True)
    (repo / linked).symlink_to(outside, target_is_directory=True)
    result = gg_eval(repo, "--agent", "bot")
    assert result.exit_code == 1 and f"{linked} isn't a folder" in result.output
    assert list(outside.iterdir()) == []


def test_logs_are_left_out_of_git_even_with_the_users_own_gitignore(repo, clis):
    (repo / ".gg-eval").mkdir()
    (repo / ".gg-eval/.gitignore").write_text("*.tmp\n")
    assert gg_eval(repo, "--agent", "bot").exit_code == 0
    assert (repo / ".gg-eval/.gitignore").read_text() == "*.tmp\n"
    assert (repo / ".gg-eval/logs/.gitignore").read_text() == "*\n"


def test_a_log_folder_that_cannot_be_written_to_is_an_error_in_plain_words(repo, clis):
    if sys.platform == "win32" or os.geteuid() == 0:
        pytest.skip("the folder can be written to all the same")
    (repo / ".gg-eval/logs").mkdir(parents=True)
    (repo / ".gg-eval/logs").chmod(0o555)
    try:
        result = gg_eval(repo, "--agent", "bot")
    finally:
        (repo / ".gg-eval/logs").chmod(0o755)
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert "gg-eval can't write to .gg-eval/logs" in result.output


KEY = "sk-made-up-0123456789"
GRAPHS = {"graphs": {"main": "bot.py:graph"}}


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        (
            json.dumps(GRAPHS | {"env": {"BOT_KEY": [KEY]}}),
            "`env` has to be the path of a .env file, or each variable's name with its value as text.",
        ),
        (
            json.dumps({"graphs": {"main": {"file": KEY}}, "dependencies": KEY}),
            "`graphs` has to be each graph's name with path/to/file.py:variable, or with an object that has that as"
            " `path`. `dependencies` has to be a list of folders and packages.",
        ),
        (f'{{"env": {{"BOT_KEY": "{KEY}"}},}}', "it isn't valid JSON (trailing comma at line 1 column 46)."),
        (json.dumps([KEY]), "it has to be an object with `graphs` in it."),
        (json.dumps(GRAPHS | {"env": {"BOT_KEY": KEY}}) + " " * 1_000_000, "it is over 1 MB."),
    ],
)
def test_a_mistake_in_langgraph_json_is_told_without_what_is_in_it(repo, clis, text, wrong):
    (repo / "app").mkdir()
    (repo / "app/langgraph.json").write_text(text, encoding="utf-8")
    agent = f"{{name: graph, type: langgraph, graph: main, folder: app, python: '{sys.executable}'}}"
    (repo / "gg-eval.yaml").write_text(f"agents: [{agent}]", encoding="utf-8")
    said = f"Can't read app/langgraph.json: {wrong}\n"
    ran = gg_eval(repo, "--agent", "graph")
    assert (ran.exit_code, ran.output) == (1, said)
    tried = CliRunner().invoke(app, ["try", "--agent", "graph", "--repo", str(repo)])
    assert (tried.exit_code, tried.output) == (1, said)
    assert said.strip() in CliRunner().invoke(app, ["find", "--repo", str(repo)]).output
    # Nor in what is kept of it.
    assert KEY not in CliRunner().invoke(app, ["results", "--json", "--repo", str(repo)]).output
    kept = [path for path in repo.rglob("*") if path.is_file() and path.name != "langgraph.json"]
    assert not any(KEY.encode() in path.read_bytes() for path in kept)


def test_a_graphs_name_that_could_be_a_key_isnt_shown(repo, clis):
    (repo / "langgraph.json").write_text(json.dumps({"graphs": {KEY: "bot.py:a", "web": "bot.py:b"}}))
    (repo / "gg-eval.yaml").write_text("agents: [{name: graph, type: langgraph, graph: main}]")
    said = gg_eval(repo, "--agent", "graph").output
    assert said == "No graph called main in langgraph.json. It has: web.\n"
