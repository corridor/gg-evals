# gg-eval

Run public evals on your own agents.

gg-eval will be a desktop app: pick evals from a searchable catalog, run them on the agents in your repository, and see how each agent did. It's at an early stage. So far there is a command line that runs one eval, SimpleQA Verified, on LangGraph, Deep Agents, Claude Code and other Python agents.

## Try it

You need [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/corridor/gg-evals
cd gg-evals/engine
uv run gg-eval catalog
```

List your agents in a `gg-eval.yaml` at the top of your own repository:

```yaml
agents:
  - name: research
    type: langgraph
    graph: research # a name in your langgraph.json, path/to/file.py:variable or module:variable
  - name: support
    type: python
    entry: support.agent:answer # a function that takes the question and returns text
  - name: claude
    type: claude-code
    model: claude-sonnet-5-5
```

Then run an eval on one of them. It runs 5 tasks unless you pass `--limit` or `--full`:

```sh
uv run gg-eval run simpleqa_verified --agent research --repo path/to/your/repo
```

- **LangGraph and Deep Agents** both use `type: langgraph`. The graph needs `messages` in its state, and the last message is its answer. Graphs named in `langgraph.json` also get its `env` and local `dependencies`. Your own checkpointer is swapped for one in memory, so eval questions don't mix with your saved conversations. A long-term `store` stays connected, because its memories are part of your agent, so an agent that writes to it will save eval questions there.
- **Other Python agents** use `type: python` and any function that takes the question and returns text.
- **Both kinds** run in your repository's `.venv`, or the interpreter you name in `python:`, with your own environment variables. gg-eval doesn't install anything there.
- **Claude Code agents** run through [gg-login](https://github.com/corridor/gg-login) on your own Claude plan. They get your repository's `CLAUDE.md` and its `.claude` agents, commands, rules and skills, but not its settings, hooks, MCP servers or other files.
- **Grading** needs a model too. By default gg-eval uses whichever you have connected through gg-login: Claude Code, or Codex if you don't have Claude Code. To compare your score with published ones, use the grader they used. gg-eval names it after each run. For SimpleQA Verified, set `OPENAI_API_KEY` and pass `--grader openai/gpt-4.1-2025-04-14`. An API key also uses far fewer tokens: Claude Code adds its own long prompt to every call, about 25,000 tokens in our first run.

After a run, gg-eval shows the tokens it used and about how many the whole eval would take. `type: python` agents don't report theirs yet, and LangGraph agents do when their models report them.

Logs go to `.gg-eval/logs` in your repository, which git ignores. They are [Inspect](https://inspect.aisi.org.uk/) logs, so `uv run inspect view --log-dir path/to/your/repo/.gg-eval/logs` opens them.

## Licenses of the evals

gg-eval only runs an eval after a person has checked that both its code and its data have an open license. The catalog records each license and where it was found. Datasets are never copied into this repository. See [Adding an eval](CONTRIBUTING.md#adding-an-eval).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache 2.0](LICENSE). Each eval keeps its own license.
