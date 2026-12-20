# gg-eval

Run public evals on your own agents.

gg-eval will be a desktop app: pick evals from a searchable catalog, run them on the agents in your repository, and see how each agent did. It's at an early stage. So far there is a command line that finds agents in your repository and runs two evals, SimpleQA Verified and BrowseComp, on LangGraph, Deep Agents, Claude Code and other Python agents.

## Try it

You need [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/corridor/gg-evals
cd gg-evals/engine
uv run gg-eval catalog
```

It lists each eval with how an agent plugs into it and its licenses. A `question` eval asks a question and reads the answer, a `tools` eval hands the agent tools and a policy to follow, and a `container` eval has the agent work on files and a shell inside a container. The catalog also lists evals that gg-eval can't run yet.

Find the agents in your own repository:

```sh
uv run gg-eval find --repo path/to/your/repo
```

It looks through the whole repository for LangGraph graphs and Deep Agents, both those listed in a `langgraph.json` and those built in Python code, and at the top for Claude Code's `CLAUDE.md` and `.claude`. It skips installed packages, tests, folders that start with a dot and links that lead outside the repository. It only reads files and never runs your code.

In Python code, it finds an agent that is kept in a variable at the top of a file, or returned by a function there that takes no arguments. An agent built anywhere else, such as inside a class, can't be run as it is. `find` lists the file and line, and you write a small function that returns the agent, then run `find` again. It also lists the graphs it can tell won't run in an eval, such as one with no `messages` in its state. An agent whose file has relative imports is saved as `package.module:variable` when a folder it's in can be its package, since Python only allows those in a module of a package. In a file that a `langgraph.json` points into, only the graphs named there are found. It reads one file at a time, in the Python version gg-eval runs on, and doesn't read notebooks.

Save the agents you want by name:

```sh
uv run gg-eval add research claude-code --repo path/to/your/repo
```

They go in a `gg-eval.yaml` at the top of your repository, which you can commit to share with your team. Add the agents that gg-eval can't find by hand, such as ones made with other frameworks:

```yaml
agents:
  - name: research
    type: langgraph
    graph: research # a name in your langgraph.json, path/to/file.py:variable or module:variable
    folder: apps/research # where it runs, if that isn't the top of the repository
    python_path: [src] # more folders to import from, if the code isn't installed
    about: Answers research questions with web search. # optional, for `gg-eval suggest`
  - name: support
    type: python
    entry: support.agent:answer # a function that takes the question and returns text
  - name: claude-code
    type: claude-code
    model: claude-sonnet-5-5 # `gg-eval add` uses the one in .claude/settings.json if there is one
```

Ask which evals fit one of them:

```sh
uv run gg-eval suggest research --repo path/to/your/repo
```

A model reads the agent and says in a few lines what it takes the agent to be for, then names the evals from the catalog that would tell you something about it, with a reason for each. By default the model is your own Claude Code or Codex, through [gg-login](https://github.com/corridor/gg-login); `--model` names another. It is sent the agent's own file, the files of your repository that it imports, and the nearest README, up to about 60,000 characters, and gg-eval lists which. Nothing else leaves your machine. Files that are links are not read. If it has the agent wrong, say what the agent is for under `about` in `gg-eval.yaml`. The answer is kept in your own cache folder, not in the repository, until the agent changes or you pass `--again`.

Then run an eval on one of them. It runs 5 tasks unless you pass `--limit` or `--full`:

```sh
uv run gg-eval run simpleqa_verified --agent research --repo path/to/your/repo
```

The evals that run so far are `simpleqa_verified` and `browse_comp`. SimpleQA Verified is meant for agents without web search, and BrowseComp for agents that can browse the web. A Claude Code agent can only do that with `web: true` in `gg-eval.yaml`.

- **LangGraph and Deep Agents** both use `type: langgraph`. The graph needs `messages` in its state, and the last message is its answer. Graphs named in `langgraph.json` also get its `env` and local `dependencies`. Your own checkpointer is swapped for one in memory, so eval questions don't mix with your saved conversations. A long-term `store` stays connected, because its memories are part of your agent, so an agent that writes to it will save eval questions there.
- **Other Python agents** use `type: python` and any function that takes the question and returns text.
- **Both kinds** run in the nearest `.venv`, looking from their folder up to the top of your repository, or the interpreter you name in `python:`, with your own environment variables. gg-eval doesn't install anything there.
- **Claude Code agents** run through [gg-login](https://github.com/corridor/gg-login) on your own Claude plan. They get your repository's `CLAUDE.md` and its `.claude` agents, commands, rules and skills, but not its settings, hooks, MCP servers or other files.
- **Grading** needs a model too. By default gg-eval uses whichever you have connected through gg-login: Claude Code, or Codex if you don't have Claude Code. To compare your score with published ones, use the grader they used. gg-eval names it after each run. For SimpleQA Verified and BrowseComp, set `OPENAI_API_KEY` and pass `--grader openai/gpt-4.1-2025-04-14`. An API key also uses far fewer tokens: Claude Code adds its own long prompt to every call, about 25,000 tokens in our first run.

After a run, gg-eval shows the tokens it used and about how many the whole eval would take. `type: python` agents don't report theirs yet, and LangGraph agents do when their models report them.

Logs go to `.gg-eval/logs` in your repository, which git ignores. They are [Inspect](https://inspect.aisi.org.uk/) logs, so `uv run inspect view --log-dir path/to/your/repo/.gg-eval/logs` opens them.

`gg-eval results` lists the runs so far in a repository, the newest first, from the logs in its `.gg-eval` folder. Each score comes with the range that the score on the whole eval is likely in, going by the tasks that ran, so that 3 of 5 doesn't look the same as 60 of 100.

`gg-eval status` says whether gg-login is running and which of Claude Code and Codex it has found. `status`, `catalog`, `find`, `suggest`, `run` and `results` each take `--json`, which prints the result as one line of JSON for another program to read. Errors stay plain text, on standard error.

## The desktop app

A first version of the app is in `app/`. It shows the same steps in a window: choose your repository, add the agents it finds, pick an eval from the catalog, run it and see the score, and compare each agent's past runs. It runs the command line above to do each one. To try it, with [Node](https://nodejs.org/) 22 and uv installed:

```sh
cd gg-evals/app
npm install
npm start
```

See [app/README.md](app/README.md) to package it or point it at another engine.

## Licenses of the evals

gg-eval only runs an eval after a person has checked that both its code and its data have an open license. The catalog records each license and where it was found. Datasets are never copied into this repository. See [Adding an eval](CONTRIBUTING.md#adding-an-eval).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache 2.0](LICENSE). Each eval keeps its own license.
