import shlex
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from gg_eval.catalog import load_catalog

DEFAULT_LIMIT = 5
FIRST_LOOK = 20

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
    """List the evals, how an agent plugs into each, and their licenses."""
    for e in load_catalog():
        plugs_in = e.kind + (f", needs {', '.join(e.needs)}" if e.needs else "")
        licenses = dict.fromkeys(x.spdx for x in (e.code_license, e.data_license) if x)
        typer.echo(f"{e.id:<20}{e.tasks:>6} tasks  {plugs_in:<30}{e.blocked or ' and '.join(licenses)}")


Repo = Annotated[Path, typer.Option(help="Your repository's folder.", file_okay=False, exists=True)]


@app.command()
def find(repo: Repo = Path(".")) -> None:
    """Find the agents in your repository. This only reads files."""
    from gg_eval.agents import AGENTS_FILE, AgentError
    from gg_eval.find import find_agents

    try:
        found = find_agents(repo.resolve())
    except (AgentError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None

    rows = [(a.name, f"already in {AGENTS_FILE}") for a in found.listed]
    rows += [(a.name, found.about[a.name]) for a in found.new]
    width = max((len(name) for name, _ in rows), default=0) + 2
    for name, about in rows:
        typer.echo(f"{name:<{width}}{about}")
    if not rows:
        typer.echo("No agents found that gg-eval can run.")
    if found.out_of_reach:
        typer.echo("\nCode that builds an agent, but not one gg-eval can run as it is:")
        places = [(f"{o.file}:{o.line}", o.why) for o in found.out_of_reach]
        width = max(len(place) for place, _ in places) + 2
        for place, why in places:
            typer.echo(f"  {place:<{width}}{why}")

    # The results are above. What follows is advice, kept apart so that the results can be piped somewhere.
    for problem in found.problems:
        typer.echo(problem, err=True)
    same_repo = "" if repo == Path(".") else ", with the same --repo"
    if any(o.needs_a_function for o in found.out_of_reach):
        hint = (
            "To run one that is built inside other code, write a function that takes no arguments and returns the"
            f" agent, then run `gg-eval find` again{same_repo}. If it isn't listed then, add it to {AGENTS_FILE} as"
            " `graph: path/to/file.py:function`."
        )
        typer.echo(f"\n{hint}", err=True)
    if found.new:
        typer.echo(f"\nSave the ones you want to {AGENTS_FILE} with `gg-eval add NAME`{same_repo}.", err=True)
    else:
        so_far = "gg-eval finds LangGraph, Deep Agents and Claude Code agents so far."
        typer.echo(f"\n{so_far} Add others to {AGENTS_FILE} yourself.", err=True)


@app.command()
def add(
    names: Annotated[list[str], typer.Argument(metavar="NAME...", help="Agents from `gg-eval find`.")],
    repo: Repo = Path("."),
) -> None:
    """Save agents that `gg-eval find` found to gg-eval.yaml."""
    from gg_eval.agents import AGENTS_FILE, AgentError
    from gg_eval.find import add_agents

    try:
        add_agents(repo.resolve(), names)
    except (AgentError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None
    typer.echo(f"Added {', '.join(dict.fromkeys(names))} to {repo / AGENTS_FILE}.")


@app.command()
def suggest(
    agent: Annotated[str, typer.Argument(metavar="AGENT", help="The agent's name in gg-eval.yaml.")],
    repo: Repo = Path("."),
    model: Annotated[
        str | None,
        typer.Option(
            help="The model that reads the agent. Without it, your Claude Code or Codex does, through gg-login."
        ),
    ] = None,
    again: Annotated[
        bool, typer.Option("--again", help="Ask the model again, not use what it said last time.")
    ] = False,
) -> None:
    """Suggest evals for one of your agents. A model reads the agent's files to do it."""
    from gg_eval.agents import AGENTS_FILE, AgentError, load_agent
    from gg_eval.gg_login import GgLoginError
    from gg_eval.suggest import SuggestError
    from gg_eval.suggest import suggest as suggest_evals

    try:
        found = suggest_evals(repo.resolve(), load_agent(repo.resolve(), agent), model=model, again=again)
    except (AgentError, GgLoginError, SuggestError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None

    typer.echo(f"{found.profile}\n")
    can_run = [s for s in found.suggestions if not s.cant_run]
    for s in can_run:
        typer.echo(f"{s.eval.title}: {s.reason}")
        command = ["gg-eval", "run", s.eval.id, "--agent", agent, *([] if repo == Path(".") else ["--repo", str(repo)])]
        # Quoted, so that a name with a space in it can be pasted as it is.
        typer.echo(f"  {subprocess.list2cmdline(command) if sys.platform == 'win32' else shlex.join(command)}\n")
    if not can_run:
        typer.echo("None of the evals that gg-eval can run fits this agent.\n")
    if cant_run := [s for s in found.suggestions if s.cant_run]:
        typer.echo("These fit too, but can't be run:")
        for s in cant_run:
            typer.echo(f"  {s.eval.title}: {s.reason} ({s.cant_run})")
        typer.echo("")
    read = ", ".join(found.read) if found.read else f"`about` in {AGENTS_FILE}"
    typer.echo(f"Suggested by {found.model}, which read {read}.", err=True)
    typer.echo(f"If it has the agent wrong, say what it's for under `about` in {AGENTS_FILE}.", err=True)


@app.command()
def run(
    eval_id: Annotated[str, typer.Argument(metavar="EVAL", help="An eval from `gg-eval catalog`.")],
    agent: Annotated[str, typer.Option(help="The agent's name in gg-eval.yaml.")],
    repo: Repo = Path("."),
    limit: Annotated[
        int | None, typer.Option(min=1, help=f"How many tasks to run. {DEFAULT_LIMIT} if not given.")
    ] = None,
    full: Annotated[bool, typer.Option("--full", help="Run every task.")] = False,
    grader: Annotated[
        str | None,
        typer.Option(
            help="The model that grades answers. Without it, your Claude Code or Codex does, through gg-login."
        ),
    ] = None,
) -> None:
    """Run an eval on one of your agents."""
    if full and limit:
        raise typer.BadParameter("--full runs every task, so it can't be used with --limit")

    # Inspect takes seconds to import, so the other commands don't wait for it.
    from gg_eval.agents import AgentError
    from gg_eval.gg_login import GgLoginError
    from gg_eval.run import RunError
    from gg_eval.run import run as run_eval
    from gg_eval.store import StoreError

    try:
        result = run_eval(
            eval_id, agent, repo=repo.resolve(), grader=grader, limit=None if full else limit or DEFAULT_LIMIT
        )
    except (AgentError, GgLoginError, RunError, StoreError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None

    grades = f"{result.correct} of {result.graded} correct, {result.incorrect} wrong"
    if result.not_attempted is not None:
        grades += f", {result.not_attempted} not attempted"
    typer.echo(grades)
    if result.graded < FIRST_LOOK:
        typer.echo(f"Fewer than {FIRST_LOOK} tasks is only a first look.")
    typer.echo(f"Graded by {result.grader}.")
    if result.published_grader and result.grader != result.published_grader:
        typer.echo(
            "To compare with the published results, use their grader, which needs an API key: "
            f"--grader {result.published_grader}"
        )
    if result.note:
        typer.echo(result.note)
    agent_tokens = "not reported" if result.agent_tokens is None else f"{result.agent_tokens:,}"
    typer.echo(f"Tokens: agent {agent_tokens}, grader {result.grader_tokens:,}")
    if result.full_run_tokens:
        whose = "" if result.agent_tokens is not None else " for grading"
        typer.echo(f"All {result.eval_tasks:,} tasks would take about {result.full_run_tokens:,} tokens{whose}.")
    typer.echo(f"Log: {result.log}")
    if result.errors:
        typer.echo(f"{len(result.errors)} tasks failed and were not graded. The first: {result.errors[0]}", err=True)
        raise typer.Exit(1)
