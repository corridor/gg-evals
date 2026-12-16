# gg-eval

Run public evals on your own agents.

gg-eval will be a desktop app: pick evals from a searchable catalog, run them on the agents in your repository, and see how each agent did. It's at an early stage. So far there is a command that lists the evals in the catalog, and nothing runs yet.

## Try it

You need [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/corridor/gg-evals
cd gg-evals/engine
uv run gg-eval catalog
```

## Licenses of the evals

gg-eval only runs an eval after a person has checked that both its code and its data have an open license. The catalog records each license and where it was found. Datasets are never copied into this repository. See [Adding an eval](CONTRIBUTING.md#adding-an-eval).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache 2.0](LICENSE). Each eval keeps its own license.
