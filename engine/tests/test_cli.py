from typer.testing import CliRunner

from gg_eval.catalog import load_catalog
from gg_eval.cli import app


def test_catalog_lists_every_eval():
    result = CliRunner().invoke(app, ["catalog"])
    assert result.exit_code == 0
    assert [line.split()[0] for line in result.output.splitlines()] == [e.id for e in load_catalog()]


def test_version():
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.startswith("gg-eval ")
