import json
import subprocess
import sys
from pathlib import Path

import pytest

from gg_eval.agents import RUNNER

# Loads an entry as the runner does, in a process of its own, and prints what it holds or returns.
LOAD = """
import importlib.util, json, os, sys
runner, entry, *folders = sys.argv[1:]
sys.path[0] = os.getcwd()
sys.path += folders
spec = importlib.util.spec_from_file_location("runner", runner)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
value = runner.load(entry)
print(json.dumps(value() if callable(value) else value))
"""

# Lets a file say that it ran, and a function say which files did.
RAN = "import builtins\nbuiltins.ran = getattr(builtins, 'ran', []) + [__name__]\n"
WHAT_RAN = "import builtins\ndef ran():\n    return builtins.ran\n"

WRONG = "raise SystemExit('the wrong code ran')"


def write(home: Path, files: dict[str, str]) -> None:
    for name, code in files.items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(code)


def run(home: Path, files: dict[str, str], entry: str, *folders: str) -> subprocess.CompletedProcess:
    write(home, files)
    command = [sys.executable, "-c", LOAD, str(RUNNER), entry, *folders]
    return subprocess.run(command, cwd=home, capture_output=True, text=True)


def load(home: Path, files: dict[str, str], entry: str, *folders: str):
    result = run(home, files, entry, *folders)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_file_in_a_package(tmp_path):
    files = {
        "pkg/__init__.py": "",
        "pkg/models.py": "model = 1",
        "pkg/bots/__init__.py": "",
        "pkg/bots/agent.py": "from ..models import model\nagent = model",
    }
    assert load(tmp_path, files, "pkg/bots/agent.py:agent") == 1
    # And when the package is kept in a folder that Python doesn't look in.
    (tmp_path / "src").mkdir()
    (tmp_path / "pkg").rename(tmp_path / "src/pkg")
    assert load(tmp_path, {}, "src/pkg/bots/agent.py:agent") == 1


def test_file_in_a_folder_that_is_a_package_only_by_where_it_is(tmp_path):
    files = {"examples/value.py": "x = 3", "examples/agent.py": "from .value import x\nagent = x"}
    assert load(tmp_path, files, "examples/agent.py:agent") == 3


def test_package_inside_a_folder_that_is_a_package_only_by_where_it_is(tmp_path):
    files = {
        "mixed/shared.py": "s = 5",
        "mixed/pkg/__init__.py": "",
        "mixed/pkg/bot.py": "from ..shared import s\nagent = s",
        # The file itself doesn't reach above its package, but one that it imports does.
        "mixed/pkg/other.py": "from .model import s\nagent = s",
        "mixed/pkg/model.py": "from ..shared import s",
    }
    assert load(tmp_path, files, "mixed/pkg/bot.py:agent") == 5
    assert load(tmp_path, {}, "mixed/pkg/other.py:agent") == 5


def test_package_in_a_folder_python_does_not_look_in(tmp_path):
    files = {
        "lib.v1/pkg/__init__.py": "",
        "lib.v1/pkg/x.py": "x = 1",
        "lib.v1/pkg/agent.py": "from .x import x\nagent = x",
    }
    assert load(tmp_path, files, "lib.v1/pkg/agent.py:agent") == 1


def test_a_package_that_is_on_the_path_keeps_its_own_name(tmp_path):
    files = {
        "src/pkg/model.py": "model = object()",
        "src/pkg/agent.py": "from .model import model\nfrom pkg.model import model as same\nagent = model is same",
    }
    assert load(tmp_path, files, "src/pkg/agent.py:agent", str(tmp_path / "src")) is True


def test_the_package_runs_once(tmp_path):
    files = {
        # The package imports the file as well, as one that hands on its agent does.
        "pkg/__init__.py": RAN + "from .agent import ran",
        "pkg/models.py": RAN + "model = 1",
        "pkg/agent.py": RAN + "from .models import model\nimport pkg.agent\n" + WHAT_RAN,
    }
    # The file itself starts twice: alone at first, which stops at its relative import.
    assert load(tmp_path, files, "pkg/agent.py:ran") == ["pkg_agent_py", "pkg", "pkg.agent", "pkg.models"]


def test_another_package_of_the_same_name_is_never_run_in_its_place(tmp_path):
    files = {
        "project/examples/value.py": "x = 3",
        "project/examples/agent.py": "from .value import x\nagent = x",
        "installed/examples/__init__.py": WRONG,
        "installed/examples/value.py": "x = 4",
        # Inside a folder that both have, and next to a file with the project's own name.
        "project/ns/pkg/x.py": "x = 3",
        "project/ns/pkg/agent.py": "from .x import x\nagent = x",
        "installed/ns/pkg/__init__.py": WRONG,
        "project.py": WRONG,
        "project/agent.py": "from .x import x\nagent = x",
        "project/x.py": "x = 3",
    }
    write(tmp_path, files)
    installed = str(tmp_path / "installed")
    for entry in ("examples/agent.py:agent", "agent.py:agent"):
        # Python itself would import the other one, so there is no name to load this by.
        result = run(tmp_path / "project", {}, entry, installed)
        assert result.returncode == 1 and "can't import its folder as a package" in result.stderr
        assert "the wrong code ran" not in result.stderr
    # Here the name that Python has for it leads to the other one, but a shorter name is free.
    assert load(tmp_path / "project", {}, "ns/pkg/agent.py:agent", installed) == 3
    # From a folder above, it has a name of its own.
    (tmp_path / "project.py").unlink()
    assert load(tmp_path, {}, "project/examples/agent.py:agent", installed) == 3


def test_modules_python_has_keep_their_names(tmp_path):
    files = {
        "src/csv/x.py": "x = 'one,two'",
        "src/csv/agent.py": "import csv\nfrom .x import x\nagent = next(csv.reader([x]))",
    }
    assert load(tmp_path, files, "src/csv/agent.py:agent") == ["one", "two"]


def test_file_that_imports_the_one_next_to_it(tmp_path):
    files = {"scripts/tools.py": "tool = 1", "scripts/bot.py": "import tools\nagent = tools.tool"}
    assert load(tmp_path, files, "scripts/bot.py:agent") == 1


@pytest.mark.parametrize(
    ("files", "entry", "loads"),
    [
        # The file next to it isn't used when the file gets by without it.
        (
            {
                "pkg/agent.py": "try:\n    import optional\nexcept ImportError:\n"
                "    from pkg import fallback as optional\nagent = optional.x",
                "pkg/fallback.py": "x = 'fallback'",
                "pkg/optional.py": WRONG,
            },
            "pkg/agent.py:agent",
            "fallback",
        ),
        # `assistants.py` next to the file doesn't take the place of the folder.
        (
            {
                "assistants/bot.py": "from assistants.tools import tool\nagent = tool",
                "assistants/tools.py": "tool = 1",
                "assistants/assistants.py": WRONG,
            },
            "assistants/bot.py:agent",
            1,
        ),
        # Relative imports that never run, with packages around that would fail.
        (
            {
                "__init__.py": WRONG,
                "pkg/__init__.py": WRONG,
                "pkg/agent.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from ..types import X\n"
                "if __name__ == '__main__':\n    from . import x\ndef unused():\n    from . import x\nagent = 1",
            },
            "pkg/agent.py:agent",
            1,
        ),
        # A package is one already, and keeps the name it always had.
        (
            {"pkg/__init__.py": RAN + "from .x import x\n" + WHAT_RAN, "pkg/x.py": "x = 1"},
            "pkg/__init__.py:ran",
            ["pkg___init___py"],
        ),
        (
            {"pkg/__init__.py": "", "pkg/agent.v2.py": "from pkg import x\nagent = x.x", "pkg/x.py": "x = 1"},
            "pkg/agent.v2.py:agent",
            1,
        ),
    ],
    ids=["optional import", "folder by name", "imports that never run", "package", "dot in the name"],
)
def test_file_that_loads_by_itself_is_loaded_as_it_always_was(tmp_path, files, entry, loads):
    assert load(tmp_path, files, entry) == loads


@pytest.mark.skipif(sys.platform == "win32", reason="needs links")
def test_the_file_is_the_one_the_path_leads_to(tmp_path):
    write(
        tmp_path, {"elsewhere/agent.py": "agent = 'elsewhere'", "agent.py": "agent = 'top'", "elsewhere/sub/x.py": ""}
    )
    (tmp_path / "link").symlink_to(tmp_path / "elsewhere/sub")
    assert load(tmp_path, {}, "link/../agent.py:agent") == "elsewhere"
    # A link to a file in a package is part of the package that the link is in.
    write(tmp_path, {"pkg/x.py": "x = 'pkg'", "alt/x.py": "x = 'alt'", "alt/actual": "from .x import x\nagent = x"})
    (tmp_path / "pkg/agent.py").symlink_to(tmp_path / "alt/actual")
    assert load(tmp_path, {}, "pkg/agent.py:agent") == "pkg"


@pytest.mark.parametrize(
    ("code", "says"),
    [
        ("agent = (", "SyntaxError"),
        ("import missing", "No module named 'missing'"),
        ("from .missing import x", "No module named"),
    ],
)
def test_file_that_fails_says_why(tmp_path, code, says):
    result = run(tmp_path, {"app/agent.py": code}, "app/agent.py:agent")
    assert result.returncode == 1 and says in result.stderr
    assert run(tmp_path, {}, "missing/../app/agent.py:agent").returncode == 1
