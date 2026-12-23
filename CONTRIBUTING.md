# Contributing to gg-eval

Bug reports, fixes and new evals are welcome.

## Reporting a problem

Open an [issue](https://github.com/corridor/gg-evals/issues). To report a vulnerability, use [a private security advisory](https://github.com/corridor/gg-evals/security/advisories/new) instead.

## Setting up

The engine is in `engine/`, written in Python. Install [uv](https://docs.astral.sh/uv/), then:

```sh
git clone https://github.com/corridor/gg-evals
cd gg-evals/engine
uv run gg-eval catalog
```

## Before each commit

Run these in `engine/`. CI runs the same checks, and the tests on Linux, macOS and Windows:

```sh
uv run ruff check .
uv run ruff format .
uv run ty check
uv run pytest
```

gg-eval runs the user's own `claude` and `codex`, and each run spends their subscription, so tests never start the real ones. The `clis` fixture puts fakes in their place.

For the desktop app, run `npm run lint`, `npm run typecheck` and `npm test` in `app/`. CI runs those too.

## Adding an eval

Evals are listed in `engine/src/gg_eval/catalog.yaml`. Before adding one:

1. Find the license of its code and of its data. They are often different. Use the original source: the repository's license file, or the dataset's own page.
2. Check that both are in `OPEN_LICENSES` in `engine/src/gg_eval/catalog.py`. An eval with no stated license, a non-commercial license or extra conditions can't be added. Adding a license to that list needs its own pull request.
3. Record each license with the page you found it on and the date you checked.

Then say how an agent plugs into it:

- `kind` is `question` when a question goes in and an answer comes out, and the agent uses its own tools. It is `tools` when the eval hands the agent tools and a policy, and the agent calls them. It is `container` when the agent works on files and a shell inside a container.
- `needs` lists `web` when the agent needs web access to do well, and `docker` when the eval runs in Docker. Leave it out when it needs neither.
- `tags` are short lowercase words for what the eval tests, such as `research`, `coding` or `tool-calling`. Use the ones other evals already have where they fit.

`tasks` is the number of tasks, taken from the eval's source. The catalog can list an eval before gg-eval can run it.

Evals run as published. Don't change an eval's questions, prompts or grading, even when an agent handles them badly: only the agent changes, so that people can trust the score. If a run has to differ, as when another model does the grading, gg-eval says so next to the score.

An eval that could look adversarial to a model's provider, such as one with prompt injections or harmful requests, needs `could_look_adversarial` in the catalog: one sentence that tells the user why. gg-eval never runs such an eval on a Claude or ChatGPT subscription, or on Claude Code's or Codex's own sign-in. The user chooses API keys or models on their own computer before each run, for the agent, the grader and the customer. A provider may still act on an API account.

Never commit an eval's questions, answers or other data. gg-eval downloads them from their source.

## Opening a pull request

`main` only changes through pull requests. Keep each one to a single change, with tests for it, and update the docs it affects. When it fixes an issue, say `Closes #N` in the description.

## License

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
