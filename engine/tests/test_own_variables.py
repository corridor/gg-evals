import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import Variables

# What a test, and a program that it starts, can see of the variables that the tests were started with.
SEES = """import json, os, subprocess, sys
AT_IMPORT = [*os.environ]
NAMES = "import json, os; print(json.dumps([*os.environ]))"
def test_sees(clis):
    from gg_eval.cli import app
    from typer.testing import CliRunner
    assert CliRunner().invoke(app, ["status"]).exit_code == 0
    started = json.loads(subprocess.run([sys.executable, "-c", NAMES], capture_output=True).stdout)
    with open(os.path.join(os.path.dirname(__file__), "seen.json"), "w") as seen:
        json.dump([AT_IMPORT, [*os.environ], started], seen)
"""


def test_the_tests_see_none_of_the_variables_of_whoever_runs_them(tmp_path):
    for name in ("conftest.py", "fake_cli.py"):
        shutil.copy(Path(__file__).with_name(name), tmp_path)
    (tmp_path / "test_sees.py").write_text(SEES)
    (tmp_path / ".env").write_text("IN_THE_DOTENV_API_KEY=five\n")
    theirs = {"MADE_UP": "one", "MADE_UP_API_KEY": "two", "UV_PUBLISH_TOKEN": "three", "LANGSMITH_API_KEY": "four"}
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_sees.py"]
    ran = subprocess.run(command, cwd=tmp_path, env={**os.environ, **theirs}, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stdout
    for names in json.loads((tmp_path / "seen.json").read_text()):
        assert not {*theirs, "IN_THE_DOTENV_API_KEY"} & {*names}
        assert "PATH" in {name.upper() for name in names}


def test_a_failure_shows_the_names_of_variables_and_not_their_values():
    env = Variables({"ONE": "made-up", "TWO": "made-up-too"})
    assert repr([env]) == "[variables ONE, TWO]"
    assert env.having("up-too") == ["TWO"] and env.having("ON") == ["ONE"] and not env.having("three")
    # Which would say that no value is there.
    with pytest.raises(TypeError):
        str(env)
