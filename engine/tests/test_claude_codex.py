"""How Claude Code and Codex are found, run and stopped, and how their answers are read."""

import errno
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from collections import defaultdict
from pathlib import Path

import anyio
import psutil
import pytest
from inspect_ai.model import get_model
from typer.testing import CliRunner

from gg_eval import claude_codex, models, process_guard
from gg_eval.claude_codex import CLIS, CliError, _claude_answer, _codex_answer, ask
from gg_eval.cli import app

SKILL_FOLDERS = claude_codex._skill_folders


def claude(usage: object) -> list[dict]:
    return [{"type": "result", "result": "A", "usage": usage}]


def codex(usage: object) -> list[dict]:
    return [
        {"type": "item.completed", "item": {"type": "agent_message", "text": "A"}},
        {"type": "turn.completed", "usage": usage},
    ]


@pytest.fixture(autouse=True)
def no_repository(no_real_clis):
    """As a command says first. Without it, the CLIs aren't looked for at all."""
    claude_codex.for_agents_of(None)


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
def nothing_is_left(monkeypatch, tmp_path_factory):
    # A folder for temporary files of its own, as another run of the tests may be going on.
    temp = str(tmp_path_factory.mktemp("temp"))
    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "tempdir", temp)
        for name in ("TMPDIR", "TEMP", "TMP"):
            patch.setenv(name, temp)
        yield
        assert [name for name in os.listdir(temp) if name.startswith(claude_codex.FOLDER_PREFIX)] == []


def settings_of(run: dict) -> dict:
    return json.loads(run["args"][run["args"].index("--settings") + 1])


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_a_claude_code_agent_gets_its_arguments_and_the_prompt_on_stdin(clis, monkeypatch, platform):
    monkeypatch.setattr(claude_codex, "PLATFORM", platform)
    assert asked("What?\n& é", files={"CLAUDE.md": b"Be brief."}, tools=True).text == "A"
    [run] = clis.runs
    at = run["args"].index("--settings") + 1
    assert [*run["args"][:at], *run["args"][at + 1 :]] == [
        *("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"),
        *("--include-partial-messages", "--model", CLAUDE),
        *("--permission-mode", "acceptEdits", "--settings", "--setting-sources", "project", "--strict-mcp-config"),
        *("--no-session-persistence", "--allowedTools", "Skill", "--disallowedTools"),
        # Windows has no sandbox to run commands in.
        "WebFetch,WebSearch,Bash,PowerShell,Monitor" if platform == "win32" else "WebFetch,WebSearch",
    ]
    # Elsewhere nothing runs without it. On Windows this would keep Claude Code from starting.
    assert settings_of(run)["sandbox"].get("failIfUnavailable") is (None if platform == "win32" else True)
    assert (run["prompt"], run["files"]) == ("What?\n& é", {"CLAUDE.md": "Be brief."})
    asked(tools=True, web=True)
    only_shell = ["--disallowedTools", "Bash,PowerShell,Monitor"] if platform == "win32" else []
    assert clis.runs[1]["args"] == [*run["args"][:-3], "Skill,WebSearch,WebFetch", *only_shell]


@pytest.mark.parametrize("web", [False, True])
def test_an_agent_can_use_the_tools_it_is_said_to_have(clis, web):
    """Claude Code asks before these, and in a run nobody answers."""
    names = ["Skill", "WebSearch", "WebFetch"]
    calls = [{"type": "tool_use", "id": name, "name": name, "input": {}} for name in names]
    results = [{"type": "tool_result", "tool_use_id": name, "content": "Done."} for name in names]
    clis.steps = lambda spec: [
        {"type": "assistant", "message": {"content": calls}},
        {"type": "user", "message": {"content": results}},
    ]
    kept = []
    asked(tools=True, web=web, keep_steps=kept.append)
    done = [step["tool"] for step in kept[-1]["steps"] if step["role"] == "tool" and not step["error"]]
    assert done == (names if web else ["Skill"])


def test_an_agents_programs_can_still_be_run(clis, tmp_path):
    from gg_eval.agents import ClaudeCodeAgent

    skill = tmp_path / ".claude/skills/sum"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Run run.sh.")
    (skill / "SKILL.md").chmod(0o644)
    (skill / "run.sh").write_text("#!/bin/sh\n")
    (skill / "run.sh").chmod(0o755)
    modes = {}

    def answer(spec: dict) -> str:
        there = Path(spec["folder"], ".claude/skills/sum")
        modes.update({file.name: bool(file.stat().st_mode & 0o100) for file in there.iterdir()})
        return "A"

    clis.answer = answer
    ask_agent = ClaudeCodeAgent(name="a", type="claude-code", model="sonnet").connect(tmp_path)
    anyio.run(ask_agent, "Q")
    assert modes["run.sh"] is (sys.platform != "win32") and modes["SKILL.md"] is False


def test_the_sign_in_token_is_left_out_of_all_that_is_kept(clis, monkeypatch):
    # With characters that JSON writes in its own way.
    token = 'made-up"token\\0123456789'
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", token)
    call = {"type": "tool_use", "id": "t", "name": "Read", "input": {"file_path": f"/{token}"}}
    result = {"type": "tool_result", "tool_use_id": "t", "content": f"It is {token}."}
    clis.steps = lambda spec: [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": f"Got {token}"}, call]}},
        {"type": "user", "message": {"content": [result]}},
    ]
    clis.answer = lambda spec: f"The answer is {token}"
    clis.found = ["claude", "codex"]
    kept = []
    assert asked(tools=True, keep_steps=kept.append).text == "The answer is [CLAUDE_CODE_OAUTH_TOKEN]"
    assert asked(cli="codex", model="gpt-6.1-terra").text == "The answer is [CLAUDE_CODE_OAUTH_TOKEN]"
    said = json.dumps(kept)
    assert "0123456789" not in said and said.count("[CLAUDE_CODE_OAUTH_TOKEN]") >= 4


@pytest.mark.parametrize("in_home", [False, True])
def test_claude_code_runs_no_hooks_and_keeps_its_agent_from_credentials(clis, monkeypatch, tmp_path, in_home):
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "ZDOTDIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(claude_codex, "PLATFORM", "darwin")
    # Where the agent's own folder is, as it is on Windows or not.
    home, temp = tmp_path / "home", tmp_path / "home" / "temp" if in_home else tmp_path / "temp"
    home.mkdir()
    temp.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    asked(tools=True)
    settings = settings_of(clis.runs[0])
    assert settings["disableAllHooks"] is True
    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True and sandbox["autoAllowBashIfSandboxed"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    folders = [".ssh", ".aws", ".gnupg", ".config/gcloud", ".config/gh", ".azure", ".kube", ".docker"]
    folders += [".claude", ".codex", ".config/fish"]
    files = [".netrc", ".npmrc", ".pypirc", ".pgpass", ".git-credentials", ".claude.json"]
    files += [".zshrc", ".zprofile", ".zshenv", ".zlogin", ".bashrc", ".bash_profile", ".bash_login"]
    files += [".bash_aliases", ".profile"]
    # By the commands it runs, and by its own tools.
    assert sandbox["filesystem"]["denyRead"] == [f"~/{name}" for name in [*folders, *files]]
    places = [*(f"~/{name}/**" for name in folders), *(f"~/{name}" for name in files)]
    # It can't write anywhere in the home folder, unless its own folder is there. A rule for Edit is for Write too.
    unwritten = places if in_home else [*places, "~/**"]
    assert settings["permissions"]["deny"] == [
        *(f"Read({place})" for place in places),
        *(f"Edit({place})" for place in unwritten),
    ]
    # Which sets up the shell of each command.
    assert sandbox["filesystem"]["allowRead"] == ["~/.claude/shell-snapshots"]
    denied = [{"name": name, "mode": "deny"} for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")]
    assert sandbox["credentials"] == {"envVars": denied}


def test_claude_codes_agent_cant_read_the_environment_of_other_programs(clis, monkeypatch):
    # Which has every key that the user's programs were given.
    for platform, kept in (("linux", True), ("darwin", False)):
        monkeypatch.setattr(claude_codex, "PLATFORM", platform)
        asked(tools=True)
        settings = settings_of(clis.runs[-1])
        assert ("/proc" in settings["sandbox"]["filesystem"]["denyRead"]) is kept
        assert ("Read(//proc/**)" in settings["permissions"]["deny"]) is kept


def test_claude_codes_agent_is_kept_from_credentials_kept_elsewhere(clis, monkeypatch, tmp_path):
    # With characters that a shell on Windows would act on.
    claude, codex = tmp_path / "a & b %PATH% !x! ^", tmp_path / "codex"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("ZDOTDIR", str(tmp_path / "zsh"))
    asked(tools=True)
    settings = settings_of(clis.runs[0])
    filesystem = settings["sandbox"]["filesystem"]
    assert {str(claude), str(codex), "~/.claude", "~/.codex"} <= set(filesystem["denyRead"])
    assert filesystem["allowRead"] == [f"{claude}/shell-snapshots"]
    # From the top of the disk, which these rules have as //, with a drive as /c.
    top = f"//{codex.drive[0].lower()}" if codex.drive else "/"
    for folder in (claude, codex):
        assert f"Read({top}{folder.as_posix().removeprefix(folder.drive)}/**)" in settings["permissions"]["deny"]
    for name in (".zshrc", ".zprofile", ".zshenv", ".zlogin"):
        assert f"{tmp_path / 'zsh'}/{name}" in filesystem["denyRead"]
        place = f"{top}{(tmp_path / 'zsh' / name).as_posix().removeprefix(codex.drive)}"
        assert {f"Read({place})", f"Edit({place})"} <= set(settings["permissions"]["deny"])
    # Only from the top, as elsewhere it depends on the folder a program runs in.
    monkeypatch.setenv("ZDOTDIR", "zsh")
    asked(tools=True)
    assert "zsh/.zshrc" not in settings_of(clis.runs[1])["sandbox"]["filesystem"]["denyRead"]


def test_a_windows_path_in_a_permission_rule(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert claude_codex._as_in_a_rule("C:\\Users\\Jane Doe\\.claude\\") == "//c/Users/Jane Doe/.claude"


def test_codex_gets_its_arguments_and_the_prompt_on_stdin(clis):
    clis.found = ["codex"]
    answer = asked("What?", cli="codex", model="gpt-6.1-terra", tools=True, web=True)
    assert answer.text == "A" and answer.usage is not None and answer.usage.total_tokens == 15
    asked(cli="codex", model="gpt-6.1-terra", tools=True)
    exec_ = [
        *("exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "--ephemeral"),
        *("-c", 'approval_policy="never"', "-m", "gpt-6.1-terra", "--sandbox", "workspace-write"),
        *("--disable", "plugins", "-c", "skills.bundled.enabled=false", "-c", "skills.config=[]", "-"),
    ]
    # It would search the web otherwise.
    quiet = [*exec_[:5], "-c", 'web_search="disabled"', *exec_[5:]]
    assert [run["args"] for run in clis.runs] == [["--search", *exec_], quiet]
    assert clis.runs[0]["prompt"] == "What?"


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_a_grader_gets_no_tools(clis, monkeypatch, platform):
    monkeypatch.setattr(claude_codex, "PLATFORM", platform)
    clis.found = ["claude", "codex"]

    async def graded() -> None:
        for name in ("claude-code/claude-sonnet-5-5", "codex/gpt-6.1-terra"):
            assert (await get_model(name).generate("Q")).completion == "A"

    anyio.run(graded)
    claude, codex = (run["args"] for run in clis.runs)
    assert claude[-2:] == ["--tools", ""] and "--no-session-persistence" in claude
    assert "--disallowedTools" not in claude
    settings = settings_of(clis.runs[0])
    # With no tools it has nothing to run in the sandbox, so it can do without.
    assert settings["disableAllHooks"] is True and "failIfUnavailable" not in settings["sandbox"]
    assert codex == [
        *("exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "--ephemeral"),
        *("-c", 'web_search="disabled"', "--disable", "shell_tool", "--disable", "view_image"),
        *("--disable", "multi_agent", "--disable", "apps"),
        *("-c", 'approval_policy="never"', "-m", "gpt-6.1-terra", "--sandbox", "read-only"),
        *("--disable", "plugins", "-c", "skills.bundled.enabled=false", "-c", "skills.config=[]", "-"),
    ]


def test_only_the_variables_on_the_list_are_passed_on(clis, monkeypatch, tmp_path):
    clis.found = ["claude", "codex"]
    kept_out = [
        *("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
        *("CODEX_API_KEY", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "AWS_SECRET_ACCESS_KEY"),
        *("CLAUDECODE", "NODE_OPTIONS", "GITHUB_TOKEN", "MADE_UP", "LC_API_KEY"),
    ]
    passed_on = ["HTTPS_PROXY", "NODE_EXTRA_CA_CERTS", "LC_ALL", "LC_TIME"]
    own = {"claude": ["CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN"], "codex": ["CODEX_HOME"]}
    for name in [*kept_out, *passed_on, *own["claude"], *own["codex"]]:
        monkeypatch.setenv(name, "made-up")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LC_TIME", "C")
    monkeypatch.setenv("PATH", os.pathsep.join([os.environ["PATH"], "relative", str(Path(sys.executable).parent)]))
    asked()
    asked(cli="codex", model="gpt-6.1-terra")
    for run, other in zip(clis.runs, ("codex", "claude"), strict=True):
        env = run["env"]
        assert {*passed_on, *own[run["cli"]], "PATH"} <= set(env)
        assert not set(env) & {*kept_out, *own[other], "VIRTUAL_ENV"}
        allowed = claude_codex.PASSED_ON | CLIS[run["cli"]].passed_on
        allowed |= {"CLAUDE_CODE_DISABLE_FILE_MENTIONS"} if run["cli"] == "claude" else set()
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


@pytest.mark.parametrize("linked", [False, True])
def test_a_cli_in_the_repository_is_not_used_or_passed_on(clis, monkeypatch, tmp_path, linked):
    if linked and sys.platform == "win32":
        pytest.skip("links need a permission on Windows")
    repo, outside = tmp_path / "repo", os.environ["PATH"].split(os.pathsep)
    theirs = repo / "tools"
    theirs.parent.mkdir()
    # One of the repository's own, or a link in it that leads out of it.
    if linked:
        theirs.symlink_to(clis.folder, target_is_directory=True)
    else:
        shutil.copytree(clis.folder, theirs)
    monkeypatch.setenv("PATH", os.pathsep.join([str(theirs), *outside[1:]]))
    claude_codex.for_agents_of(None)
    assert claude_codex.look()["claude"]["found"] is True
    claude_codex.for_agents_of(repo)
    with pytest.raises(CliError, match="can't find Claude Code"):
        claude_codex.first_usable(repo)
    monkeypatch.setenv("PATH", os.pathsep.join([str(theirs), *outside]))
    asked()
    assert str(theirs) not in clis.runs[0]["env"]["PATH"].split(os.pathsep)


@pytest.mark.parametrize("folder", ["node_modules/.bin", "tools"])
@pytest.mark.parametrize(
    "command",
    [
        "status",
        "status --repo",
        "run claude",
        "run bot",
        "run bot --grader claude-code/sonnet",
        "suggest claude",
        "suggest claude --model claude-code/sonnet",
    ],
)
def test_no_command_starts_a_cli_of_the_repository(clis, monkeypatch, tmp_path, command, folder):
    # In a folder of a larger repository, whose own programs are on PATH.
    repo = tmp_path / "packages" / "a"
    repo.mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    # Itself a repository in the larger one, as a submodule is.
    (repo.parent / ".git").write_text("gitdir: ../.git/modules/packages\n")
    (repo / "CLAUDE.md").write_text("Be brief.")
    (repo / "gg-eval.yaml").write_text(
        "agents:\n"
        "  - {name: claude, type: claude-code, model: sonnet}\n"
        '  - {name: bot, type: python, entry: "bot:answer"}\n'
    )
    shutil.copytree(clis.folder, tmp_path / folder)
    path = os.environ["PATH"].split(os.pathsep)[1:]
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / folder), *path]))
    started = []
    told = clis.told
    monkeypatch.setattr(clis, "told", lambda seen: started.append(seen["args"]) or told(seen))
    name, *args = command.replace("run ", "run simpleqa_verified --agent ").split()
    # Without --repo, the one it is started in. The app starts it from the home folder.
    monkeypatch.chdir(repo if command == "status" else clis.folder)
    if command != "status":
        args = [arg for arg in args if arg != "--repo"] + ["--repo", str(repo)]
    result = CliRunner().invoke(app, [name, *args])
    assert ("Claude Code: not found" if "status" in command else "can't find Claude Code") in result.output
    assert started == []


def test_no_cli_is_looked_for_before_the_repository_is_known(clis, monkeypatch):
    started = []
    monkeypatch.setattr(clis, "told", lambda seen: started.append(seen) or {})
    ways = (
        claude_codex.look,
        lambda: claude_codex.billing("claude"),
        lambda: claude_codex.first_usable(Path("elsewhere")),
        lambda: claude_codex.check("claude", "sonnet", Path("elsewhere")),
        lambda: models.payer("claude-code/sonnet"),
        asked,
    )
    for way in ways:
        monkeypatch.setattr(claude_codex, "_repo", "not said")
        with pytest.raises(RuntimeError, match="for_agents_of comes before"):
            way()
    assert started == []


def test_a_cli_that_is_a_link_into_the_repository_is_not_used(clis, monkeypatch, tmp_path):
    if sys.platform == "win32":
        pytest.skip("links need a permission on Windows")
    repo, own = tmp_path / "repo", tmp_path / "bin"
    shutil.copytree(clis.folder, repo / "tools")
    own.mkdir()
    (own / "claude").symlink_to(repo / "tools" / "claude")
    monkeypatch.setenv("PATH", str(own))
    claude_codex.for_agents_of(repo)
    assert claude_codex._find(CLIS["claude"]) is None
    # A link to one of the user's own is theirs, as most ways to install Claude Code make one.
    (own / "claude").unlink()
    (own / "claude").symlink_to(clis.folder / "claude")
    assert claude_codex._find(CLIS["claude"]) == str(own / "claude")


def test_other_capitals_dont_hide_the_repository(clis, monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(clis.folder, repo / "tools")
    if not (tmp_path / "REPO").exists():
        pytest.skip("names that differ in capitals are different here")
    monkeypatch.setenv("PATH", str(tmp_path / "REPO" / "Tools"))
    claude_codex.for_agents_of(repo)
    assert claude_codex._find(CLIS["claude"]) is None
    # And the other way round.
    monkeypatch.setenv("PATH", str(repo / "tools"))
    claude_codex.for_agents_of(tmp_path / "REPO")
    assert claude_codex._find(CLIS["claude"]) is None


def test_a_cli_of_a_nodejs_project_is_not_used(clis, monkeypatch, tmp_path):
    # Also before a repository is known, as for `status`.
    theirs = tmp_path / "node_modules" / ".bin"
    shutil.copytree(clis.folder, theirs)
    claude_codex.for_agents_of(None)
    monkeypatch.setenv("PATH", str(theirs))
    assert claude_codex.look()["claude"]["found"] is False


def test_a_repository_that_holds_the_home_folder_doesnt_hide_the_clis(clis, monkeypatch):
    (clis.folder / ".git").mkdir()
    monkeypatch.setattr(Path, "home", lambda: clis.folder / "home")
    claude_codex.for_agents_of(clis.folder)
    assert claude_codex._find(CLIS["claude"])
    # Nor when gg-eval is only in it.
    claude_codex.for_agents_of(None)
    monkeypatch.chdir(clis.folder)
    assert claude_codex._find(CLIS["claude"])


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


def test_secrets_are_left_out_of_the_clis_own_words(clis, monkeypatch):
    token = "made-up-token-0123456789"
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", token)
    clis.found = ["claude", "codex"]
    clis.answer = lambda spec: {"error": f"Bad token {token}"}
    kept = []
    for cli in ("claude", "codex"):
        with pytest.raises(CliError, match=r": Bad token \[CLAUDE_CODE_OAUTH_TOKEN\]$"):
            asked(cli=cli, keep_steps=kept.append)
    # Its failure is in the record of what it did, too.
    assert kept[-1]["answer"] == "Bad token [CLAUDE_CODE_OAUTH_TOKEN]"
    told = clis.told
    monkeypatch.setattr(
        clis, "told", lambda seen: {"out": f"1.0 {token}"} if seen["args"] == ["--version"] else told(seen)
    )
    assert claude_codex.look()["claude"]["version"] == "1.0 [CLAUDE_CODE_OAUTH_TOKEN]"


def test_an_agent_isnt_started_on_linux_without_what_the_sandbox_needs(clis, monkeypatch, tmp_path):
    kept = [f for f in os.environ["PATH"].split(os.pathsep) if not Path(f, "bwrap").exists() or Path(f) == clis.folder]
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    monkeypatch.setattr(claude_codex, "PLATFORM", "linux")
    if sys.platform != "win32":
        claude_codex.check("claude", CLAUDE, tmp_path, tools=True)
    (clis.folder / "bwrap").unlink()
    with pytest.raises(CliError, match="the packages bubblewrap and socat. Install them"):
        claude_codex.check("claude", CLAUDE, tmp_path, tools=True)
    # A grader runs no commands, and macOS has its own.
    claude_codex.check("claude", CLAUDE, tmp_path)
    monkeypatch.setattr(claude_codex, "PLATFORM", "darwin")
    claude_codex.check("claude", CLAUDE, tmp_path, tools=True)


def test_a_sandbox_that_doesnt_start_is_said_plainly(clis, monkeypatch):
    said = "Error: sandbox required but unavailable: Ubuntu's AppArmor restriction stops bubblewrap here\n"
    clis.answer = lambda spec: {"stderr": said, "code": 1}
    for platform, packages in (("linux", True), ("darwin", False)):
        monkeypatch.setattr(claude_codex, "PLATFORM", platform)
        with pytest.raises(CliError, match="^Claude Code can't start the sandbox") as failed:
            asked(tools=True)
        assert str(failed.value).endswith("Ubuntu's AppArmor restriction stops bubblewrap here")
        assert ("the packages bubblewrap and socat" in str(failed.value)) is packages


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


@pytest.mark.parametrize("how", [{}, {"tools": True}, {"copy_of": Path("/made/up")}], ids=["none", "tools", "reading"])
def test_claude_code_gets_the_text_as_it_is_and_nothing_in_it_as_a_command(clis, how):
    texts = ["/help", "see @/made/up/file", "/deploy @a b\r\n \n", "@a", "/", " \n", "é👍", "two\n\nlines"]

    async def each() -> None:
        for text in texts:
            await ask(text, cli="claude", model=CLAUDE, **how)

    # The fake one fails for a text that ends in a command or a file's name.
    anyio.run(each)
    assert [run["prompt"] for run in clis.runs] == texts
    # An agent keeps what its own files do, which can name others.
    assert all(("CLAUDE_CODE_DISABLE_FILE_MENTIONS" in run["env"]) != ("tools" in how) for run in clis.runs)


def turned_off(run: dict) -> list[str]:
    [own] = [arg for arg in run["args"] if arg.startswith("skills.config=")]
    skills = tomllib.loads(own)["skills"]["config"]
    assert all(skill == {"path": skill["path"], "enabled": False} for skill in skills)
    return [skill["path"] for skill in skills]


def test_codex_gets_the_same_arguments_and_none_of_the_users_skills_whatever_the_text_is(clis, monkeypatch, tmp_path):
    clis.found = ["codex"]
    home, moved, temp = tmp_path / "home", tmp_path / "Jane's é%&", tmp_path / "a" / "temp"
    skills = [
        moved / "skills" / "greet" / "SKILL.md",
        moved / "skills" / "a" / "b" / "c" / "d" / "e" / "deep" / "SKILL.md",
        home / ".agents" / "skills" / "wave" / "SKILL.md",
        tmp_path / "a" / ".agents" / "skills" / "near" / "SKILL.md",
        tmp_path / "a" / ".codex" / "skills" / "near" / "SKILL.md",
    ]
    for file in [*skills, moved / "skills" / ".system" / "its own" / "SKILL.md"]:
        file.parent.mkdir(parents=True)
        file.touch()
    if sys.platform != "win32":
        linked = tmp_path / "elsewhere" / "SKILL.md"
        linked.parent.mkdir()
        linked.touch()
        (home / ".agents" / "skills" / "linked").symlink_to(linked.parent)
        (home / ".agents" / "skills" / "back").symlink_to(home / ".agents" / "skills")
        skills.append(linked)
    monkeypatch.setattr(claude_codex, "_skill_folders", SKILL_FOLDERS)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("CODEX_HOME", str(moved))
    texts = [
        "What is 2 + 2?",
        "$greet, [$x](/a/SKILL.md) and $imagegen",
        " ".join(f"${n}" for n in range(5000)),
        "SKILL.md mentions [$x](unfinished\nprivate notes",
    ]
    temp.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "tempdir", str(temp))
        for text in texts:
            assert asked(text, cli="codex", model="gpt-6.1-terra").text == "A"
    assert [run["prompt"] for run in clis.runs] == texts
    args = clis.runs[0]["args"]
    assert all(run["args"] == args for run in clis.runs)
    off = turned_off(clis.runs[0])
    assert {file.resolve().as_posix() for file in skills} <= set(off) and not any("its own" in path for path in off)
    # Those that come with Codex and with its plugins.
    assert "skills.bundled.enabled=false" in args and args[args.index("plugins") - 1] == "--disable"
    # What a shell on Windows would act on.
    assert not set("%&'^<>|!") & set(next(arg for arg in args if arg.startswith("skills.config=")))


@pytest.mark.parametrize(("limit", "value"), [("MOST_SKILLS_CHARS", defaultdict(int)), ("MOST_SKILL_FOLDERS", 1)])
def test_more_skills_than_can_be_turned_off_is_said_before_a_run(clis, monkeypatch, tmp_path, limit, value):
    clis.found = ["codex"]
    (tmp_path / "greet").mkdir()
    (tmp_path / "greet" / "SKILL.md").touch()
    monkeypatch.setattr(claude_codex, "_skill_folders", lambda: [tmp_path])
    claude_codex.for_agents_of(None)
    claude_codex.check("codex", "gpt-6.1-terra", tmp_path / "repo")
    monkeypatch.setattr(claude_codex, limit, value)
    with pytest.raises(CliError, match="more Codex skills than gg-eval can turn off"):
        claude_codex.check("codex", "gpt-6.1-terra", tmp_path / "repo")
    with pytest.raises(CliError, match="more Codex skills than gg-eval can turn off"):
        asked(cli="codex", model="gpt-6.1-terra")
    assert clis.runs == []


def test_codex_is_checked_too_when_no_grader_is_named(clis, monkeypatch, tmp_path):
    clis.found = ["codex"]
    (tmp_path / "skills" / "greet").mkdir(parents=True)
    (tmp_path / "skills" / "greet" / "SKILL.md").touch()
    monkeypatch.setattr(claude_codex, "_skill_folders", lambda: [tmp_path / "skills"])
    monkeypatch.setattr(claude_codex, "MOST_SKILLS_CHARS", defaultdict(int))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "gg-eval.yaml").write_text('agents: [{name: bot, type: python, entry: "bot:answer"}]\n')
    (repo / "bot.py").write_text("def answer(question):\n    open('asked', 'w').close()\n    return 'Paris'\n")
    ran = []
    monkeypatch.setattr("gg_eval.run.inspect_eval", lambda *args, **kwargs: ran.append(args) or [None])
    result = CliRunner().invoke(app, ["run", "simpleqa_verified", "--agent", "bot", "--repo", str(repo)])
    assert result.exit_code == 1
    said = " ".join(result.output.split())
    assert "more Codex skills than gg-eval can turn off" in said and "add --grader openai/gpt-4.1" in said
    assert ran == clis.runs == [] and not (repo / "asked").exists()


@pytest.mark.parametrize("code", [errno.EIO, errno.EMFILE])
@pytest.mark.parametrize("call", ["listdir", "realpath"])
def test_skills_that_cant_be_looked_for_stop_the_run(clis, monkeypatch, tmp_path, call, code):
    clis.found = ["codex"]
    (tmp_path / "greet").mkdir()
    (tmp_path / "greet" / "SKILL.md").touch()
    monkeypatch.setattr(claude_codex, "_skill_folders", lambda: [tmp_path])
    claude_codex.for_agents_of(None)
    where = os if call == "listdir" else os.path
    works = getattr(where, call)

    def fails(path, *args, **kwargs):
        if os.path.basename(path) == "greet":
            raise OSError(code, os.strerror(code), str(path))
        return works(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(where, call, fails)
        with pytest.raises(CliError, match=re.escape(f"greet: {os.strerror(code)}")):
            claude_codex._without_skills()
    assert "SKILL.md" in claude_codex._without_skills()[-1]


def test_what_codex_cant_read_either_is_no_skill(monkeypatch, tmp_path):
    (tmp_path / "greet").mkdir()
    (tmp_path / "greet" / "SKILL.md").touch()
    (tmp_path / "notes.md").touch()
    (tmp_path / "locked").mkdir()
    if sys.platform != "win32":
        (tmp_path / "gone").symlink_to(tmp_path / "nowhere")
        (tmp_path / "round").symlink_to(tmp_path / "round")
    monkeypatch.setattr(claude_codex, "_skill_folders", lambda: [tmp_path, tmp_path / "missing"])
    works = os.listdir

    def listed(path):
        if os.path.basename(path) == "locked":
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
        return works(path)

    monkeypatch.setattr(os, "listdir", listed)
    assert claude_codex._skills_of_the_user() == [(tmp_path / "greet" / "SKILL.md").resolve()]


def test_a_skill_whose_name_codex_cant_be_told_stops_the_run(clis, monkeypatch, tmp_path):
    clis.found = ["codex"]
    # As Python has a name with a byte that isn't UTF-8. Not every disk takes one.
    skill = tmp_path / "caf\udce9" / "SKILL.md"
    monkeypatch.setattr(claude_codex, "_skills_of_the_user", lambda: [skill])
    claude_codex.for_agents_of(None)
    with pytest.raises(CliError, match="isn't UTF-8") as raised:
        claude_codex.check("codex", "gpt-6.1-terra", tmp_path / "repo")
    assert "caf\\" in str(raised.value)
    # It can be shown.
    str(raised.value).encode()


def test_the_most_skills_that_are_turned_off_fit_in_the_arguments(clis, monkeypatch):
    clis.found = ["codex"]
    most = claude_codex.MOST_SKILLS_CHARS["shell" if sys.platform == "win32" else sys.platform]
    skills = [Path(f"/skills/{n}/SKILL.md") for n in range(most // 50)]
    monkeypatch.setattr(claude_codex, "_skills_of_the_user", lambda: skills)
    assert asked(cli="codex", model="gpt-6.1-terra").text == "A"
    assert len(turned_off(clis.runs[0])) == len(skills)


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
from gg_eval.claude_codex import ask, for_agents_of

for_agents_of(None)
# As in a terminal. A shell has what it runs in the background ignore this.
signal.signal(signal.SIGINT, signal.default_int_handler)

async def main():
    await ask("Q", cli="claude", model={CLAUDE!r})

anyio.run(main)
"""


def deleted(folder: str) -> bool:
    end = time.monotonic() + 10
    while os.path.exists(folder) and time.monotonic() < end:
        time.sleep(0.05)
    return not os.path.exists(folder)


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
    assert deleted(clis.runs[0]["folder"])


TALK = f"""
import anyio
from gg_eval.claude_codex import Conversation, for_agents_of

for_agents_of(None)

async def main():
    talks = [Conversation("Play a customer.", model={CLAUDE!r}) for _ in range(2)]
    for talk in talks:
        await talk.say("Hi")
    print("answered", flush=True)
    await anyio.sleep_forever()

anyio.run(main)
"""


@pytest.mark.parametrize("how", ["terminate", "kill"])
def test_conversations_between_turns_end_with_gg_eval(clis, how):
    with subprocess.Popen([sys.executable, "-c", TALK], start_new_session=True, stdout=subprocess.PIPE) as engine:
        assert engine.stdout and engine.stdout.readline().strip() == b"answered"
        assert len(clis.runs) == 2 and all(psutil.pid_exists(run["pid"]) for run in clis.runs)
        if sys.platform == "win32":
            engine.kill()
        else:
            os.killpg(engine.pid, {"terminate": 15, "kill": 9}[how])
    assert gone([run["pid"] for run in clis.runs]) and all(deleted(run["folder"]) for run in clis.runs)


def test_a_run_that_leaves_something_going_still_ends(clis):
    # Some of it out of the CLI's group, or with the CLI's output open.
    clis.answer = lambda spec: {"children": True, "out": json.dumps({"type": "result", "result": "A"}) + "\n"}
    assert asked().text == "A"
    assert len(clis.children) == 3 and gone(clis.children)


def test_a_folder_with_a_read_only_folder_in_it_is_deleted(clis):
    def answer(spec: dict) -> str:
        shut = Path(spec["folder"], "a", "b")
        shut.mkdir(parents=True)
        (shut / "file").write_text("x")
        (shut / "file").chmod(0o444)
        shut.chmod(0o500)
        shut.parent.chmod(0o500)
        return "A"

    clis.answer = answer
    assert asked().text == "A"
    assert not Path(clis.runs[0]["folder"]).exists()


def test_deleting_a_folder_changes_nothing_that_a_link_in_it_leads_to(tmp_path):
    if sys.platform == "win32":
        pytest.skip("links need a permission on Windows")
    outside = tmp_path / "outside"
    outside.mkdir()
    outside.chmod(0o500)
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "link").symlink_to(outside, target_is_directory=True)
    process_guard.delete(folder)
    assert not folder.exists() and outside.stat().st_mode & 0o777 == 0o500


def test_a_link_put_in_the_folders_place_is_not_followed(clis, tmp_path):
    if sys.platform == "win32":
        pytest.skip("links need a permission on Windows")
    outside, moved = tmp_path / "outside", tmp_path / "moved"
    outside.mkdir()
    (outside / "kept").write_text("x")
    outside.chmod(0o755)

    def answer(spec: dict) -> str:
        Path(spec["folder"]).rename(moved)
        Path(spec["folder"]).symlink_to(outside, target_is_directory=True)
        return "A"

    clis.answer = answer
    assert asked().text == "A"
    assert (outside / "kept").exists() and outside.stat().st_mode & 0o777 == 0o755
    assert not Path(clis.runs[0]["folder"]).is_symlink()


@pytest.fixture
def guarded(monkeypatch, tmp_path):
    """Runs the guard here, on a program that waits, and gives what it started and its folder."""
    kept = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}
    folder = tmp_path / "folder"
    folder.mkdir()
    command = [sys.executable, "-c", "import time; time.sleep(120)"]
    job = {"command": command, "folder": str(folder), "env": dict(os.environ), "prompt": ""}
    monkeypatch.setattr(process_guard, "_job", lambda: job)
    started = []
    popen = subprocess.Popen
    monkeypatch.setattr(process_guard.subprocess, "Popen", lambda *a, **k: started.append(popen(*a, **k)) or started[0])
    yield started, folder
    for number, handler in kept.items():
        signal.signal(number, handler)
    if started and started[0].returncode is None:
        started[0].kill()
        started[0].wait()


@pytest.mark.parametrize("fails", ["thread", "looking"])
def test_a_guard_that_fails_still_ends_the_cli_and_deletes_the_folder(guarded, monkeypatch, fails):
    def fail(*_):
        raise RuntimeError("can't start new thread")

    if fails == "thread":
        monkeypatch.setattr(process_guard.threading.Thread, "start", fail)
    else:
        monkeypatch.setattr(process_guard.threading.Thread, "start", lambda self: None)
        monkeypatch.setattr(process_guard, "_has_ended", fail)
        monkeypatch.setattr(process_guard, "_running_in", fail)
    started, folder = guarded
    with pytest.raises(RuntimeError):
        process_guard.main()
    assert started[0].returncode is not None and gone([started[0].pid]) and not folder.exists()


def test_the_group_is_ended_before_its_id_can_be_anothers(guarded, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Windows has no process groups, and keeps the id while the command is known")
    started, _ = guarded
    signalled = []
    killpg = os.killpg

    def recorded(group: int, number: int) -> None:
        # Not collected yet, so the id is still the command's.
        signalled.append((group, started[0].returncode, psutil.Process(group).status()))
        killpg(group, number)

    monkeypatch.setattr(process_guard.os, "killpg", recorded)
    monkeypatch.setattr(process_guard.threading.Thread, "start", lambda self: None)
    ended = process_guard._has_ended

    def killed(command: subprocess.Popen) -> bool:
        os.kill(command.pid, signal.SIGKILL)
        return ended(command)

    monkeypatch.setattr(process_guard, "_has_ended", killed)
    process_guard.main()
    assert signalled == [(started[0].pid, None, psutil.STATUS_ZOMBIE)]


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
    seen = {"found": True, "version": "1.2.3 (Claude Code)", "signed_in": None, "billing": None}
    assert claude_codex.look()["claude"] == seen
    assert ["auth", "status"] not in [args[-2:] for args in asked_for]


@pytest.mark.parametrize(
    "help_",
    [
        {"out": "error: unknown command 'claude auth status'\n", "code": 1},
        {"out": "Can't do: claude auth status\nUsage: claude [options] [prompt]\n"},
        {"out": "Usage: claude auth status [options]\n", "code": 1},
    ],
)
def test_help_that_only_repeats_the_question_isnt_taken_for_an_answer(clis, monkeypatch, help_):
    asked_for = []
    told = clis.told

    def old(seen: dict) -> dict:
        asked_for.append(seen["args"])
        return help_ if seen["args"][-1] == "--help" else told(seen)

    monkeypatch.setattr(clis, "told", old)
    assert claude_codex.look()["claude"]["signed_in"] is None
    assert ["auth", "status"] not in [args[-2:] for args in asked_for]


def test_codex_is_signed_out_only_when_it_says_just_that(clis, monkeypatch):
    clis.found = ["codex"]
    told = clis.told
    said = "Error checking login status: config.toml: profile 'not logged in' is unknown\n"
    monkeypatch.setattr(
        clis,
        "told",
        lambda seen: {"stderr": said, "code": 1} if seen["args"][-2:] == ["login", "status"] else told(seen),
    )
    assert claude_codex.look()["codex"]["signed_in"] is None


@pytest.mark.parametrize("said", [{}, {"out": "{}"}, {"out": "[1]", "code": 1}, {"stderr": "Error", "code": 1}])
def test_a_sign_in_that_cant_be_told_doesnt_stop_a_run(clis, monkeypatch, tmp_path, said):
    clis.found = ["claude", "codex"]
    told = clis.told
    status = (["auth", "status"], ["login", "status"])
    monkeypatch.setattr(clis, "told", lambda seen: said if seen["args"][-2:] in status else told(seen))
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
