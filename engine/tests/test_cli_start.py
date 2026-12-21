import os
import sys

import pytest
import typer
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


def test_an_unexpected_error_is_one_line(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError("it broke")

    monkeypatch.setattr(cli, "app", boom)
    monkeypatch.delenv("GG_EVAL_DEBUG", raising=False)
    with pytest.raises(SystemExit) as stopped:
        cli.start()
    assert stopped.value.code == 1
    assert capsys.readouterr().err == "Something went wrong: RuntimeError: it broke\n"


def test_debug_keeps_the_traceback(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("it broke")

    monkeypatch.setattr(cli, "app", boom)
    monkeypatch.setenv("GG_EVAL_DEBUG", "1")
    with pytest.raises(RuntimeError):
        cli.start()


def test_exits_and_click_errors_keep_their_own_code(monkeypatch):
    import click

    def leave(*args, **kwargs):
        raise typer.Exit(42)

    monkeypatch.setattr(cli, "app", leave)
    with pytest.raises(typer.Exit):
        cli.start()

    def bad(*args, **kwargs):
        raise click.UsageError("nope")

    monkeypatch.setattr(cli, "app", bad)
    with pytest.raises(click.UsageError):
        cli.start()


def test_a_long_message_is_one_line(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError("one\ntwo\n  three")

    monkeypatch.setattr(cli, "app", boom)
    monkeypatch.delenv("GG_EVAL_DEBUG", raising=False)
    with pytest.raises(SystemExit):
        cli.start()
    assert capsys.readouterr().err == "Something went wrong: RuntimeError: one two three\n"
