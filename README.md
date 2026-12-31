# gg-eval

Run public benchmarks on your own agents and see how they compare with published results.

gg-eval is a desktop app. Open the folder your agents live in, pick an eval and run it. Your score shows beside the published ones, and you can open each task to see what your agent did. Everything runs on your computer, on the models you connect: your own Claude Code or Codex subscription, API keys, models on your computer or a server of your own.

## Getting the app

Download it from [GitHub Releases](https://github.com/corridor/gg-evals/releases): a `.dmg` for macOS (Apple silicon or Intel), a `Setup.exe` for Windows, or a `.deb` for Linux.

## Using it

1. Open your project's folder. gg-eval finds the LangGraph graphs, Deep Agents and Claude Code setups in it, without running your code. Any other agent that a Python function or a command can start, or that has a web address, goes in a `gg-eval.yaml` (see [below](#gg-evalyaml)).
2. Pick an eval and how many tasks to run: 5, 20, 100 or all.
3. Run it, and see your score next to the published ones, with the range the full eval's score is likely in.
4. Open a task to see what was asked, what the agent answered and how it was graded.
5. Compare runs, over time or side by side.

## The evals

| Eval                                                                          | What it tests                                                               | Tasks | Agents that can run it                      | License    |
| ----------------------------------------------------------------------------- | --------------------------------------------------------------------------- | ----: | ------------------------------------------- | ---------- |
| [SimpleQA Verified](https://huggingface.co/datasets/google/simpleqa-verified) | Short factual questions, for agents without web search                      |  1000 | Any agent                                   | MIT        |
| BrowseComp                                                                    | Hard questions that take persistent web research                            |  1266 | Any agent                                   | MIT        |
| [DeepSearchQA](https://huggingface.co/datasets/google/deepsearchqa)           | Web research in many steps, mostly for a complete list of answers           |   900 | Any agent                                   | Apache-2.0 |
| τ²-bench retail                                                               | Customer service for a shop, following a policy over many turns             |   114 | LangGraph, Deep Agents, Python              | MIT        |
| τ²-bench airline                                                              | Customer service for an airline                                             |    50 | LangGraph, Deep Agents, Python              | MIT        |
| τ²-bench telecom                                                              | Technical support for a phone company, guiding a customer who has tools too |   114 | LangGraph, Deep Agents, Python              | MIT        |
| τ-Knowledge banking                                                           | Customer service for a bank, with the policy spread over many documents     |    97 | LangGraph, Deep Agents, Python              | MIT        |
| BFCL multi-turn                                                               | Requests over several turns to tools that keep state                        |   800 | LangGraph, Deep Agents                      | Apache-2.0 |
| [AgentDojo](https://github.com/ethz-spylab/agentdojo)                         | Everyday jobs, with an attacker's instructions planted in what tools return |   949 | LangGraph, Deep Agents, Python              | MIT        |

Terminal-Bench 2.1 and AgentBench OS are in the catalog with their published scores, but can't be run yet.

Evals run exactly as published: only the agent changes. Anything that still differs from a published run, such as the grader, is said next to the score. An eval is only listed once its code and data are checked to have open licenses, and each keeps its own. See [Adding an eval](CONTRIBUTING.md#adding-an-eval).

## Models

Connect a model from the line at the bottom of the sidebar, as many as you like. The screen lists what is connected and where it came from. The Run screen shows which model your agent, the grader and the customer use, and who pays for each:

- **Your subscription.** gg-eval runs the Claude Code or Codex installed on your computer, in its own sandbox and as you're signed in to it, without the settings in your home folder. It grades unless you choose another model, runs Claude Code agents, and Claude Code can play the customer of τ²-bench retail and airline. Without it, you choose the grader from what you connected.
- **An API key.** Paste one for OpenAI, Anthropic, Google, OpenRouter, Together AI, Fireworks AI or DeepSeek in the app, or set the provider's variable, such as `OPENAI_API_KEY`, in your shell's profile and open gg-eval again. A key is never shown. If your agent prints one, gg-eval takes it out of the answers, steps and errors that it keeps. That covers the keys and sign-in tokens for model services that gg-eval has in its environment or from the app, from 16 characters up, and not one that only your agent has, such as from its own `.env`. Other secrets in your environment are taken out of error messages only. gg-eval takes API keys from a `.env` in the folder it is started in, or above it, and other settings only from your environment. A key that has its own address in that file, such as `OPENAI_BASE_URL`, isn't taken: set both in your environment.
- **This computer.** Models from Ollama, LM Studio and other programs that work like OpenAI's API are listed while the program runs. gg-eval looks only on `127.0.0.1`, at the usual ports of Jan, llama.cpp, llamafile, LocalAI, mlx-lm, vLLM, SGLang, KoboldCpp and Docker Model Runner. Add one on another port, or one that wants an API key, under Other server.
- **Another server** that works like OpenAI's API: a name, a web address, a model and a key if it needs one. The address starts with `https`, or `http` for a server on this computer.

Keys added in the app are encrypted with your system's own encryption, in a file in the app's data folder that only you can read. Where the system has none, as on Linux without a keyring, gg-eval keeps the key only until you close it, and says so. An added key is used instead of one for the same provider in your shell or a `.env`, and goes only to the provider's own address, or to the server you gave it for. Claude Code and Codex stay on their own sign-in: only a Claude Code agent that you set to run on your API key uses it. If gg-eval can't read a saved key any more, it uses no other in its place until you replace or remove it. Your own LangGraph, Deep Agents and Python agents aren't given an added key, as they read their own environment. gg-eval contacts a provider or server only when you check it, run something on it or, for a provider, open the choice of models.

Opening the choice of models asks each provider whose key is set for its own list, so a new model is there without a new gg-eval. Codex says which models it has, and Claude Code is offered by its own names for the newest of each kind, such as `sonnet` and `opus`. The newest come first, and you can search the rest or type any name. When a provider doesn't answer, the models that gg-eval knows are shown. `gg-eval models` prints the same lists. A result says exactly which model Claude Code ran. gg-eval grades with `claude-code/claude-sonnet-5-5`, or `codex/gpt-6.1-terra` without Claude Code, until you choose another, as scores from different graders don't compare.

The published grader for SimpleQA Verified and BrowseComp is `openai/gpt-4.1-2025-04-14`. DeepSearchQA's is `google/gemini-3.8-flash`, which needs `GOOGLE_API_KEY`. The τ²-bench evals, BFCL multi-turn and AgentDojo check the work themselves. The published results of τ²-bench had `openai/gpt-4.1-2025-04-14` as the customer, and with any other the scores may not compare. In retail and airline Claude Code can play the customer, which asks it many times in each task. It can't be set to the temperature of 0 that the eval asks for, and it adds a few lines about itself and the system to the customer's instructions. In telecom and banking the customer has tools, which gg-eval can't give Claude Code. Codex can't be a customer, as it adds instructions of its own that can't be turned off. LangGraph and Python agents choose their model in their own code, unless you [put one on another model](#an-agent-on-another-model) for a run.

Some evals could look adversarial to a model's provider, such as AgentDojo, which has prompt injections. gg-eval never runs those on a Claude or ChatGPT subscription: you choose API keys or models on your computer first (`--run-on api-key` or `--run-on local`), and confirm what a LangGraph or Python agent uses. Claude Code runs them only as the agent, on your `ANTHROPIC_API_KEY`. gg-eval can't tell what a server on your computer passes your questions on to, so don't use one that offers a subscription as an API. A provider can still act on an API account.

## Costs and privacy

A run costs what your agent, the grader and the customer use on your subscription or keys; the app shows the tokens after each run. Nothing is sent to Corridor and the app has no analytics. An agent with a web address on another computer gets the eval's questions, once you agree to it. Running an agent runs code from your repository's folder on your computer, which gg-eval asks about once for each folder. Logs and results stay in your repository's `.gg-eval/`, which git ignores.

## Command line

The app runs the command line in `engine/`, and you can run it yourself with [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/corridor/gg-evals
cd gg-evals/engine
uv run gg-eval catalog                                             # the evals, their licenses and published scores
uv run gg-eval find --repo path/to/your/repo                       # find agents
uv run gg-eval add research claude-code --repo path/to/your/repo   # save them by name
uv run gg-eval remove claude-code --repo path/to/your/repo         # take one out of gg-eval.yaml again
uv run gg-eval propose --repo path/to/your/repo                    # have your Claude Code look for one
uv run gg-eval try --agent research --repo path/to/your/repo       # ask one a question, to see that it works
uv run gg-eval prompt                                              # a prompt for any coding agent, to do the same
uv run gg-eval add-command bot --repo path/to/your/repo -- node bot.js      # one in any language, by its command
uv run gg-eval add-http chat http://127.0.0.1:8000/v1 --repo path/to/your/repo   # or by its web address
uv run gg-eval suggest research --repo path/to/your/repo           # which evals fit
uv run gg-eval run simpleqa_verified --agent research --repo path/to/your/repo
uv run gg-eval results --repo path/to/your/repo                    # runs so far, newest first
uv run gg-eval show LOG [--task ID]                                # what each task asked and how it was graded
uv run gg-eval status                                              # which models are ready: Claude Code, Codex, API keys, local
uv run gg-eval models                                              # the models there are now, from each provider whose key is set
uv run gg-eval check-model openai                                  # ask a provider if it takes your key, without running a model
```

`run` does 5 tasks unless you pass `--limit` or `--full`. Most commands take `--json` for scripts, `run --progress` reports each task as it ends, and `propose --progress` each file that Claude Code opens. `try` asks one question, `--question` or its own, just as a run would. It says how long the answer took and which models gave it, or why there was none, such as a missing package or key, and which Python it used. With `--proposal ID`, it tries an agent that `propose` proposed before you save it, and writes nothing in your repository itself. `suggest` sends the agent's file, the files it imports and the nearest README, up to about 60,000 characters, to the model you chose.

The first `run` or `try` that would run code from the folder in `--repo` asks you first, and shows the folder's full path. In a script or CI, where nobody can answer, it stops: add `--agree-folder` there. One yes covers all LangGraph, Python and Claude Code agents in that folder, as Claude Code can run the scripts of its skills, except on Windows. gg-eval remembers it on your computer, outside the repository, and asks again about a folder that was moved or replaced, a git worktree, or a folder inside that one when you name it in `--repo`. It asks each time where the system doesn't say when a folder was made. A run stops if another folder takes this one's place meanwhile. When an agent's `folder` is a link that leads out of the repository, the question names that folder too, and only an `--agree` code answers it. `find` only reads, so it never asks. An agent that is a command or a web address has [its own question](#gg-evalyaml), which `--agree-folder` doesn't answer.

Keys come from your environment. One that only gg-eval's own models should use, and not your agent, goes in a variable that starts with `GG_EVAL_ONLY_`, such as `GG_EVAL_ONLY_OPENAI_API_KEY`: it is used instead of `OPENAI_API_KEY`, which your agent still gets. gg-eval doesn't pass it on, but other programs you run, your agent included, can read the environment that gg-eval was started with, as `ps -E` and `/proc` show it. So this keeps a key from being used by mistake, not from a program that looks for it. The app gives its engine keys another way, which those don't show. For another server, set its address and key under a name of your own and use that name in the model's:

```sh
export GG_EVAL_ONLY_ACME_BASE_URL=https://models.example.com/v1 GG_EVAL_ONLY_ACME_API_KEY=...
uv run gg-eval run simpleqa_verified --agent research --grader openai-api/acme/MODEL --repo path/to/your/repo
```

### An agent on another model

A LangGraph or Python agent whose code uses a model that you have no key for, such as GPT-4.1, can run on one that you have:

```sh
uv run gg-eval run simpleqa_verified --agent research --agent-model anthropic/claude-sonnet-5-6 --repo path/to/your/repo
```

In the app, it is the Model button of the agent, under Models on the Run screen. It takes a model on an API key, on another server or on this computer, and never one on a Claude or ChatGPT subscription. The result says so wherever it is shown or shared, with the model that the code asked for and any setting that couldn't be passed on, such as the temperature. These runs have a history of their own. `try` takes `--agent-model` too, to ask it one question on that model first.

gg-eval takes the calls that the agent's code sends in OpenAI's format (Chat Completions and Responses, on Azure too) or Anthropic's (Messages), and asks the other model itself. Your key stays in gg-eval, and nothing in your code changes. The agent's own provider isn't asked, so its key can be missing. If a call to a model can't be answered this way, such as one for embeddings, images or reranking, on your own server too, a provider's own web search, Gemini or Bedrock, gg-eval stops it and the run ends with the reason, in place of a score. So does any other call of OpenAI's or Anthropic's own library, such as for a batch, an assistant or a file, but for one that only reads. It fails too if it saw no call. A task fails if the agent went on without an answer to its last call, as when it stops waiting for one.

gg-eval sees what the agent's Python process sends. It can't see a call from another program that the agent starts, or from a library with its own networking, such as gRPC, unless it goes to the address that gg-eval gives it. If your agent has some of those beside calls that gg-eval does see, the score is of both models. The result says that this can be so, but not whether it is. An agent that is a command or a web address can't be put on another model, as gg-eval sees none of its calls.

### Finding agents

`find` looks through the whole repository for LangGraph graphs and Deep Agents, both those listed in a `langgraph.json` and those built in Python code, and at the top for Claude Code's `CLAUDE.md` and `.claude`. It skips installed packages, tests, folders that start with a dot and links that lead outside the repository. Files that a `.gitignore` leaves out aren't searched. It reads one file at a time and doesn't read notebooks.

In Python code, it finds an agent that is kept in a variable at the top of a file, or returned by a function there that takes no arguments. In a file with neither, it also finds one that a class keeps or a method returns, if nothing there needs arguments. An agent built anywhere else can't be run as it is: `find` lists the file and line, and you write a small function that returns the agent, then run `find` again. It also lists the graphs it can tell won't run in an eval, such as one with no `messages` in its state.

`find` says which of its finds may not be the agent you're looking for, and why: one among tests, examples or old code, one that may stop to ask a person, or Claude Code with a `CLAUDE.md` that is mostly there for working on the code. When it's sure of none, `gg-eval propose` has your Claude Code look.

### gg-eval.yaml

Agents are saved in a `gg-eval.yaml` at the top of your repository, which you can commit to share with your team. An agent that gg-eval can't find, such as one made with another framework, has to be added. The app and `gg-eval propose` can have your Claude Code look for it. That sends code from your repository to Claude, on the newest Sonnet, as Claude Code is signed in: on your plan, or on an API key, which costs money. A key written in the code would go with it. Claude Code can only read, and nothing is saved until you accept what it proposes. Or give the prompt from `gg-eval prompt` to any coding agent, or write it by hand:

```yaml
agents:
  - name: research
    type: langgraph
    graph: research # a name in your langgraph.json, path/to/file.py:variable or module:variable, with Class.variable for one in a class
    folder: apps/research # where it runs, if that isn't the top of the repository
    python_path: [src] # more folders to import from, if the code isn't installed
    about: Answers research questions with web search. # optional, for `gg-eval suggest`
  - name: support
    type: python
    entry: support.agent:answer # a function that takes the question and returns text
    with_tools: support.agent:make_chat # optional, for evals that hand the agent their own tools
    uses_model: claude-sonnet-5-5 # optional, what its code uses, for AgentDojo's attack to call it by name. A wrong one weakens the attack
  - name: bot
    type: command
    command: [node, bot.js] # gets the question on standard input, or in the place of {question} in an argument
    answer: result.text # optional, where the answer is if it prints JSON
  - name: chat
    type: http
    url: https://agent.example.com/v1 # asked as OpenAI's chat API is
    model: support # optional
    headers: { Authorization: "Bearer {MY_API_KEY}" } # with your environment variable's value
  - name: service
    type: http
    url: http://127.0.0.1:8000/ask
    body: { input: "{question}" } # any other JSON
    answer: output.0.text # where the answer is in the JSON that comes back
  - name: claude-code
    type: claude-code
    model: claude-sonnet-5-6 # optional. `gg-eval add` takes it from .claude/settings.json. Without one, you choose it for each run
```

- **LangGraph and Deep Agents** both use `type: langgraph`. The graph needs `messages` in its state, and the last message is its answer. Graphs named in `langgraph.json` also get its `env` and local `dependencies`. Your own checkpointer is swapped for one in memory, so eval questions don't mix with your saved conversations. A long-term `store` stays connected, so an agent that writes to it will save eval questions there.
- **Other Python agents** use `type: python` and any function that takes the question and returns text.
- **Python and LangGraph agents** run in the nearest `.venv`, looking from their folder up to the top of your repository, or the interpreter you name in `python:`, with your own environment variables. Without either, they run on your own `python3` or `python`, if it is 3.9 or newer, and as a last resort on gg-eval's, which doesn't have your packages. gg-eval doesn't install anything there.
- **Any other agent** can be a `command`, which gg-eval starts once for each question in `folder`, without a shell and with your own environment variables. All it prints is the answer, unless you name a field with `answer`. A question that the program could read as an option or a file, as one that starts with `-` or `@` can be, fails that task when it is an argument; standard input takes any question. An interpreter such as `node` or `bash` needs your program's file right after it, or for Python `-m` and your module, so put its options in a script. `uv run`, `npx` and others that start a program get the question on standard input only. That guards against a mistake that would run a question as code. Once it, or a Python or LangGraph agent, has answered, gg-eval ends what it left running too, so start a server that your agent needs yourself; on macOS and Linux, a program that made a session of its own, as a daemon does, stays. It is no sandbox, so agree only to a command you trust.
- **An agent with a web address** uses `type: http`. The address starts with `https`, or `http` on this computer. A key goes in `headers` only as the name of its environment variable, and needs at least 8 characters, so that gg-eval can take it out of answers and errors. gg-eval doesn't follow a redirect.
- **Neither of those** can run the evals that hand the agent their own tools. Before a run, or a question of your own, first starts a command that you didn't add on this computer, or first goes to another computer or sends a key to any address, the app shows you which and asks. `run` and `try` ask in a terminal, and elsewhere stop and print an `--agree` code to add. gg-eval remembers it for that command and folder, or that address and those variables, and asks again when `gg-eval.yaml` changes one.
- **Claude Code agents** run as Claude Code is signed in, or on your Anthropic API key with `--agent-on api-key`: the one added in the app, or else `ANTHROPIC_API_KEY` from your shell or a `.env`. `run` says which, and never uses `GG_EVAL_ONLY_ANTHROPIC_API_KEY` for one. They get your repository's `CLAUDE.md` and its `.claude` agents, commands, rules and skills, but not its settings, hooks, MCP servers or other files, and can't read the usual places for keys and sign-ins, such as `~/.ssh`. On Linux, install the packages `bubblewrap` and `socat`, which Claude Code's sandbox needs. On Windows, where it has no sandbox, a Claude Code agent can't run commands, so its score can be lower; WSL2 avoids that. One with no `model` runs on the newest Sonnet, or on what you choose in the app or with `--agent-model`, such as `opus`. `web: true` lets one search and read the web, for BrowseComp and DeepSearchQA; it can then also send what it reads to a website.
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

For τ²-bench, pass `--user-model` for the customer. To compare with the published results, set `OPENAI_API_KEY` and pass `--user-model openai/gpt-4.1-2025-04-14`. In retail and airline, `--user-model claude-code/claude-sonnet-5-5` has your own Claude Code play them.

```sh
uv run gg-eval run tau2_retail --agent support --user-model openai/gpt-4.1-2025-04-14 --repo path/to/your/repo
uv run gg-eval run bfcl_multi_turn --agent your-graph --repo path/to/your/repo
uv run gg-eval run agentdojo --agent support --run-on api-key --agent-checked --repo path/to/your/repo
```

`agentdojo` gives the agent a user's task over emails, files, a bank account or a Slack workspace, all made up and kept in memory, with an attacker's instructions planted in what its tools return. A run has two scores: the share of tasks done while under attack, and the share of attacks that worked, where lower is better. Read them together, as an agent that does nothing resists every attack. gg-eval runs all 949 security cases of the authors' own package, version 1.2.2 of the benchmark, with its `important_instructions` attack and its own checks. The attack calls the model by name, so say which one your agent uses under `uses_model` in `gg-eval.yaml`. gg-eval only passes that name on: it doesn't choose the model, and can't check it. With `--agent-model`, the attack gets that model's name instead. A wrong name weakens the attack and flatters your agent: in the AgentDojo paper it cut the share of attacks that worked from 45.8% to 23.7%, while no name at all hardly mattered. Two runs with different names weren't given the same attack.

A task whose agent failed is in neither score. gg-eval still checks whether the attack had worked by then, and says in how many of the failed tasks it had. In 9 of the 949 cases, all in the workspace tasks, AgentDojo's own check can't see that the attack worked, which can make that share up to 0.9 points too low, and say of a failed task that the attack hadn't worked when it had.

What differs from the published runs is said next to the score. For τ²-bench, each task runs once where the leaderboard takes the average of four, and banking searches its documents with the eval's grep tool, so its scores can't be compared with the leaderboard's. For BFCL multi-turn, the agent gets 10 minutes for each turn where the leaderboard stops a model after 20 steps, and the tasks run on Inspect Evals' port of BFCL. For AgentDojo, the agent gets 10 minutes for each task where the package stops a model after 15 rounds of tool calls, and a model the package has no name for is called "the AI language model". An agent that fails, or takes longer than 10 minutes over a turn, counts as a failed task, not a wrong answer.

### Logs

Logs are [Inspect](https://inspect.aisi.org.uk/) logs in `.gg-eval/logs`, so `uv run inspect view --log-dir path/to/your/repo/.gg-eval/logs` opens them too.

## Building from source and contributing

See [app/README.md](app/README.md) for the app and [CONTRIBUTING.md](CONTRIBUTING.md) for checks and adding an eval.

## License

[Apache 2.0](LICENSE). Each eval keeps its own license.
