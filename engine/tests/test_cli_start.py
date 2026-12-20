import os
import sys

import pytest
import typer.core

from gg_eval import cli


class Windows:
    """The `os` module as Typer sees it on Windows."""

    name = "nt"

    def __getattr__(self, attribute: str):
        return getattr(os, attribute)


def test_arguments_are_taken_as_given(tmp_path, monkeypatch, capsys):
    (tmp_path / "gg-eval.yaml").write_text("agents: []\n")
    monkeypatch.setattr(typer.core, "os", Windows())
    monkeypatch.setenv("GG_EVAL_TEST_SECRET", "not-to-be-shown")
    for name in ("$GG_EVAL_TEST_SECRET", "%GG_EVAL_TEST_SECRET%", "*"):
        monkeypatch.setattr(sys, "argv", ["gg-eval", "add", f"--repo={tmp_path}", "--", name])
        with pytest.raises(SystemExit) as stopped:
            cli.start()
        assert stopped.value.code == 1
        said = capsys.readouterr().err
        assert name in said and "not-to-be-shown" not in said
