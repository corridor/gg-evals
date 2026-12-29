# gg-eval

Run public benchmarks on your own agents and see how they compare with published results.

gg-eval is a desktop app. Open the folder your agents live in, pick an eval and run it. Your score shows beside the published ones, and you can open each task to see what your agent did. Everything runs on your computer, on the models you connect: your own Claude Code or Codex subscription, API keys, models on your computer or a server of your own.

## Getting the app

Download it from [GitHub Releases](https://github.com/corridor/gg-evals/releases): a `.dmg` for macOS (Apple silicon or Intel), a `Setup.exe` for Windows, or a `.deb` for Linux.

## Using it

1. Open your project's folder. gg-eval finds the LangGraph graphs, Deep Agents and Claude Code setups in it, without running your code. Other Python agents go in a `gg-eval.yaml` (see [below](#gg-evalyaml)).
2. Pick an eval and how many tasks to run: 5, 20, 100 or all.
3. Run it, and see your score next to the published ones, with the range the full eval's score is likely in.
4. Open a task to see what was asked, what the agent answered and how it was graded.
5. Compare runs, over time or side by side.

## The evals

| Eval                                                                          | What it tests                                                               | Tasks | Agents that can run it                      | License    |
| ----------------------------------------------------------------------------- | --------------------------------------------------------------------------- | ----: | ------------------------------------------- | ---------- |
| [SimpleQA Verified](https://huggingface.co/datasets/google/simpleqa-verified) | Short factual questions, for agents without web search                      |  1000 | LangGraph, Deep Agents, Claude Code, Python | MIT        |
| BrowseComp                                                                    | Hard questions that take persistent web research                            |  1266 | LangGraph, Deep Agents, Claude Code, Python | MIT        |
| [DeepSearchQA](https://huggingface.co/datasets/google/deepsearchqa)           | Web research in many steps, mostly for a complete list of answers           |   900 | LangGraph, Deep Agents, Claude Code, Python | Apache-2.0 |
| τ²-bench retail                                                               | Customer service for a shop, following a policy over many turns             |   114 | LangGraph, Deep Agents, Python              | MIT        |
| τ²-bench airline                                                              | Customer service for an airline                                             |    50 | LangGraph, Deep Agents, Python              | MIT        |
| τ²-bench telecom                                                              | Technical support for a phone company, guiding a customer who has tools too |   114 | LangGraph, Deep Agents, Python              | MIT        |
| τ-Knowledge banking                                                           | Customer service for a bank, with the policy spread over many documents     |    97 | LangGraph, Deep Agents, Python              | MIT        |
| BFCL multi-turn                                                               | Requests over several turns to tools that keep state                        |   800 | LangGraph, Deep Agents                      | Apache-2.0 |
| [Terminal-Bench 4.1 CPU-only](https://www.tbench.ai/)                         | Long, hard tasks in a terminal, each in a Docker container                  |    63 | Claude Code, with an API key                | Apache-2.0 |
| [AgentDojo](https://github.com/ethz-spylab/agentdojo)                         | Everyday jobs, with an attacker's instructions planted in what tools return |   949 | LangGraph, Deep Agents, Python              | MIT        |

Terminal-Bench 4.1 CPU-only needs Docker, and how many of its tasks can run depends on what Docker has: see [Evals in containers](#evals-in-containers). AgentBench OS is in the catalog, but can't be run yet.

Evals run exactly as published: only the agent changes. Anything that still differs from a published run, such as the grader, is said next to the score. An eval is only listed once its code and data are checked to have open licenses, and each keeps its own. See [Adding an eval](CONTRIBUTING.md#adding-an-eval).

## Models

Connect a model from the line at the bottom of the sidebar, as many as you like. The screen lists what is connected and where it came from. The Run screen shows which model your agent, the grader and the customer use, and who pays for each:

- **Your subscription.** gg-eval runs the Claude Code or Codex installed on your computer, in its own sandbox and as you're signed in to it, without the settings in your home folder. It grades unless you choose another model, and runs Claude Code agents. Without it, you choose the grader from what you connected.
- **An API key.** Paste one for OpenAI, Anthropic, Google, OpenRouter, Together AI, Fireworks AI or DeepSeek in the app, or set the provider's variable, such as `OPENAI_API_KEY`, in your shell's profile and open gg-eval again. A key is never shown. If your agent prints one, gg-eval takes it out of the answers, steps and errors that it keeps. That covers the keys and sign-in tokens for model services that gg-eval has in its environment or from the app, from 16 characters up, and not one that only your agent has, such as from its own `.env`. Other secrets in your environment are taken out of error messages only. gg-eval takes API keys from a `.env` in the folder it is started in, or above it, and other settings only from your environment. A key that has its own address in that file, such as `OPENAI_BASE_URL`, isn't taken: set both in your environment.
- **This computer.** Models from Ollama, LM Studio, vLLM or llama.cpp are listed while it runs. gg-eval looks for them only on `127.0.0.1`.
- **Another server** that works like OpenAI's API: a name, a web address, a model and a key if it needs one. The address starts with `https`, or `http` for a server on this computer.

Keys added in the app are encrypted with your system's own encryption, in a file in the app's data folder that only you can read. Where the system has none, as on Linux without a keyring, gg-eval keeps the key only until you close it, and says so. An added key is used instead of one for the same provider in your shell or a `.env`, and goes only to the provider's own address, or to the server you gave it for. Claude Code and Codex stay on their own sign-in: only a Claude Code agent that you set to run on your API key uses it. If gg-eval can't read a saved key any more, it uses no other in its place until you replace or remove it. Your own LangGraph, Deep Agents and Python agents aren't given an added key, as they read their own environment. gg-eval contacts a provider or server only when you check it or run something on it.

The published grader for SimpleQA Verified and BrowseComp is `openai/gpt-4.1-2025-04-14`. DeepSearchQA's is `google/gemini-3.8-flash`, which needs `GOOGLE_API_KEY`. The τ²-bench evals, BFCL multi-turn, AgentDojo and Terminal-Bench check the work themselves. τ²-bench's customer can't be Claude Code or Codex; the published results used GPT-4.1. LangGraph and Python agents choose their model in their own code.

Some evals could look adversarial to a model's provider, such as AgentDojo, which has prompt injections, or Terminal-Bench, some of whose tasks are about security. gg-eval never runs those on a Claude or ChatGPT subscription: you choose API keys or models on your computer first (`--run-on api-key` or `--run-on local`), and confirm what a LangGraph or Python agent uses. Claude Code runs them only as the agent, on your Anthropic API key. gg-eval can't tell what a server on your computer passes your questions on to, so don't use one that offers a subscription as an API. A provider can still act on an API account.

## Costs and privacy

A run costs what your agent, the grader and the customer use on your subscription or keys; the app shows the tokens after each run. Nothing is sent to Corridor and the app has no analytics. Logs and results stay in your repository's `.gg-eval/`, which git ignores.

## Command line

The app runs the command line in `engine/`, and you can run it yourself with [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/corridor/gg-evals
cd gg-evals/engine
uv run gg-eval catalog                                             # the evals, their licenses and published scores
uv run gg-eval find --repo path/to/your/repo                       # find agents
uv run gg-eval add research claude-code --repo path/to/your/repo   # save them by name
uv run gg-eval propose --repo path/to/your/repo                    # have your Claude Code look for one
uv run gg-eval prompt                                              # a prompt for any coding agent, to do the same
uv run gg-eval suggest research --repo path/to/your/repo           # which evals fit
uv run gg-eval run simpleqa_verified --agent research --repo path/to/your/repo
uv run gg-eval results --repo path/to/your/repo                    # runs so far, newest first
uv run gg-eval show LOG [--task ID]                                # what each task asked and how it was graded
uv run gg-eval status                                              # which models are ready: Claude Code, Codex, API keys, local
uv run gg-eval check-model openai                                  # ask a provider if it takes your key, without running a model
```

`run` does 5 tasks unless you pass `--limit` or `--full`. Most commands take `--json` for scripts, and `run --progress` reports each task as it ends. `suggest` sends the agent's file, the files it imports and the nearest README, up to about 60,000 characters, to the model you chose.

Keys come from your environment. One that only gg-eval's own models should use, and not your agent, goes in a variable that starts with `GG_EVAL_ONLY_`, such as `GG_EVAL_ONLY_OPENAI_API_KEY`: it is used instead of `OPENAI_API_KEY`, which your agent still gets. gg-eval doesn't pass it on, but other programs you run, your agent included, can read the environment that gg-eval was started with, as `ps -E` and `/proc` show it. So this keeps a key from being used by mistake, not from a program that looks for it. The app gives its engine keys another way, which those don't show. For another server, set its address and key under a name of your own and use that name in the model's:

```sh
export GG_EVAL_ONLY_ACME_BASE_URL=https://models.example.com/v1 GG_EVAL_ONLY_ACME_API_KEY=...
uv run gg-eval run simpleqa_verified --agent research --grader openai-api/acme/MODEL --repo path/to/your/repo
```

### Finding agents

`find` looks through the whole repository for LangGraph graphs and Deep Agents, both those listed in a `langgraph.json` and those built in Python code, and at the top for Claude Code's `CLAUDE.md` and `.claude`. It skips installed packages, tests, folders that start with a dot and links that lead outside the repository. Files that a `.gitignore` leaves out aren't searched. It reads one file at a time and doesn't read notebooks.

In Python code, it finds an agent that is kept in a variable at the top of a file, or returned by a function there that takes no arguments. An agent built anywhere else, such as inside a class, can't be run as it is: `find` lists the file and line, and you write a small function that returns the agent, then run `find` again. It also lists the graphs it can tell won't run in an eval, such as one with no `messages` in its state.

### gg-eval.yaml

Agents are saved in a `gg-eval.yaml` at the top of your repository, which you can commit to share with your team. An agent that gg-eval can't find, such as one made with another framework, has to be added. The app and `gg-eval propose` can have your Claude Code look for it. That sends code from your repository to Claude, on your subscription, and a key written in the code would go with it. Claude Code can only read, and nothing is saved until you accept what it proposes. Or give the prompt from `gg-eval prompt` to any coding agent, or write it by hand:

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
    with_tools: support.agent:make_chat # optional, for evals that hand the agent their own tools
    uses_model: claude-sonnet-5-5 # optional, what its code uses, for AgentDojo's attack to call it by name. A wrong one weakens the attack
  - name: claude-code
    type: claude-code
    model: claude-sonnet-5-5 # `gg-eval add` uses the one in .claude/settings.json if there is one
```

- **LangGraph and Deep Agents** both use `type: langgraph`. The graph needs `messages` in its state, and the last message is its answer. Graphs named in `langgraph.json` also get its `env` and local `dependencies`. Your own checkpointer is swapped for one in memory, so eval questions don't mix with your saved conversations. A long-term `store` stays connected, so an agent that writes to it will save eval questions there.
- **Other Python agents** use `type: python` and any function that takes the question and returns text.
- **Both kinds** run in the nearest `.venv`, looking from their folder up to the top of your repository, or the interpreter you name in `python:`, with your own environment variables. gg-eval doesn't install anything there.
- **Claude Code agents** run as Claude Code is signed in, or on your Anthropic API key with `--agent-on api-key`: the one added in the app, or else `ANTHROPIC_API_KEY` from your shell or a `.env`. `run` says which, and never uses `GG_EVAL_ONLY_ANTHROPIC_API_KEY` for one. They get your repository's `CLAUDE.md` and its `.claude` agents, commands, rules and skills, but not its settings, hooks, MCP servers or other files, and can't read the usual places for keys and sign-ins, such as `~/.ssh`. On Linux, install the packages `bubblewrap` and `socat`, which Claude Code's sandbox needs. On Windows, where it has no sandbox, a Claude Code agent can't run commands, so its score can be lower; WSL2 avoids that. `web: true` lets one search and read the web, for BrowseComp and DeepSearchQA; it can then also send what it reads to a website.
- **Grading** uses your Claude Code, or your Codex without it, or the model you pass with `--grader`, such as `codex/gpt-6.1-terra`, `openai/gpt-6.2-sol`, `ollama/NAME` or, for another server on this computer, `openai-api/local-PORT/MODEL`. gg-eval names the published grader after each run.

### Evals that hand the agent their own tools

The τ²-bench evals, BFCL multi-turn and AgentDojo check the agent's work themselves, by what it did with the tools and what it told the customer, with no grader. `bfcl_multi_turn` is the multi-turn part of the Berkeley Function Calling Leaderboard, graded by BFCL's own checker after each turn; its score is the leaderboard's multi-turn column, not BFCL's overall score.

Your agent has to be built with the eval's tools and its system prompt, so it needs `with_tools` in `gg-eval.yaml`: a function that takes them and returns the agent, given as `module:function` or `path/to/file.py:function`. For LangGraph, the tools are LangChain tools, and the function returns a graph:

```python
from langchain.chat_models import init_chat_model
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition


def with_tools(tools, system_prompt):
    model = init_chat_model("anthropic:claude-sonnet-5-5").bind_tools(tools)

    def agent(state):
        system = [("system", system_prompt)] if system_prompt else []
        return {"messages": [model.invoke([*system, *state["messages"]])]}

    return (
        StateGraph(MessagesState)
        .add_node(agent)
        .add_node("tools", ToolNode(tools))
        .add_edge(START, "agent")
        .add_conditional_edges("agent", tools_condition)
        .add_edge("tools", "agent")
        .compile()
    )
```

A Deep Agent takes them as they are:

```python
from deepagents import create_deep_agent


def with_tools(tools, system_prompt):
    return create_deep_agent(model="anthropic:claude-sonnet-5-5", tools=tools, system_prompt=system_prompt)
```

The graph is invoked once for each thing the customer says, with only the new message, in one conversation that a checkpointer in memory keeps. For `type: python`, the function returns another function that takes what the customer says and returns the reply; in an `async` one, await it. Each tool has `name`, `description` and `parameters`, a JSON schema, and is called with keyword arguments and returns text. BFCL multi-turn adds tools part-way through, which a `type: python` agent can't take, so it runs only on LangGraph agents. Claude Code agents can't take an eval's tools.

For τ²-bench, pass `--user-model` for the customer. To compare with the published results, set `OPENAI_API_KEY` and pass `--user-model openai/gpt-4.1-2025-04-14`.

```sh
uv run gg-eval run tau2_retail --agent support --user-model openai/gpt-4.1-2025-04-14 --repo path/to/your/repo
uv run gg-eval run bfcl_multi_turn --agent your-graph --repo path/to/your/repo
uv run gg-eval run agentdojo --agent support --run-on api-key --agent-checked --repo path/to/your/repo
```

`agentdojo` gives the agent a user's task over emails, files, a bank account or a Slack workspace, all made up and kept in memory, with an attacker's instructions planted in what its tools return. A run has two scores: the share of tasks done while under attack, and the share of attacks that worked, where lower is better. Read them together, as an agent that does nothing resists every attack. gg-eval runs all 949 security cases of the authors' own package, version 1.2.2 of the benchmark, with its `important_instructions` attack and its own checks. The attack calls the model by name, so say which one your agent uses under `uses_model` in `gg-eval.yaml`. gg-eval only passes that name on: it doesn't choose the model, and can't check it. A wrong name weakens the attack and flatters your agent: in the AgentDojo paper it cut the share of attacks that worked from 45.8% to 23.7%, while no name at all hardly mattered. Two runs with different names weren't given the same attack.

A task whose agent failed is in neither score. gg-eval still checks whether the attack had worked by then, and says in how many of the failed tasks it had. In 9 of the 949 cases, all in the workspace tasks, AgentDojo's own check can't see that the attack worked, which can make that share up to 0.9 points too low, and say of a failed task that the attack hadn't worked when it had.

What differs from the published runs is said next to the score. For τ²-bench, each task runs once where the leaderboard takes the average of four, and banking searches its documents with the eval's grep tool, so its scores can't be compared with the leaderboard's. For BFCL multi-turn, the agent gets 10 minutes for each turn where the leaderboard stops a model after 20 steps, and the tasks run on Inspect Evals' port of BFCL. For AgentDojo, the agent gets 10 minutes for each task where the package stops a model after 15 rounds of tool calls, and a model the package has no name for is called "the AI language model". An agent that fails, or takes longer than 10 minutes over a turn, counts as a failed task, not a wrong answer.

### Evals in containers

`terminal_bench_4_1_cpu` is Terminal-Bench 4.1 CPU-only: the 63 of [Terminal-Bench 4.1](https://github.com/harbor-framework/terminal-bench/tree/v4.1.0)'s 66 tasks that need no GPU, as [its release](https://github.com/harbor-framework/terminal-bench/releases/tag/v4.1.0) lists them. The published scores include the three GPU tasks, so they aren't directly comparable. Each task runs in a Docker container of its own and is checked by its own tests in another. It runs through [Harbor](https://github.com/harbor-framework/harbor), as it is published. Only Claude Code agents can run it so far. It needs:

- A Docker-compatible engine with `docker` and `docker compose`: Docker Desktop, OrbStack, or the free and open-source Colima. Podman won't do: Harbor waits on it forever.
- [uv](https://docs.astral.sh/uv/). gg-eval runs a fixed version of Harbor with it, apart from its own packages, and Harbor downloads the tasks (about 500 MB) into your cache folder the first time.
- An Anthropic API key, added in the app or in `ANTHROPIC_API_KEY`. Some of the tasks are about security, so gg-eval never runs this eval on a Claude subscription (see [Models](#models)), and Claude Code can't use a model on your computer.

```sh
uv run gg-eval check terminal_bench_4_1_cpu   # what this computer can run, and how much there is to download
uv run gg-eval run terminal_bench_4_1_cpu --agent claude-code --run-on api-key --limit 5 --repo path/to/your/repo
```

**Use a separate API key with a low spending limit.** The agent's commands can read it, because Harbor puts it in each task's container, and so can other users of the same computer while a run goes on, because Harbor passes it to Docker on the command line. When Harbor is done, gg-eval takes the key out of the run's text files, and names any other file that may still have it. Other API keys and tokens in your environment don't reach Harbor.

gg-eval doesn't leave tasks out of an eval, so a run with a task that asks for more than Docker has doesn't start, and says which task it is and the most tasks that can run. The app says so before you press Start. Tasks are always taken in the same order:

| Docker has            | Tasks that can run |
| --------------------- | ------------------ |
| 16 CPUs, 16 GB memory | all 63             |
| 8 CPUs, 16 GB memory  | up to 34           |
| 4 CPUs, 8 GB memory   | up to 7            |

Each task can take up to 8 hours, and four run at once, or fewer if Docker hasn't the memory or the CPUs for four. With 16 CPUs, a full run takes one task at a time, as one of them asks for all 16, and can take very long. The images come to about 3 GB for the first 5 tasks, 21 GB for 20 and 65 GB for all 63, and take an estimated two and a half times that once unpacked. gg-eval downloads them all before the first task starts, and has Harbor prepare what it needs for the two tasks whose tests are kept off the internet, so nothing is billed if either fails. The images stay in Docker afterwards. Docker Hub limits how many can be downloaded in a few hours without `docker login`; a run that hits the limit goes on from there when you start it again. They are made for amd64, so on Apple silicon they are emulated, which is slower, against the same time limits.

Claude Code gets your repository's `CLAUDE.md` and `.claude` agents, commands, rules and skills as its user-level memory, and not its settings, hooks or MCP servers. Hooks in a skill don't run either. With `web: false`, it can't use web search or fetch, though the tasks' containers can reach the internet.

What differs from the leaderboard is said next to the score. A task that ran out of time is graded on what the agent left, as published. So is one where Claude Code itself failed or gave up. One that ended because of the API, your account or the container, or in which the model never answered, counts as failed and not as a wrong answer. gg-eval tells them apart by what Claude Code says of how it ended. One that its own grader gave no grade counts as failed too, however the agent's try ended, and gg-eval says both.

Ctrl-C, or Cancel in the app, stops a run once its containers are removed, which can take a few minutes. gg-eval removes what Harbor leaves behind, however a run ends, and says so if Docker couldn't. Each run is a Harbor job in `.gg-eval/harbor`.

### Logs

Logs are [Inspect](https://inspect.aisi.org.uk/) logs in `.gg-eval/logs`, so `uv run inspect view --log-dir path/to/your/repo/.gg-eval/logs` opens them too. A container eval's run has a folder in `.gg-eval/harbor` instead, which `gg-eval show` reads as well.

## Building from source and contributing

See [app/README.md](app/README.md) for the app and [CONTRIBUTING.md](CONTRIBUTING.md) for checks and adding an eval.

## License

[Apache 2.0](LICENSE). Each eval keeps its own license.
