"""How Claude Code and Codex are found, run and stopped, and how their answers are read."""

import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import anyio
import psutil
import pytest

from gg_eval import claude_codex
from gg_eval.claude_codex import CLIS, CliError, _claude_answer, _codex_answer, ask


def claude(usage: object) -> list[dict]:
    return [{"type": "result", "result": "A", "usage": usage}]


def codex(usage: object) -> list[dict]:
    return [
        {"type": "item.completed", "item": {"type": "agent_message", "text": "A"}},
        {"type": "turn.completed", "usage": usage},
    ]


@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": -5, "output_tokens": 2},
        {"input_tokens": 10**401, "output_tokens": 2},
        {"input_tokens": math.inf, "output_tokens": 2},
        {"input_tokens": "3", "output_tokens": 2},
        {"input_tokens": True, "output_tokens": 2},
        "lots",
    ],
)
def test_counts_that_cant_be_counts_leave_the_usage_out(usage):
    claude_answer, codex_answer = _claude_answer(claude(usage)), _codex_answer(codex(usage))
    assert claude_answer is not None and codex_answer is not None
    assert (claude_answer.text, claude_answer.usage, codex_answer.usage) == ("A", None, None)


def test_more_cached_tokens_than_were_sent_leave_codexs_usage_out():
    answer = _codex_answer(codex({"input_tokens": 3, "cached_input_tokens": 10, "output_tokens": 2}))
    assert answer is not None and answer.usage is None


def test_counts_that_could_be_counts_are_added_up():
    answer = _claude_answer(claude({"input_tokens": 3, "output_tokens": 2, "cache_read_input_tokens": 10}))
    assert answer is not None and answer.usage is not None
    assert (answer.usage.total_tokens, answer.usage.input_tokens_cache_read) == (15, 10)
    answer = _claude_answer(claude(None))
    assert answer is not None and answer.usage is not None and answer.usage.total_tokens == 0


CLAUDE = "claude-sonnet-5-5"


def asked(prompt: str = "Q", *, cli: str = "claude", model: str = CLAUDE, **more) -> claude_codex.Answer:
    async def once() -> claude_codex.Answer:
        return await ask(prompt, cli=cli, model=model, **more)

    return anyio.run(once)


def left_in_temp() -> set[str]:
    return {name for name in os.listdir(tempfile.gettempdir()) if name.startswith(claude_codex.FOLDER_PREFIX)}


def gone(pids: list[int], seconds: float = 10) -> bool:
    """Whether every process has ended, given a while to."""
    end = time.monotonic() + seconds
    while alive := [pid for pid in pids if psutil.pid_exists(pid) and not _zombie(pid)]:
        if time.monotonic() > end:
            for pid in alive:
                psutil.Process(pid).kill()
            return False
        time.sleep(0.05)
    return True


def _zombie(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.Error:
        return True


@pytest.fixture(autouse=True)
def nothing_is_left():
    before = left_in_temp()
    yield
    assert left_in_temp() <= before


def test_claude_code_gets_its_arguments_and_the_prompt_on_stdin(clis):
    assert asked("What?\n& é", files={"CLAUDE.md": b"Be brief."}).text == "A"
    [run] = clis.runs
    settings = {"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False}}
    at = run["args"].index("--settings") + 1
    assert json.loads(run["args"][at]) == settings
    assert [*run["args"][:at], *run["args"][at + 1 :]] == [
        *("-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--model", CLAUDE),
        *("--permission-mode", "acceptEdits", "--settings", "--setting-sources", "project", "--strict-mcp-config"),
        *("--disallowedTools", "WebFetch,WebSearch"),
    ]
    assert (run["prompt"], run["files"]) == ("What?\n& é", {"CLAUDE.md": "Be brief."})
    asked(web=True)
    assert clis.runs[1]["args"] == run["args"][:-2]


def test_codex_gets_its_arguments_and_the_prompt_on_stdin(clis):
    clis.found = ["codex"]
    answer = asked("What?", cli="codex", model="gpt-6.1-terra", web=True)
    assert answer.text == "A" and answer.usage is not None and answer.usage.total_tokens == 15
    asked(cli="codex", model="gpt-6.1-terra")
    exec_ = [
        *("exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "-c", 'approval_policy="never"'),
        *("-m", "gpt-6.1-terra", "--sandbox", "workspace-write", "-"),
    ]
    assert [run["args"] for run in clis.runs] == [["--search", *exec_], exec_]
    assert clis.runs[0]["prompt"] == "What?"


def test_only_the_variables_on_the_list_are_passed_on(clis, monkeypatch, tmp_path):
    clis.found = ["claude", "codex"]
    kept_out = [
        *("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
        *("CODEX_API_KEY", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "AWS_SECRET_ACCESS_KEY"),
        *("CLAUDECODE", "NODE_OPTIONS", "GITHUB_TOKEN", "MADE_UP"),
    ]
    passed_on = ["HTTPS_PROXY", "NODE_EXTRA_CA_CERTS", "LC_ALL"]
    own = {"claude": ["CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN"], "codex": ["CODEX_HOME"]}
    for name in [*kept_out, *passed_on, *own["claude"], *own["codex"]]:
        monkeypatch.setenv(name, "made-up")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("PATH", os.pathsep.join([os.environ["PATH"], "relative", str(Path(sys.executable).parent)]))
    asked()
    asked(cli="codex", model="gpt-6.1-terra")
    for run, other in zip(clis.runs, ("codex", "claude"), strict=True):
        env = run["env"]
        assert {*passed_on, *own[run["cli"]], "PATH"} <= set(env)
        assert not set(env) & {*kept_out, *own[other], "VIRTUAL_ENV"}
        allowed = claude_codex.PASSED_ON | CLIS[run["cli"]].passed_on | {"LC_ALL"}
        if sys.platform == "win32":
            # And what cmd.exe sets by itself.
            allowed |= claude_codex.PASSED_ON_WINDOWS | {"PROMPT"}
        # What the shell, macOS or the launcher of Python sets by itself in any program.
        added = {name for name in env if name.startswith(("_", "UV_INTERNAL_"))} | {"PWD", "OLDPWD", "SHLVL"}
        assert set(env) <= allowed | added
        folders = env["PATH"].split(os.pathsep)
        assert "relative" not in folders
        # gg-eval's own Python environment, which is what the tests run in too.
        assert sys.prefix == sys.base_prefix or str(Path(sys.executable).parent) not in folders


def test_each_run_has_a_private_folder_outside_the_repository(clis, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = []
    clis.answer = lambda spec: seen.append(os.stat(spec["folder"]).st_mode & 0o777) or "A"
    asked(files={".claude/skills/a/SKILL.md": b"x"})
    asked()
    first, second = (Path(run["folder"]) for run in clis.runs)
    assert first != second and first.parent == Path(tempfile.gettempdir()).resolve()
    assert clis.runs[0]["files"] == {".claude/skills/a/SKILL.md": "x"} and clis.runs[1]["files"] == {}
    assert not first.exists() and not second.exists()
    if sys.platform != "win32":
        assert seen == [0o700, 0o700]


@pytest.mark.parametrize("name", ["../x", "a/../../x", "/x", "", "."])
def test_a_file_outside_the_folder_is_refused(clis, name):
    with pytest.raises(CliError, match="isn't a path inside"):
        asked(files={name: b"x"})
    assert clis.runs == []


@pytest.mark.parametrize("model", ["", "-p", "a b", "a&calc", "%PATH%", 'a"b', "a\n", "é", "x" * 129])
def test_a_model_that_isnt_a_plain_name_is_refused(clis, model):
    with pytest.raises(CliError, match="isn't the name of a model"):
        asked(model=model)
    assert clis.runs == []


def test_a_cli_in_the_folder_gg_eval_runs_in_is_not_used(clis, monkeypatch):
    monkeypatch.setenv("PATH", os.pathsep.join([".", ""]))
    monkeypatch.chdir(clis.folder)
    assert claude_codex.look()["claude"]["found"] is False


def test_the_clis_own_words_are_passed_on(clis):
    clis.found = ["claude", "codex"]
    clis.answer = lambda spec: {"error": f" Can't read {spec['folder']}/a.md. Run /login "}
    for cli, title in (("claude", "Claude Code"), ("codex", "Codex")):
        with pytest.raises(CliError) as failed:
            asked(cli=cli)
        assert str(failed.value) == f"{title}: Can't read ./a.md. Run /login"


def test_what_it_printed_as_errors_is_passed_on_when_it_said_nothing_else(clis, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "made-up-token-0123456789")
    clis.answer = lambda spec: {"stderr": "x" * 50_000 + " no made-up-token-0123456789 today", "code": 3}
    with pytest.raises(CliError) as failed:
        asked()
    said = str(failed.value)
    assert said.endswith("x no [CLAUDE_CODE_OAUTH_TOKEN] today") and len(said) < 600
    clis.answer = lambda spec: {"code": 3}
    with pytest.raises(CliError, match="Claude Code: It stopped with exit code 3."):
        asked()


def test_a_cli_that_ends_without_an_answer(clis):
    clis.answer = lambda spec: {}
    with pytest.raises(CliError, match="Claude Code finished without an answer"):
        asked()


def test_a_line_too_long_to_read_is_dropped(clis, monkeypatch):
    monkeypatch.setattr(claude_codex, "MOST_LINE_BYTES", 100_000)
    result = json.dumps({"type": "result", "result": "A"})
    clis.answer = lambda spec: {"out": "x" * 300_000 + "\nnot JSON\n" + result}
    assert asked().text == "A"
    clis.answer = lambda spec: {"out": json.dumps({"type": "result", "result": "x" * 300_000}) + "\n"}
    with pytest.raises(CliError, match="without an answer"):
        asked()


def test_a_prompt_that_isnt_read_doesnt_stop_the_run(clis):
    # Longer than a pipe holds, and with half a character, which can't be written.
    assert asked("x" * 1_000_000 + "\ud800").text == "A"
    assert clis.runs[0]["prompt"] == "x" * 1_000_000 + "?"


def test_four_run_at_once(clis):
    going, most = [], []

    def answer(spec: dict) -> str:
        going.append(spec)
        most.append(len(going))
        time.sleep(0.3)
        going.pop()
        return "A"

    clis.answer = answer

    async def six() -> None:
        async with anyio.create_task_group() as all_:
            for _ in range(6):
                all_.start_soon(lambda: ask("Q", cli="claude", model=CLAUDE))

    anyio.run(six)
    assert len(clis.runs) == 6 and max(most) == claude_codex.MOST_AT_ONCE


@pytest.mark.parametrize("deaf", [False, True])
def test_a_run_that_takes_too_long_is_ended_with_all_it_started(clis, monkeypatch, deaf):
    monkeypatch.setattr(claude_codex, "RUN_TIMEOUT_S", 8)
    clis.answer = lambda spec: {"hang": True, "children": True, "deaf": deaf}
    with pytest.raises(CliError, match="It took longer than"):
        asked()
    assert len(clis.children) == 3 and gone([clis.runs[0]["pid"], *clis.children])


def test_a_cancelled_run_is_ended_with_all_it_started(clis):
    clis.answer = lambda spec: {"hang": True, "children": True}

    async def cancelled() -> None:
        async with anyio.create_task_group() as going:
            going.start_soon(lambda: ask("Q", cli="claude", model=CLAUDE))
            while not clis.children:
                await anyio.sleep(0.05)
            going.cancel_scope.cancel()

    anyio.run(cancelled)
    assert len(clis.children) == 3 and gone([clis.runs[0]["pid"], *clis.children])


ENGINE = f"""
import signal
import anyio
from gg_eval.claude_codex import ask

# As in a terminal. A shell has what it runs in the background ignore this.
signal.signal(signal.SIGINT, signal.default_int_handler)

async def main():
    await ask("Q", cli="claude", model={CLAUDE!r})

anyio.run(main)
"""


@pytest.mark.parametrize("how", ["interrupt", "terminate", "kill"])
def test_nothing_is_left_when_gg_eval_itself_is_stopped(clis, how):
    clis.answer = lambda spec: {"hang": True, "children": True}
    # In a group of its own, all of which gets the signal, as the app does it.
    with subprocess.Popen([sys.executable, "-c", ENGINE], start_new_session=True) as engine:
        end = time.monotonic() + 60
        while not clis.children and time.monotonic() < end:
            time.sleep(0.05)
        if sys.platform == "win32":
            engine.kill()
        else:
            os.killpg(engine.pid, {"interrupt": 2, "terminate": 15, "kill": 9}[how])
    assert len(clis.children) == 3 and gone([clis.runs[0]["pid"], *clis.children])
    end = time.monotonic() + 10
    while os.path.exists(clis.runs[0]["folder"]) and time.monotonic() < end:
        time.sleep(0.05)
    assert not os.path.exists(clis.runs[0]["folder"])


def test_a_run_that_leaves_something_going_still_ends(clis):
    # Some of it out of the CLI's group, or with the CLI's output open.
    clis.answer = lambda spec: {"children": True, "out": json.dumps({"type": "result", "result": "A"}) + "\n"}
    assert asked().text == "A"
    assert len(clis.children) == 3 and gone(clis.children)


def test_folders_left_long_ago_are_deleted(monkeypatch, tmp_path):
    names = ["gg-eval-private-abcd1234", "gg-eval-private-new45678", "gg-eval-private-mine", "other"]
    for name in names:
        (tmp_path / name / "sub").mkdir(parents=True)
    for name in names[:1] + names[2:]:
        os.utime(tmp_path / name, (1, 1))
    claude_codex._delete_old_folders.cache_clear()
    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "tempdir", str(tmp_path))
        claude_codex._delete_old_folders()
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(names[1:])


def test_a_version_that_cant_say_if_it_is_signed_in_isnt_asked(clis, monkeypatch):
    # An older Claude Code would take `auth status` for a prompt, and run it.
    asked_for = []
    told = clis.told

    def old(seen: dict) -> dict:
        asked_for.append(seen["args"])
        return {"out": "Usage: claude [options] [prompt]\n"} if seen["args"][-1] == "--help" else told(seen)

    monkeypatch.setattr(clis, "told", old)
    assert claude_codex.look()["claude"] == {"found": True, "version": "1.2.3 (Claude Code)", "signed_in": None}
    assert ["auth", "status"] not in asked_for


@pytest.mark.parametrize("said", [{}, {"out": "{}"}, {"out": "[1]", "code": 1}, {"stderr": "Error", "code": 1}])
def test_a_sign_in_that_cant_be_told_doesnt_stop_a_run(clis, monkeypatch, tmp_path, said):
    clis.found = ["claude", "codex"]
    told = clis.told
    status = (["auth", "status"], ["login", "status"])
    monkeypatch.setattr(clis, "told", lambda seen: said if seen["args"] in status else told(seen))
    seen = claude_codex.look()
    assert seen["claude"]["signed_in"] is None
    # For Codex, ending well is the answer.
    assert seen["codex"]["signed_in"] is (None if said.get("code") else True)
    claude_codex.check("claude", CLAUDE, tmp_path)
    assert claude_codex.first_usable(tmp_path) == "claude"


def test_one_that_is_signed_out_is_passed_over(clis, tmp_path):
    clis.found = ["claude", "codex"]
    clis.signed_in["claude"] = False
    assert claude_codex.first_usable(tmp_path) == "codex"
    with pytest.raises(CliError, match="Claude Code isn't signed in. Run `claude`"):
        claude_codex.check("claude", CLAUDE, tmp_path)
    clis.signed_in["codex"] = False
    with pytest.raises(CliError, match="Claude Code isn't signed in"):
        claude_codex.first_usable(tmp_path)


def test_a_temporary_folder_in_the_repository_is_refused(clis, monkeypatch, tmp_path):
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    for check in (lambda: claude_codex.first_usable(tmp_path), lambda: claude_codex.check("claude", CLAUDE, tmp_path)):
        with pytest.raises(CliError, match="is inside your repository"):
            check()


def test_the_old_name_of_a_model_is_given_its_new_one():
    assert claude_codex.own_model("claude-code/sonnet") == ("claude", "sonnet")
    assert claude_codex.own_model("codex/gpt-6.1-terra") == ("codex", "gpt-6.1-terra")
    assert claude_codex.own_model("openai/gpt-4.1") is None
    with pytest.raises(CliError, match="so gg-login/sonnet is called claude-code/sonnet"):
        claude_codex.own_model("gg-login/sonnet")
    with pytest.raises(CliError, match="so gg-login/gpt-6.1-terra is called codex/gpt-6.1-terra"):
        claude_codex.own_model("gg-login/gpt-6.1-terra")
