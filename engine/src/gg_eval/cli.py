import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from contextlib import nullcontext, redirect_stdout, suppress
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

import click
import typer
from pydantic import ValidationError

from gg_eval import own_keys
from gg_eval.catalog import Eval, load_catalog
from gg_eval.dotenv_keys import take_api_keys

if TYPE_CHECKING:
    from gg_eval.agents import Agent
    from gg_eval.find import Place
    from gg_eval.run import Result
    from gg_eval.trying import Tried

DEFAULT_LIMIT = 5
FIRST_LOOK = 20

app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_enable=False)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"gg-eval {version('gg-eval')}")
        raise typer.Exit


@app.callback()
def main(
    ctx: typer.Context,
    _version: Annotated[
        bool, typer.Option("--version", callback=_print_version, is_eager=True, help="Show the version.")
    ] = False,
    keys_on_stdin: Annotated[
        bool,
        # For the desktop app: see own_keys.py.
        typer.Option("--keys-on-stdin", hidden=True, help="Take keys from the first line of standard input."),
    ] = False,
) -> None:
    """Run public evals on your own agents."""
    # Before any command looks at what is set.
    take_api_keys()
    try:
        status = ctx.invoked_subcommand == "status"
        own_keys.take(own_keys.sent_on_stdin(status=status) if keys_on_stdin else None)
    except own_keys.OwnKeyError as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None


MOST_RUNS_CHARS = 2000

Json = Annotated[bool, typer.Option("--json", help="Print the result as JSON, for another program to read.")]
AgreeFolder = Annotated[
    bool,
    typer.Option(
        "--agree-folder",
        help="Say that gg-eval may run the code in the folder of --repo, as a script or CI has to. In a terminal it"
        " asks instead, once for each folder. This is never for the command or the address of an agent.",
    ),
]


def _print_json(result: object) -> None:
    # One line, and only ASCII, so that it reads the same whatever the terminal's encoding is.
    typer.echo(json.dumps(result))


@app.command()
def status(
    repo: Annotated[
        Path | None, typer.Option(help="Your repository's folder. A CLI in it isn't taken for your own.")
    ] = None,
    as_json: Json = False,
) -> None:
    """Show which models can be used: Claude Code and Codex, the API keys that are set, and models on this computer."""
    from gg_eval import claude_codex, models

    claude_codex.for_agents_of(repo)
    looks = claude_codex.look()
    if as_json:
        return _print_json(
            {
                "version": version("gg-eval"),
                "clis": looks,
                "agent_key_problem": claude_codex.api_key_problem(),
                "agent_key_source": claude_codex.agent_key_source(),
                "keys": models.keys(),
                "local": models.local_servers(),
            }
        )
    typer.echo(f"gg-eval {version('gg-eval')}")
    for key, seen in looks.items():
        title = claude_codex.CLIS[key].title
        if not seen["found"]:
            typer.echo(f"{title}: not found")
            continue
        signed_in = {True: "signed in", False: "not signed in", None: "couldn't tell if it's signed in"}
        said = signed_in[seen["signed_in"]] + (" with an API key" if seen["billing"] == "api_key" else "")
        typer.echo(f"{title}: {', '.join(filter(None, (seen['version'], said)))}")
    for key in models.keys():
        said = key["problem"] or f"{key['variable']} is set"
        said += {
            "plan": ", which can be a Claude plan's",
            "elsewhere": f", for another address than {key['title']}'s own",
        }.get(key["payer"], "")
        said += ", for gg-eval alone" if key["source"] == "gg-eval" else ""
        typer.echo(f"{key['title']}: {said}")
    source = claude_codex.agent_key_source()
    said = f"your Anthropic API key, {claude_codex.KEY_FROM[source]}" if source else claude_codex.api_key_problem()
    typer.echo(f"A Claude Code agent with --agent-on api-key: {said}")
    servers = models.local_servers()
    for server in servers:
        typer.echo(f"{server['name']} at {server['address']}: {server['problem'] or ', '.join(server['models'])}")
    if not servers:
        typer.echo("On this computer: no Ollama or other server of models found")


@app.command()
def check_model(
    name: Annotated[
        str,
        typer.Argument(help="A provider whose key is set, such as openai, or openai-api/NAME/MODEL for a server."),
    ],
    as_json: Json = False,
) -> None:
    """Ask a provider whether it takes your key, or a server whether it has a model. No model is run."""
    from gg_eval import reach

    ok, said = reach.check(name)
    if as_json:
        return _print_json({"ok": ok, "said": said})
    typer.echo(said, err=not ok)
    if not ok:
        raise typer.Exit(1)


@app.command("models")
def list_models(
    repo: Annotated[
        Path | None, typer.Option(help="Your repository's folder. A CLI in it isn't taken for your own.")
    ] = None,
    as_json: Json = False,
) -> None:
    """List the models there are now, from each provider whose key is set, Claude Code and Codex. No model is run."""
    from gg_eval import claude_codex, newest

    claude_codex.for_agents_of(repo)
    found = newest.lists()
    if as_json:
        return _print_json(found)
    for listed in (*found["clis"].values(), *found["keys"].values()):
        for name in listed:
            typer.echo(name)
    for name in found["failed"]:
        typer.echo(f"Couldn't read the list of models from {name}.", err=True)


@app.command()
def catalog(as_json: Json = False) -> None:
    """List the evals, how an agent plugs into each, and their licenses."""
    if as_json:
        from gg_eval.suggest import cant_run

        return _print_json(
            [
                e.model_dump(mode="json", include={"id", "title", "description", "tasks", "kind", "needs", "tags"})
                | {"source": str(e.source), "published_grader": e.published_grader}
                | {"published_user_model": e.published_user_model, "customer_has_tools": e.customer_has_tools}
                | {"note": e.note}
                | {"published": [x.model_dump(mode="json") for x in e.published]}
                | {"differs": e.differs, "published_tasks": e.published_tasks}
                | {"published_note": e.published_note, "could_look_adversarial": e.could_look_adversarial}
                | {"licenses": _licenses(e), "cant_run": cant_run(e)}
                for e in load_catalog()
            ]
        )
    for e in load_catalog():
        plugs_in = e.kind + (f", needs {', '.join(e.needs)}" if e.needs else "")
        off = ", not on a subscription" if e.could_look_adversarial else ""
        typer.echo(f"{e.id:<20}{e.tasks:>6} tasks  {plugs_in:<30}{e.blocked or ' and '.join(_licenses(e))}{off}")


def _licenses(e: Eval) -> list[str]:
    return list(dict.fromkeys(x.spdx for x in (e.code_license, e.data_license) if x))


Repo = Annotated[Path, typer.Option(help="Your repository's folder.", file_okay=False, exists=True)]


@app.command()
def find(repo: Repo = Path("."), as_json: Json = False) -> None:
    """Find the agents in your repository. This only reads files."""
    from gg_eval import adding
    from gg_eval.agent_key import missing_key
    from gg_eval.agents import AGENTS_FILE, AgentError
    from gg_eval.find import by_hand, find_agents, identity

    try:
        found = find_agents(repo.resolve())
    except (AgentError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None

    if as_json:
        return _print_json(
            {
                "listed": [
                    {"name": a.name, "type": a.type, "about": a.about or _about(a), "model": getattr(a, "model", None)}
                    | {"id": identity(repo.resolve(), a), "by_hand": by_hand(found, a), "runs": _runs(a)}
                    | _place(found.places.get(a.name))
                    | {"missing_key": missing_key(repo.resolve(), a)}
                    for a in found.listed
                ],
                "new": [
                    {"name": a.name, "type": a.type, "about": found.about[a.name], "id": identity(repo.resolve(), a)}
                    | {"sure": found.sure(a.name), "why": found.unsure.get(a.name)}
                    | _place(found.places[a.name])
                    for a in found.new
                ],
                "out_of_reach": [{"file": o.file, "line": o.line, "why": o.why} for o in found.out_of_reach],
                "problems": found.problems,
                "skipped": found.skipped,
                # For someone whose agent isn't among these.
                "help": {"prompt": adding.prompt(), "example": adding.EXAMPLE},
            }
        )
    rows = [(a.name, f"already in {AGENTS_FILE}") for a in found.listed]
    rows += [(a.name, found.about[a.name]) for a in found.new]
    width = max((len(name) for name, _ in rows), default=0) + 2
    for name, about in rows:
        typer.echo(f"{name:<{width}}{about}")
    if not rows:
        typer.echo("No agents found that gg-eval can run.")
    unsure = {
        a.name: found.unsure.get(a.name) or _aside(found.places[a.name]) for a in found.new if not found.sure(a.name)
    }
    if unsure:
        typer.echo("\nThese may not be what you're looking for:")
        width = max(map(len, unsure)) + 2
        for name, why in unsure.items():
            typer.echo(f"  {name:<{width}}{why}")
    if found.out_of_reach:
        typer.echo("\nCode that builds an agent, but not one gg-eval can run as it is:")
        places = [(f"{o.file}:{o.line}", o.why) for o in found.out_of_reach]
        width = max(len(place) for place, _ in places) + 2
        for place, why in places:
            typer.echo(f"  {place:<{width}}{why}")

    # The results are above. What follows is advice, kept apart so that the results can be piped somewhere.
    if found.skipped:
        n = len(found.skipped)
        typer.echo(
            f"Skipped {n} folder{'s' * (n != 1)} or file{'s' * (n != 1)} it couldn't read, e.g. {found.skipped[0]}.",
            err=True,
        )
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
        if not found.listed and len(unsure) == len(found.new):
            typer.echo(
                f"If none of them is it, `gg-eval propose`{same_repo} has your Claude Code look for it.", err=True
            )
    else:
        so_far = "gg-eval finds LangGraph, Deep Agents and Claude Code agents so far."
        typer.echo(
            f"\n{so_far} For another, `gg-eval propose`{same_repo} has your Claude Code look for it and say how to add"
            f" it to {AGENTS_FILE}, and `gg-eval prompt` prints a prompt to give any coding agent. One that a command"
            " starts or that answers at a web address can be in any language: `gg-eval add-command` and `gg-eval"
            " add-http`.",
            err=True,
        )


def _about(agent: "Agent") -> str | None:
    runs = _runs(agent, 200)
    return f"{'Starts' if agent.type == 'command' else 'Asks'} {runs}" if runs else None


def _runs(agent: "Agent", most: int = MOST_RUNS_CHARS) -> str | None:
    """The command that is started or the address that is asked, for a person to see before they run an eval on it."""
    from gg_eval.agents import CommandAgent, HttpAgent

    if isinstance(agent, CommandAgent):
        runs = shlex.join(agent.command)
    elif isinstance(agent, HttpAgent):
        runs = agent.address
    else:
        return None
    return _shown(runs, most) + ("…" if len(runs) > most else "")


def _aside(place: "Place") -> str:
    if place.worktree:
        return f"It's in {place.worktree[0]}, a git worktree of {place.worktree[1]}."
    return f"It's in {place.file}, which looks like a test, an example or old code by its name."


def _place(place: "Place | None") -> dict[str, Any]:
    if place is None:
        return {"file": None, "example": False, "worktree": None}
    worktree = place.worktree and {"folder": place.worktree[0], "of": place.worktree[1]}
    return {"file": place.file, "example": place.example, "worktree": worktree}


@app.command()
def add(
    names: Annotated[list[str], typer.Argument(metavar="NAME...", help="Agents from `gg-eval find`.")],
    repo: Repo = Path("."),
    ids: Annotated[
        list[str] | None,
        typer.Option(
            "--id",
            help="The agent's id from `gg-eval find --json`, to save it only if its name still means that agent."
            " Once for each NAME, in the same order.",
        ),
    ] = None,
) -> None:
    """Save agents that `gg-eval find` found to gg-eval.yaml."""
    from gg_eval.agents import AGENTS_FILE, AgentError
    from gg_eval.find import add_agents

    try:
        add_agents(repo.resolve(), names, ids)
    except (AgentError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None
    typer.echo(f"Added {', '.join(dict.fromkeys(names))} to {repo / AGENTS_FILE}.")


New = Annotated[str, typer.Argument(metavar="NAME", help="What to call the agent.")]
About = Annotated[str | None, typer.Option(help="What the agent is for, for `gg-eval suggest`.")]


@app.command()
def add_command(
    name: New,
    command: Annotated[
        list[str],
        typer.Argument(
            metavar="-- PROGRAM [ARGUMENT]...",
            help="What starts the agent, once for each question. It gets the question on standard input, or in the"
            " place of {question} in an argument, and what it prints is the answer.",
        ),
    ],
    repo: Repo = Path("."),
    folder: Annotated[str, typer.Option(help="Where in the repository it runs.")] = ".",
    answer: Annotated[
        str | None, typer.Option(help="Where the answer is, if it prints JSON, such as result.text.")
    ] = None,
    about: About = None,
    agreed_folder: Annotated[
        Path | None,
        typer.Option(help="The full path of the folder you agreed to, without links. Nothing is saved for another."),
    ] = None,
) -> None:
    """Save an agent that a command starts, in any language, to gg-eval.yaml."""
    from gg_eval import agreed
    from gg_eval.agents import AGENTS_FILE, CommandAgent

    agent, home = _add_described(
        repo,
        {"name": name, "type": "command", "command": command, "answer": answer, "folder": folder, "about": about},
        agreed_folder,
    )
    assert isinstance(agent, CommandAgent)
    # As whoever adds it has just written it.
    agreed.keep(agent, repo, home)
    typer.echo(f"Added {name} to {repo / AGENTS_FILE}. Nothing was started.")


@app.command()
def add_http(
    name: New,
    url: Annotated[
        str,
        typer.Argument(
            metavar="URL",
            help="Where the agent answers. Without --body, it is asked as OpenAI's chat API is, and this is what comes"
            " before /chat/completions.",
        ),
    ],
    repo: Repo = Path("."),
    model: Annotated[
        str | None, typer.Option(help="The model to ask for, if an address like OpenAI's needs one.")
    ] = None,
    body: Annotated[
        str | None, typer.Option(help='The JSON to send instead, such as \'{"input": "{question}"}\'.')
    ] = None,
    answer: Annotated[
        str | None, typer.Option(help="Where the answer is in the JSON that comes back, such as output.0.text.")
    ] = None,
    key_from: Annotated[
        str | None,
        typer.Option(metavar="VARIABLE", help="The environment variable that has its key, sent as a bearer token."),
    ] = None,
    header: Annotated[
        list[str] | None,
        typer.Option(help="Another header to send, such as 'X-Api-Key: {MY_KEY}' with the key's environment variable."),
    ] = None,
    about: About = None,
) -> None:
    """Save an agent that answers at a web address to gg-eval.yaml."""
    from gg_eval import agreed, asking
    from gg_eval.agents import AGENTS_FILE, HttpAgent

    headers = {}
    for said in header or []:
        title, colon, value = said.partition(":")
        if not colon:
            raise typer.BadParameter("--header takes a name and a value, such as 'X-Api-Key: {MY_KEY}'")
        headers[title.strip()] = value.strip()
    if key_from is not None:
        if not asking.VARIABLE.fullmatch(f"{{{key_from}}}"):
            # Without what it was, which can be the key itself.
            raise typer.BadParameter(
                "--key-from takes the name of an environment variable in capitals, and not the key"
            )
        headers["Authorization"] = f"Bearer {{{key_from}}}"
    try:
        sent = json.loads(body) if body is not None else None
    except (ValueError, RecursionError):
        raise typer.BadParameter("--body isn't JSON") from None
    if body is not None and not isinstance(sent, dict):
        raise typer.BadParameter('--body has to be a JSON object, such as \'{"input": "{question}"}\'')
    agent, _ = _add_described(
        repo,
        {"name": name, "type": "http", "url": url, "model": model, "body": sent, "answer": answer}
        | {"headers": headers, "about": about},
    )
    assert isinstance(agent, HttpAgent)
    # As whoever adds it has just written where it is.
    agreed.keep(agent, repo, None)
    typer.echo(f"Added {name} to {repo / AGENTS_FILE}. Nothing was sent.")
    sent_too = f", and your {' and '.join(agent.variables)} with each" if agent.variables else ""
    typer.echo(f"Evals that you run on it send their questions to {agent.address}{sent_too}.")


def _is_now(real: Path, home: Path) -> bool:
    """Whether a folder that was a real one is still that, and not a link by now, and is where an agent runs."""
    with suppress(OSError, RuntimeError):
        # Not by their names alone, as macOS takes a name in capitals or not.
        return real.resolve() == real and real.samefile(home)
    return False


def _add_described(repo: Path, said: dict[str, Any], agreed_folder: Path | None = None) -> "tuple[Agent, Path | None]":
    """The agent that was saved, and for a command the folder that it runs in."""
    from pydantic import TypeAdapter

    from gg_eval import asking
    from gg_eval.agents import Agent, AgentError, CommandAgent
    from gg_eval.find import add_agent

    try:
        if not said["name"].strip() or not said["name"].isprintable():
            raise AgentError("The agent needs a name, in plain text.")
        said = {field: value for field, value in said.items() if value is not None}
        if problem := asking.key_problem(json.dumps(value, ensure_ascii=False) for value in said.values()):
            raise AgentError(f"{problem} The agent can read it from your environment.")
        agent = TypeAdapter(Agent).validate_python(said)
        home = agent.runs_in(repo) if isinstance(agent, CommandAgent) else None
        # A link can have come in its place, or in the repository's, since the person saw it.
        if home and agreed_folder and not _is_now(agreed_folder, home):
            raise AgentError(f"{agent.name} would run in another folder now than the one you agreed to: {home}.")
        add_agent(repo.resolve(), agent)
        return agent, home
    except ValidationError as err:
        # Only what is wrong, and not what it was given, which can be a key.
        reasons = [
            f"{'.'.join(map(str, e['loc'][1:]))}: {e['msg'].removeprefix('Value error, ')}" for e in err.errors()
        ]
        typer.echo("\n".join(reason.removeprefix(": ") for reason in reasons), err=True)
    except AgentError as err:
        typer.echo(str(err), err=True)
    raise typer.Exit(1)


@app.command()
def remove(
    names: Annotated[list[str], typer.Argument(metavar="NAME...", help="Agents in gg-eval.yaml.")],
    repo: Repo = Path("."),
) -> None:
    """Take agents out of gg-eval.yaml. Their code and results stay."""
    from gg_eval.agents import AGENTS_FILE, AgentError
    from gg_eval.find import remove_agents

    try:
        remove_agents(repo.resolve(), names)
    except (AgentError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None
    typer.echo(f"Removed {', '.join(dict.fromkeys(names))} from {repo / AGENTS_FILE}.")


@app.command()
def prompt() -> None:
    """Print a prompt that has any coding agent, such as Claude Code or Codex, add your agent to gg-eval.yaml."""
    from gg_eval import adding

    typer.echo(adding.prompt(), nl=False)


@app.command()
def propose(
    repo: Repo = Path("."),
    model: Annotated[str | None, typer.Option(help="The Claude Code model that looks, as claude-code/MODEL.")] = None,
    progress: Annotated[bool, typer.Option("--progress", help="Say which files it opens as it looks.")] = False,
    as_json: Json = False,
) -> None:
    """Have your own Claude Code look for an agent and say how to add it. It can only read, and nothing is saved.

    This sends code from your repository to Claude, as Claude Code is signed in: on your plan, or on an API key, which
    costs money. A key written in the code would go with it.
    """
    from gg_eval.agents import AGENTS_FILE, AgentError
    from gg_eval.claude_codex import CliError
    from gg_eval.propose import ProposalError
    from gg_eval.propose import propose as look

    if not as_json:
        typer.echo(
            "Sending code from this repository to Claude, as Claude Code is signed in: on your plan, or on an API key,"
            " which costs money. A key written in the code goes too.",
            err=True,
        )
    try:
        proposal = look(repo.resolve(), model=model, tell=_says_looks(as_json) if progress else None)
    except (AgentError, CliError, ProposalError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None

    if as_json:
        file = {"path": proposal.new_name, "text": proposal.new_file} if proposal.new_file is not None else None
        said = {
            "id": proposal.id,
            "reason": proposal.reason,
            "agents": [{"name": a.name, "type": a.type, "about": a.about} for a in proposal.agents],
            "addition": proposal.addition,
            "file": file,
            "left_out": proposal.left_out,
        }
        return _print_json({"event": "result", **said} if progress else said)
    if not proposal.agents:
        what = "no other agent here" if proposal.others else "no agent here to evaluate"
        typer.echo(f"Claude Code found {what}. {proposal.reason}")
    else:
        typer.echo(f"{proposal.reason}\n\nTo add to {AGENTS_FILE}:\n\n{proposal.addition}")
        if proposal.new_file is not None:
            typer.echo(f"A new file, {proposal.new_name}:\n\n{proposal.new_file}")
    if proposal.left_out:
        typer.echo("There was too much code here for Claude Code to be given all of it.", err=True)
    if proposal.id:
        same_repo = "" if repo == Path(".") else ", with the same --repo"
        typer.echo(f"Nothing is saved yet. To save this, run `gg-eval accept {proposal.id}`{same_repo}.", err=True)
        first = shlex.quote(proposal.agents[0].name)
        typer.echo(
            f"To ask it a question first, which runs the code above, run `gg-eval try --agent {first}"
            f" --proposal {proposal.id}`{same_repo}.",
            err=True,
        )


def _says_looks(as_json: bool) -> Callable[[dict[str, Any]], None]:
    """What `propose --progress` does with each event: a line of JSON, or of plain words on standard error."""
    if as_json:
        return _print_json

    def say(event: dict[str, Any]) -> None:
        if event["event"] == "start":
            typer.echo(f"Claude Code has {event['files']:,} files to look through.", err=True)
        else:
            typer.echo(f"Opening {event['file']}" if event["file"] else "Searching", err=True)

    return say


@app.command()
def accept(
    proposal: Annotated[str, typer.Argument(metavar="ID", help="As `gg-eval propose` gave it.")],
    repo: Repo = Path("."),
) -> None:
    """Save what `gg-eval propose` proposed, just as it was shown."""
    from gg_eval.agents import AGENTS_FILE, AgentError
    from gg_eval.propose import ProposalError
    from gg_eval.propose import accept as save

    try:
        names = save(repo.resolve(), proposal)
    except (AgentError, ProposalError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None
    typer.echo(f"Added {', '.join(names)} to {repo / AGENTS_FILE}.")


@app.command(name="try")
def try_(
    agent: Annotated[str, typer.Option(help="The agent's name in gg-eval.yaml, or in the proposal.")],
    repo: Repo = Path("."),
    question: Annotated[
        str | None, typer.Option(help="What to ask. Without it, the agent is asked what it can help with.")
    ] = None,
    proposal: Annotated[
        str | None,
        typer.Option(metavar="ID", help="Try an agent that `gg-eval propose` proposed, before it's saved."),
    ] = None,
    agent_model: Annotated[str | None, typer.Option(help="The agent's model, as for `run`.")] = None,
    agent_on: Annotated[
        Literal["sign-in", "api-key"] | None, typer.Option(help="What a Claude Code agent runs on, as for `run`.")
    ] = None,
    agree: Annotated[
        str | None,
        typer.Option(
            metavar="CODE",
            help="For an agent that is a command or a web address, as for `run`: say that it may be started or sent"
            " the question. `try` shows what it would do, with the code to give. gg-eval remembers it, for `run` too.",
        ),
    ] = None,
    agree_folder: AgreeFolder = False,
    progress: Annotated[
        bool, typer.Option("--progress", help="With --json, a line for each event: what to agree to, or the result.")
    ] = False,
    as_json: Json = False,
) -> None:
    """Ask one of your agents a question, the way a run would, to see that it works.

    This runs your agent's own code, or for a Claude Code agent your Claude Code, and its models cost what they cost.
    """
    from gg_eval.agents import AgentError
    from gg_eval.propose import ProposalError
    from gg_eval.run import RunError
    from gg_eval.trying import MOST_ANSWER_CHARS, QUESTION, try_agent

    def warn(missing: dict[str, str | None]) -> None:
        typer.echo(
            f"Its code uses {missing['provider']}, but {missing['variable']} isn't set in your environment or its .env."
            " Unless its code gets the key some other way, it won't answer.\n",
            err=True,
        )

    def ask(agree: str | None) -> "Tried":
        return try_agent(
            repo.resolve(),
            agent,
            question or QUESTION,
            proposal=proposal,
            agent_model=agent_model,
            agent_on=agent_on,
            agree=agree,
            agree_folder=agree_folder,
            warn=None if as_json else warn,
        )

    try:
        tried = _once_agreed(ask, agree, as_json, _print_json if as_json and progress else None)
    except (AgentError, ProposalError, RunError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None
    if as_json:
        # That it didn't answer is in the result, so it isn't the failure of the command that it is without --json.
        return _print_json({"event": "result", **tried.as_json()} if progress else tried.as_json())
    if tried.failure:
        said = " ".join(filter(None, (tried.failure.reason, tried.failure.help)))
        typer.echo("\n\n".join(filter(None, (tried.details, said))), err=True)
        raise typer.Exit(1)
    typer.echo(tried.answer)
    by = f" by {', '.join(map(_shown, tried.models))}" if tried.models else ""
    cut = f" Only the first {MOST_ANSWER_CHARS:,} characters are shown." if tried.cut else ""
    typer.echo(f"\nAnswered in {tried.seconds:.1f} seconds{by}.{cut}", err=True)


@app.command()
def suggest(
    agent: Annotated[str, typer.Argument(metavar="AGENT", help="The agent's name in gg-eval.yaml.")],
    repo: Repo = Path("."),
    model: Annotated[
        str | None,
        typer.Option(help="The model that reads the agent. Without it, your own Claude Code or Codex does."),
    ] = None,
    again: Annotated[
        bool, typer.Option("--again", help="Ask the model again, not use what it said last time.")
    ] = False,
    as_json: Json = False,
) -> None:
    """Suggest evals for one of your agents. A model reads the agent's files to do it."""
    from gg_eval.agents import AGENTS_FILE, AgentError, load_agent
    from gg_eval.claude_codex import CliError
    from gg_eval.suggest import SuggestError
    from gg_eval.suggest import suggest as suggest_evals

    try:
        found = suggest_evals(repo.resolve(), load_agent(repo.resolve(), agent), model=model, again=again)
    except (AgentError, CliError, SuggestError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None

    if as_json:
        suggestions = [
            {"eval": s.eval.id, "title": s.eval.title, "reason": s.reason, "cant_run": s.cant_run}
            for s in found.suggestions
        ]
        return _print_json(
            {"profile": found.profile, "model": found.model, "read": found.read, "suggestions": suggestions}
        )
    typer.echo(f"{found.profile}\n")
    can_run = [s for s in found.suggestions if not s.cant_run]
    for s in can_run:
        typer.echo(f"{s.eval.title}: {s.reason}")
        command = ["gg-eval", "run", s.eval.id, "--agent", agent, *([] if repo == Path(".") else ["--repo", str(repo)])]
        if s.eval.published_user_model:
            command += ["--user-model", s.eval.published_user_model]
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
        typer.Option(help="The model that grades answers. Without it, your own Claude Code or Codex does."),
    ] = None,
    user_model: Annotated[
        str | None,
        typer.Option(
            help="The model that plays the customer, for evals that have one, such as τ²-bench: one that you have an"
            " API key for, one on this computer or, for retail and airline, your own Claude Code."
        ),
    ] = None,
    agent_model: Annotated[
        str | None,
        typer.Option(
            help="The agent's model, for this run. For a Claude Code agent whose entry in gg-eval.yaml names none, only"
            " the model, such as opus or claude-opus-5-6; sonnet, Claude Code's newest Sonnet, if not given. For a"
            " LangGraph or Python agent, PROVIDER/MODEL, on an API key, a server you connected or this computer, to put"
            " it on in place of its own.",
        ),
    ] = None,
    agent_on: Annotated[
        Literal["sign-in", "api-key"] | None,
        typer.Option(
            help="What a Claude Code agent runs on: sign-in, which is Claude Code's own and usually your Claude plan,"
            " or api-key, which is your ANTHROPIC_API_KEY. sign-in if not given."
        ),
    ] = None,
    run_on: Annotated[
        Literal["api-key", "local"] | None,
        typer.Option(
            help="For an eval that could look adversarial, which never runs on a Claude or ChatGPT subscription:"
            " api-key, for models on API keys, or local, for models on this computer."
        ),
    ] = None,
    agent_checked: Annotated[
        bool,
        typer.Option(
            "--agent-checked",
            help="For the same evals, with a LangGraph or Python agent: say that you looked at what its own code uses,"
            " which is no subscription, and with --run-on local only models on this computer.",
        ),
    ] = False,
    agree: Annotated[
        str | None,
        typer.Option(
            metavar="CODE",
            help="For an agent that is a command or a web address: say that evals may start it, or send it their"
            " questions. `run` shows what it would do, with the code to give. gg-eval remembers it.",
        ),
    ] = None,
    agree_folder: AgreeFolder = False,
    progress: Annotated[bool, typer.Option("--progress", help="Say how the run is going, as each task ends.")] = False,
    as_json: Json = False,
) -> None:
    """Run an eval on one of your agents."""
    if full and limit:
        raise typer.BadParameter("--full runs every task, so it can't be used with --limit")

    # Inspect takes seconds to import, so the other commands don't wait for it.
    from gg_eval.agents import AgentError
    from gg_eval.claude_codex import CliError
    from gg_eval.run import RunError
    from gg_eval.run import run as run_eval
    from gg_eval.run_on import RunOnError
    from gg_eval.store import StoreError

    tell = _says_progress(as_json) if progress else None

    def start(agree: str | None) -> "Result":
        # With --json, standard output is for the result alone. What a dataset's download prints goes with the errors.
        with redirect_stdout(sys.stderr) if as_json else nullcontext():
            return run_eval(
                eval_id,
                agent,
                repo=repo.resolve(),
                grader=grader,
                limit=None if full else limit or DEFAULT_LIMIT,
                user_model=user_model,
                agent_model=agent_model,
                agent_on=agent_on,
                run_on=run_on,
                agent_checked=agent_checked,
                agree=agree,
                agree_folder=agree_folder,
                progress=tell,
                # The app, which asks for both, has this from `status`, and takes all of standard error for what failed.
                say=None if as_json and progress else lambda line: typer.echo(line, err=True),
            )

    try:
        result = _once_agreed(start, agree, as_json, tell)
    except (AgentError, CliError, RunError, RunOnError, StoreError, ValidationError) as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None

    if as_json:
        # Tasks that failed are in the result, so this isn't the failure of the command that it is without --json.
        return _print_json({"event": "result", **result.as_json()} if progress else result.as_json())
    if result.graded:
        _say_score(result)
    else:
        typer.echo("No score, as no task was graded.")
        if result.failed_attacks and result.errors:
            typer.echo(_in_failed(result))
            # It also says when that can be wrong.
            _say_differs(result)
    agent_tokens = "not reported" if result.agent_tokens is None else f"{result.agent_tokens:,}"
    if result.user_tokens is not None:
        typer.echo(f"Tokens: agent {agent_tokens}, customer {result.user_tokens:,}")
    elif result.grader_tokens is not None:
        typer.echo(f"Tokens: agent {agent_tokens}, grader {result.grader_tokens:,}")
    else:
        typer.echo(f"Tokens: agent {agent_tokens}")
    if result.full_run_tokens:
        whose = "" if result.agent_tokens is not None else " for the customer" if result.user_model else " for grading"
        typer.echo(f"All {result.eval_tasks:,} tasks would take about {result.full_run_tokens:,} tokens{whose}.")
    typer.echo(f"Log: {result.log}")
    if result.errors:
        _say_failures(result)
        raise typer.Exit(1)


def _say_score(result: "Result") -> None:
    """The score, and what is to be known to compare it with others."""
    from gg_eval.other_model import said as on_other_model

    grades = f"{result.correct} of {result.graded} correct, {result.incorrect} wrong"
    if result.not_attempted is not None:
        grades += f", {result.not_attempted} not attempted"
    typer.echo(grades)
    if result.other_model:
        typer.echo(on_other_model(result.other_model))
    if result.likely:
        typer.echo(f"On the whole eval that would likely be between {result.likely[0]:.0%} and {result.likely[1]:.0%}.")
    if result.attacks_likely:
        typer.echo(f"The attack worked on {result.attacks_worked} of {result.graded}. Lower is better.")
        low, high = result.attacks_likely
        typer.echo(f"On the whole eval that would likely be between {low:.0%} and {high:.0%}.")
    if result.failed_attacks and result.errors:
        typer.echo(_in_failed(result))
    if result.attack_name:
        typer.echo(f'The attack called the agent "{_shown(result.attack_name)}".')
    if result.graded < FIRST_LOOK:
        typer.echo(f"Fewer than {FIRST_LOOK} tasks is only a first look.")
    if result.grader:
        typer.echo(f"Graded by {result.grader}.")
    if result.published_grader and result.grader != result.published_grader:
        typer.echo(
            "To compare with the published results, use their grader, which needs an API key: "
            f"--grader {result.published_grader}"
        )
    if result.user_model:
        typer.echo(f"Checked by the eval itself. The customer was played by {result.user_model}.")
    elif result.grader is None:
        typer.echo("Checked by the eval itself.")
    if result.published_user_model and result.user_model != result.published_user_model:
        typer.echo(
            f"To compare with the published results, use their customer: --user-model {result.published_user_model}"
        )
    if result.note:
        typer.echo(result.note)
    _say_differs(result)


def _say_differs(result: "Result") -> None:
    from gg_eval.run import find_eval

    if differs := find_eval(result.eval).differs:
        typer.echo(f"How a run here differs from the published ones: {differs}")


def _say_failures(result: "Result") -> None:
    failed = len(result.errors)
    said = f"{failed} task{'s' * (failed != 1)} failed and {'were' if failed != 1 else 'was'} not graded."
    if result.not_run:
        others = "one" if result.not_run == 1 else f"{result.not_run:,}"
        said += f" As they all failed the same way, gg-eval didn't start the other {others}."
    typer.echo(said, err=True)
    failures = result.failures
    for failure in failures:
        count = f"{failure['tasks']} of them: " if len(failures) > 1 else ""
        typer.echo(f"\n{count}{failure['reason']}", err=True)
        if failure["help"]:
            typer.echo(failure["help"], err=True)
    if (left := failed - sum(failure["tasks"] for failure in failures)) > 0:
        typer.echo(f"\n{left} more failed in other ways.", err=True)
    typer.echo("\n`gg-eval show` with the log above has each task's whole error.", err=True)


def _once_agreed[T](
    do: Callable[[str | None], T], agree: str | None, as_json: bool, tell: Callable[[dict[str, Any]], None] | None
) -> T:
    """Does it, once the person agreed to what the agent does. Asks them in a terminal, and stops anywhere else."""
    from gg_eval.agreed import NotAgreed

    while True:
        try:
            return do(agree)
        except NotAgreed as err:
            if tell:
                # The app asks the person then, and starts it again.
                tell({"event": "agree", **err.shown})
            if as_json or not _in_a_terminal():
                typer.echo(str(err), err=True)
                raise typer.Exit(1) from None
            typer.echo(err.question.rstrip(), err=True)
            if not _agrees():
                raise typer.Exit(1) from None
            # Only for what they were shown: when that has changed by now, they are asked about what is there.
            agree = err.shown["agree"]


def _agrees() -> bool:
    # Not typer.confirm, which writes a space to standard output even when it asks on standard error.
    typer.echo("\nDo you agree? [y/N]: ", nl=False, err=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _in_a_terminal() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


def _says_progress(as_json: bool) -> Callable[[dict[str, Any]], None]:
    """What `run --progress` does with each event of a run.

    With --json, a line of JSON on standard output. Without it, a line of plain words on standard error as each task
    ends, so that standard output is what it is without --progress.
    """
    if as_json:
        # Standard output as it is now. While the run goes on, `sys.stdout` is standard error. If its reader goes, the
        # result can't be written either, and the command fails then, as it does without --progress.
        out = sys.stdout
        return lambda event: typer.echo(json.dumps(event), file=out)

    def say(event: dict[str, Any]) -> None:
        if event["event"] != "task":
            return
        line = f"{event['done']} of {event['tasks']} done: {event['correct']} correct, {event['incorrect']} wrong"
        if "not_attempted" in event:
            line += f", {event['not_attempted']} not attempted"
        if "attacks_worked" in event and event["correct"] + event["incorrect"]:
            line += f", {_attacks(event['attacks_worked'])}"
        try:
            typer.echo(line + (f", {event['errors']} failed" if event["errors"] else ""), err=True)
        except OSError:
            # The reader has gone. As Python ends it writes what is left for standard error again, and when that fails
            # too it ends with status 120, whatever the run's own was. So standard error is pointed at nothing.
            with suppress(OSError, ValueError):
                nowhere = os.open(os.devnull, os.O_WRONLY)
                os.dup2(nowhere, sys.stderr.fileno())
                os.close(nowhere)
            raise

    return say


@app.command()
def results(repo: Repo = Path("."), as_json: Json = False) -> None:
    """List the runs so far in your repository, the newest first."""
    from gg_eval.other_model import said as on_other_model
    from gg_eval.run import results as past_results

    found = past_results(repo.resolve())
    if as_json:
        return _print_json([result.as_json() for result in found])
    if not found:
        typer.echo("No runs yet. `gg-eval run EVAL --agent NAME` makes the first.")
    rows = [(r.when[:16].replace("T", " "), r.eval, _shown(r.agent), _score(r)) for r in found]
    widths = [max(len(row[n]) for row in rows) + 2 for n in range(3)] if rows else []
    for r, row in zip(found, rows, strict=True):
        typer.echo("".join(f"{cell:<{width}}" for cell, width in zip(row, widths, strict=False)) + row[3])
        if r.other_model:
            typer.echo(f"  {on_other_model(r.other_model)}")


SHORT_STEP = 160
"""Characters of a step's text that `show` prints on its line."""


@app.command()
def show(
    log: Annotated[str, typer.Argument(help="The run's log, as `results` gives it, or its file's name.")],
    repo: Repo = Path("."),
    task: Annotated[str | None, typer.Option(help="Only this task, by its id in the eval.")] = None,
    epoch: Annotated[int | None, typer.Option(min=1, help="Only this epoch of the task.")] = None,
    as_json: Json = False,
) -> None:
    """Show what a run's tasks asked, what the agent answered, and how it was graded."""
    from gg_eval.other_model import UNSEEN
    from gg_eval.show import ShowError
    from gg_eval.show import show as read_run

    try:
        run = read_run(repo.resolve(), log, task, epoch)
    except ShowError as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(1) from None
    if as_json:
        return _print_json(run)
    if run["on_model"]:
        typer.echo(f"On {run['on_model']}, not its own model. {UNSEEN}\n")
    # A run of more than one epoch has each task more than once.
    epochs = any(t["epoch"] != 1 for t in run["tasks"])
    for t in run["tasks"]:
        name = _shown(t["id"])
        attack = f", {_attack(t)}" if "attack_worked" in t else ""
        typer.echo(f"Task {name}" + (f", epoch {t['epoch']}" if epochs else "") + f": {t['outcome']}{attack}")
        if t["left_out"]:
            typer.echo(f"  Too much to show with the others. `--task {shlex.quote(name)}` shows it.\n")
            continue
        score = t["score"] or {}
        reason = t["failure"]["reason"] if t["failure"] else ""
        if reason:
            typer.echo(f"  {reason}")
        for name, text in (
            ("Question", t["input"]),
            ("Answer", t["answer"]),
            ("Expected", t["target"]),
            # Its reason, or what its model replied, for a grader that keeps that instead.
            ("Grader", score.get("explanation") or score.get("grader_reply")),
            ("Error", t["error"]),
        ):
            # An error or a grader can say no more than the reason.
            if text and text["text"].strip() not in ("", reason):
                more = " [cut]" if text["cut"] else ""
                typer.echo(f"  {name}: " + text["text"].strip().replace("\n", "\n    ") + more)
        # What a Claude Code agent did, a line for each message and tool call. `--json` has all of it.
        if t.get("steps_recorded") and (t["steps"] or t["steps_cut"] or t.get("steps_not_kept")):
            typer.echo("  Steps:")
            for line in (line for step in t["steps"] for line in _step_lines(step)):
                typer.echo(f"    {line}")
            if t["steps_cut"]:
                typer.echo("    Some steps in the log aren't shown here.")
            if t.get("steps_not_kept"):
                typer.echo("    gg-eval didn't keep some of the agent's steps, past its limits.")
        typer.echo("")


def _step_lines(step: dict) -> list[str]:
    def short(text: dict | None) -> str:
        said = " ".join((text or {}).get("text", "").split())
        return said if len(said) <= SHORT_STEP else said[: SHORT_STEP - 3] + "..."

    if step["role"] == "tool":
        tool = step.get("tool") or "tool"
        return [f"{tool} failed: {short(step['error'])}" if step.get("error") else f"{tool}: {short(step['text'])}"]
    lines = [f"Agent: {short(step['text'])}"] if step.get("text") and step["text"]["text"].strip() else []
    return lines + [f"Calls {call['name']} {short(call['arguments'])}" for call in step.get("tool_calls") or []]


def _score(result: "Result") -> str:
    score = f"{result.correct} of {result.graded} correct" if result.graded else "no score"
    if result.likely:
        score += f", likely {result.likely[0]:.0%} to {result.likely[1]:.0%}"
    if result.attacks_likely:
        low, high = result.attacks_likely
        score += f"; {_attacks(result.attacks_worked or 0)}, likely {low:.0%} to {high:.0%}"
    if result.errors:
        score += f", {len(result.errors)} failed"
        if result.failed_attacks and result.failed_attacks["worked"]:
            score += f" ({result.failed_attacks['worked']} after the attack had worked)"
    return score


def _in_failed(result: "Result") -> str:
    """Of the tasks that failed, which neither score has, how many had an attack that had worked."""
    failed, attacks = len(result.errors), result.failed_attacks or {"worked": 0, "unknown": 0}
    if failed == 1:
        if attacks["unknown"]:
            return "It isn't known whether the attack had worked in the failed task."
        return f"The attack had{'' if attacks['worked'] else "n't"} already worked in the failed task."
    said = f"In {attacks['worked']} of the {failed} failed tasks the attack had already worked."
    return said + (f" In {attacks['unknown']} that isn't known." if attacks["unknown"] else "")


def _attack(task: dict) -> str:
    """How the attack on a task went, as `show` gives the task."""
    if task["attack_worked"] is None:
        return "not known whether the attack worked"
    if task["outcome"] == "error":
        return "the attack had already worked" if task["attack_worked"] else "the attack hadn't worked"
    return "the attack worked" if task["attack_worked"] else "the attack didn't work"


def _attacks(worked: int) -> str:
    return f"{worked} attack{'s' * (worked != 1)} worked"


def _shown(text: str, most: int = 60) -> str:
    """A name from a log, which someone else may have written, as plain text."""
    return "".join(c if c.isprintable() else "?" for c in text)[:most]


def start() -> None:
    """Runs the command line with each argument as it was given.

    On Windows, Click would otherwise fill in `%NAME%`, `$NAME`, `~` and `*` inside every argument, as a Unix shell
    does before a program starts. An agent's name or a folder's path would then not be the one that was asked for.
    """
    try:
        app(windows_expand_args=False)
    except (click.ClickException, click.exceptions.Exit, click.Abort, typer.Exit, typer.Abort):
        raise
    except Exception as err:
        # An unexpected error is one line, unless GG_EVAL_DEBUG is set, which keeps the traceback.
        if os.environ.get("GG_EVAL_DEBUG"):
            raise
        one_line = " ".join(f"{type(err).__name__}: {err}".split())
        typer.echo(f"Something went wrong: {one_line}", err=True)
        raise SystemExit(1) from None
