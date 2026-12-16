from importlib.metadata import version
from typing import Annotated

import typer

from gg_eval.catalog import load_catalog

app = typer.Typer(no_args_is_help=True, add_completion=False)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"gg-eval {version('gg-eval')}")
        raise typer.Exit


@app.callback()
def main(
    _version: Annotated[
        bool, typer.Option("--version", callback=_print_version, is_eager=True, help="Show the version.")
    ] = False,
) -> None:
    """Run public evals on your own agents."""


@app.command()
def catalog() -> None:
    """List the evals and their licenses."""
    for e in load_catalog():
        licenses = dict.fromkeys(x.spdx for x in (e.code_license, e.data_license) if x)
        typer.echo(f"{e.id:<20}{e.tasks:>6} tasks  {e.blocked or ' and '.join(licenses)}")
