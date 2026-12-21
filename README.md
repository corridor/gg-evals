# gg-eval

Run public benchmarks on your own agents and see how they compare with published results.

gg-eval is a desktop app. You open the folder your agents live in, and it finds them and lists the evals that fit. You pick one and run it on as many tasks as you like. The app shows your score beside the scores others have published for the same eval, and lets you open each task to see what your agent did. It runs on your own computer, with your own Claude Code or Codex subscription or your own API keys.

## Getting the app

Download the build for your system from [GitHub Releases](https://github.com/corridor/gg-evals/releases):

- macOS: a `.dmg`, for Apple silicon or for Intel
- Windows: a `Setup.exe`
- Linux: a `.deb`

You need [uv](https://docs.astral.sh/uv/) installed. The app doesn't include it, and says where to get it if it can't find it. The first launch sets up the engine, once.

The builds aren't signed yet, so your system will warn you before it opens one.

- **macOS:** try to open the app once. Then go to System Settings › Privacy & Security, scroll down to the message about gg-eval, click Open Anyway and enter your password. You only need to do this the first time.
- **Windows:** SmartScreen may say it protected your PC. Click More info, then Run anyway.

## Using it

1. Open your project's folder.
2. gg-eval looks through it for your agents: LangGraph graphs, Deep Agents and Claude Code. It only reads files and never runs your code. Python agents that it can't find go in a `gg-eval.yaml` at the top of the folder, which the app saves your agents to as well. See [Command line](#command-line) for its format.
3. Pick an eval from the catalog. You can search it and filter it by kind. Each one shows what it tests and the scores published for it.
4. Choose how many tasks to run: 5, 20, 100 or all of them. A first look runs the same 5 tasks every time, so two agents are compared on the same ones.
5. Run it. The app shows how many tasks are done and how many were right.
6. See the score next to the published ones, with the range the score on the whole eval is likely in. A score from 5 tasks is a rough number, and the range says so. Next to each published score is how it was run, since setups differ from yours.
7. Open each task to see what it asked, what the agent answered, what was expected and how it was graded. For evals where the agent uses tools, you can follow its messages and tool calls.
8. Compare runs: one agent's runs over time, or two runs side by side, with the tasks where they differ.

## The evals

| Eval                                                                          | What it tests                                                               | Tasks | Agents that can run it                      | License    |
| ----------------------------------------------------------------------------- | --------------------------------------------------------------------------- | ----: | ------------------------------------------- | ---------- |
| [SimpleQA Verified](https://huggingface.co/datasets/google/simpleqa-verified) | Short factual questions, for agents without web search                      |  1000 | LangGraph, Deep Agents, Claude Code, Python | MIT        |
| BrowseComp                                                                    | Hard questions that take persistent web research                            |  1266 | LangGraph, Deep Agents, Claude Code, Python | MIT        |
| τ²-bench retail                                                               | Customer service for a shop, following a policy over many turns             |   114 | LangGraph, Deep Agents, Python              | MIT        |
| τ²-bench airline                                                              | Customer service for an airline                                             |    50 | LangGraph, Deep Agents, Python              | MIT        |
| τ²-bench telecom                                                              | Technical support for a phone company, guiding a customer who has tools too |   114 | LangGraph, Deep Agents, Python              | MIT        |
| τ-Knowledge banking                                                           | Customer service for a bank, with the policy spread over many documents     |    97 | LangGraph, Deep Agents, Python              | MIT        |
| BFCL multi-turn                                                               | Requests over several turns to tools that keep state                        |   800 | LangGraph, Deep Agents                      | Apache-2.0 |

Terminal-Bench 2.1 and AgentBench OS are in the catalog with their published scores, but gg-eval can't run them yet.

An eval runs exactly as published. You can change the agent, and nothing about the eval. What still differs from a published run, such as the grader or the model that plays the customer, is said next to the score. gg-eval only lists an eval after a person has checked that both its code and its data have an open license. The catalog records each license and where it was found. Datasets are never copied into this repository. See [Adding an eval](CONTRIBUTING.md#adding-an-eval). Each eval keeps its own license.

## gg-login

Grading, suggestions and Claude Code agents need a model. [gg-login](https://github.com/corridor/gg-login) lets gg-eval use the Claude Code or Codex you are already signed in to, so they run on your own subscription. It runs on your computer, and gg-eval talks to it at `127.0.0.1`.

The app walks you through it when a run needs it. You need Node.js 18 or later, and Claude Code or Codex installed and signed in. Then start gg-login in a terminal and leave it open:

```sh
npx -y github:corridor/gg-login
```

The app notices on its own when gg-login is running and which of Claude Code and Codex it found. Evals that check the work themselves, the τ²-bench ones and BFCL multi-turn, don't need it, and a run of one can start without it.

You can use API keys instead:

- For grading, set `OPENAI_API_KEY` and name the grader on the Run screen. To compare with published scores, use the one they used, which the app names for each eval: for SimpleQA Verified and BrowseComp, `openai/gpt-4.1-2025-04-14`. An API key also uses far fewer tokens than Claude Code, which adds its own long prompt to every call: about 25,000 tokens in our first run.
- For the customer in τ²-bench, name a model you have an API key for. The published results used GPT-4.1. gg-login can't play the customer.
- Your own agent uses whatever keys and settings its code does. gg-eval runs it with your environment variables.

Claude Code agents always go through gg-login.

## Costs and privacy

A run costs what your agent's model, the grader and the simulated customer cost on your subscription or API keys. gg-eval doesn't add to it. After a run it shows the tokens used and about how many the whole eval would take, so you can judge a bigger run before you start it. `type: python` agents don't report theirs yet.

Nothing is sent to Corridor. The app has no analytics and sends nothing itself; it runs the engine on your computer and shows what comes back. The engine downloads an eval's tasks from where the eval is published, and sends your agent's questions to the models you set up. When you ask which evals fit an agent, it sends that agent's file, the files of your repository that it imports and the nearest README, up to about 60,000 characters, to the model you chose, and lists which. Logs and results stay in your repository, in `.gg-eval/`, which git ignores.

## Command line

The app runs the command line in `engine/` to do each step, and you can run it yourself to script them. You need [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/corridor/gg-evals
cd gg-evals/engine
uv run gg-eval catalog
```

`catalog` lists each eval with how an agent plugs into it and its licenses. A `question` eval asks a question and reads the answer, a `tools` eval hands the agent tools and a policy to follow, and a `container` eval has the agent work on files and a shell inside a container. Some evals carry published scores, each with its source and the date it was read; `catalog --json` lists them.

```sh
uv run gg-eval find --repo path/to/your/repo      # find agents
uv run gg-eval add research claude-code --repo path/to/your/repo   # save them by name
uv run gg-eval suggest research --repo path/to/your/repo           # which evals fit
uv run gg-eval run simpleqa_verified --agent research --repo path/to/your/repo
uv run gg-eval results --repo path/to/your/repo   # runs so far, newest first
uv run gg-eval show LOG [--task ID]               # what each task asked and how it was graded
uv run gg-eval status                             # whether gg-login is running
```

`run` does 5 tasks unless you pass `--limit` or `--full`. `status`, `catalog`, `find`, `suggest`, `run`, `results` and `show` each take `--json`, which prints one line of JSON for another program to read; errors stay plain text on standard error. `run` also takes `--progress`, which says how the run is going as each task ends, on standard error. With `--json` as well, standard output is a line of JSON for each event: a `start`, a `task` as each one ends, and last a `result`.

### Finding agents

`find` looks through the whole repository for LangGraph graphs and Deep Agents, both those listed in a `langgraph.json` and those built in Python code, and at the top for Claude Code's `CLAUDE.md` and `.claude`. It skips installed packages, tests, folders that start with a dot and links that lead outside the repository. It reads one file at a time and doesn't read notebooks.

In Python code, it finds an agent that is kept in a variable at the top of a file, or returned by a function there that takes no arguments. An agent built anywhere else, such as inside a class, can't be run as it is: `find` lists the file and line, and you write a small function that returns the agent, then run `find` again. It also lists the graphs it can tell won't run in an eval, such as one with no `messages` in its state.

### gg-eval.yaml

Agents are saved in a `gg-eval.yaml` at the top of your repository, which you can commit to share with your team. Add by hand the agents that gg-eval can't find, such as ones made with other frameworks:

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
  - name: claude-code
    type: claude-code
    model: claude-sonnet-5-5 # `gg-eval add` uses the one in .claude/settings.json if there is one
```

- **LangGraph and Deep Agents** both use `type: langgraph`. The graph needs `messages` in its state, and the last message is its answer. Graphs named in `langgraph.json` also get its `env` and local `dependencies`. Your own checkpointer is swapped for one in memory, so eval questions don't mix with your saved conversations. A long-term `store` stays connected, so an agent that writes to it will save eval questions there.
- **Other Python agents** use `type: python` and any function that takes the question and returns text.
- **Both kinds** run in the nearest `.venv`, looking from their folder up to the top of your repository, or the interpreter you name in `python:`, with your own environment variables. gg-eval doesn't install anything there.
- **Claude Code agents** run through gg-login on your own Claude plan. They get your repository's `CLAUDE.md` and its `.claude` agents, commands, rules and skills, but not its settings, hooks, MCP servers or other files. `web: true` lets one browse, for BrowseComp.
- **Grading** uses whichever of Claude Code and Codex gg-login has found, or the model you pass with `--grader`. gg-eval names the published grader after each run.

### Evals that hand the agent their own tools

The τ²-bench evals and BFCL multi-turn check the agent's work themselves, by what it did with the tools and what it told the customer, with no grader. `bfcl_multi_turn` is the multi-turn part of the Berkeley Function Calling Leaderboard, graded by BFCL's own checker after each turn; its score is the leaderboard's multi-turn column, not BFCL's overall score.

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
```

What differs from the published runs is said next to the score. For τ²-bench, each task runs once where the leaderboard takes the average of four, and banking searches its documents with the eval's grep tool, so its scores can't be compared with the leaderboard's. For BFCL multi-turn, the agent gets 10 minutes for each turn where the leaderboard stops a model after 20 steps, and the tasks run on Inspect Evals' port of BFCL. An agent that fails, or takes longer than 10 minutes over a turn, counts as a failed task, not a wrong answer.

### Logs

Logs go to `.gg-eval/logs` in your repository, which git ignores. They are [Inspect](https://inspect.aisi.org.uk/) logs, so `uv run inspect view --log-dir path/to/your/repo/.gg-eval/logs` opens them. Each run's result is kept in `.gg-eval/results`, beside its log.

## Building from source and contributing

To run the app from source, package it or point it at another engine, see [app/README.md](app/README.md). For the checks to run before a commit and how to add an eval, see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache 2.0](LICENSE). Each eval keeps its own license.
