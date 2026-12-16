# gg-eval

Run public evals on your own agents.

gg-eval will be a desktop app: pick evals from a searchable catalog, run them on the agents in your repository, and see how each agent did. It's at an early stage. So far there is a command line that runs one eval, SimpleQA Verified, on Python agents and Claude Code.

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
  - name: support
    type: python
    entry: support.agent:answer # a function that takes the question and returns text
  - name: claude
    type: claude-code
    model: claude-sonnet-5-5
```

Then run an eval on one of them. It runs 5 tasks unless you pass `--limit` or `--full`:

```sh
uv run gg-eval run simpleqa_verified --agent support --repo path/to/your/repo
```

- **Python agents** run in your repository's `.venv`, or the interpreter you name in `python:`, with your own environment variables.
- **Claude Code agents** run through [gg-login](https://github.com/corridor/gg-login) on your own Claude plan. They get your repository's `CLAUDE.md` and its `.claude` agents, commands, rules and skills, but not its settings, hooks, MCP servers or other files.
- **Grading** needs a model too. By default that is also Claude through gg-login. Claude Code adds its own long prompt to every call, about 25,000 tokens in our first run, so an API key uses far fewer tokens. To use one, pass a model such as `--grader openai/gpt-4.1-2025-04-14`, which graded SimpleQA Verified's published results, and set that provider's key.

After a run, gg-eval shows the tokens it used and about how many the whole eval would take. Python agents don't report theirs yet.

Logs go to `.gg-eval/logs` in your repository, which git ignores. They are [Inspect](https://inspect.aisi.org.uk/) logs, so `uv run inspect view --log-dir path/to/your/repo/.gg-eval/logs` opens them.

## Licenses of the evals

gg-eval only runs an eval after a person has checked that both its code and its data have an open license. The catalog records each license and where it was found. Datasets are never copied into this repository. See [Adding an eval](CONTRIBUTING.md#adding-an-eval).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache 2.0](LICENSE). Each eval keeps its own license.
