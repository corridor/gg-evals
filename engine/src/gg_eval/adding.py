"""How to add an agent that `gg-eval find` doesn't find, in words for a person and in a prompt for a coding agent.

The app shows and copies these, so that they are only written once. What the prompt says of gg-eval.yaml's fields comes
from the models that read it.
"""

from collections.abc import Collection

from gg_eval.agents import AGENTS_FILE, CommandAgent, HttpAgent, LangGraphAgent, PythonAgent

NEW_FILE = "gg_eval_agent.py"

EXAMPLE = """\
agents:
  - name: support
    type: python
    entry: support.agent:answer # a function that takes the question and returns the answer
"""

EXAMPLE_FUNCTION = """\
from support.bot import SupportBot


def answer(question: str) -> str:
    return SupportBot().reply(question)
"""

# What counts, what to write and in which form. Shared by the prompt that a person copies and the one that gg-eval asks
# with itself. It's used with .format, so braces of its own would have to be doubled.
WHAT_TO_ADD = """\
gg-eval runs public benchmarks on an AI agent: it asks the agent questions, one at a time, and grades its answers.

# What counts as an agent

Code in this repository that takes what someone asks, has a language model work on it, and gives back an answer. It
often has instructions, tools or several steps of its own.

These aren't agents: an app or library with no language model in it, code that only uses a model for one fixed job such
as labelling a record, and the instructions of a coding assistant that works on this repository.

Look at which packages the repository depends on, and where its code calls a model, before you decide. Many
repositories have no agent. That is a good answer: never make an agent up, and never write one that isn't there.

# {file}

It is at the top of the repository and lists the agents:

```yaml
agents:
  - name: support
    type: python
    entry: {module}:answer
    about: Answers customers' questions about their orders.
  - name: research
    type: langgraph
    graph: research/graph.py:graph
```

Use `type: langgraph` for a LangGraph graph or a Deep Agent, and `type: python` for anything else.

- `entry`, for `type: python`: {entry}. It can be `async`.
- `graph`, for `type: langgraph`: {graph}. The variable is the
compiled graph, or a function that takes no arguments and returns it. The graph has `messages` in its state.

Either can have these too, and most need none of them:

{fields}

# When the agent can't be called like that

It may be made inside a class, need setting up first, take more than a question, or be in another language. Then write
a small function that asks it, in a new file called `{new_file}` at the top of the repository:

```python
{function}```

It asks the agent the way the product does, with the agent's own model, instructions and tools, and gives back what the
agent said. It doesn't answer anything itself, change the agent, hide an error, or hold a key: keys come from the
environment. An agent in another language works too, if the function can start it or send it a request.
"""

COPIED = """\
Find the AI agent in this repository and set it up for gg-eval (https://github.com/corridor/gg-evals).

{what_to_add}
# When it isn't Python

An agent that a command starts, or that answers at a web address, needs no Python function:

```yaml
agents:
  - name: cli-bot
    type: command
    command: [node, bot.js]
  - name: service
    type: http
    url: http://127.0.0.1:8000/ask
    body: {{input: "{{question}}"}}
    answer: output.text
    headers: {{Authorization: "Bearer {{MY_API_KEY}}"}}
```

For `type: command`:

{command}

For `type: http`:

{http}

# What to do

1. Look for an agent. If there is none, say so plainly in a sentence, with why, and stop without writing anything.
2. If there are several, take the ones that people use, not each part of one.
3. Write the function if the agent needs one. If `{new_file}` is there already, use another name, such as
`{another_file}`. Change no other code.
4. Add the agent to {file}. If the file is there already, keep what it has and add to its list.
5. If the command `gg-eval` is available, run `gg-eval find` and fix what it says is wrong with your entry. Don't run an
eval: that costs money.
6. Say what you added, how the agent is called, and which environment variables it needs.
"""


def _fields(agent: type[CommandAgent] | type[HttpAgent]) -> str:
    said = {name: field.description for name, field in agent.model_fields.items() if name != "about"}
    return "\n".join(f"- `{name}`: {text}." for name, text in said.items() if text)


def what_to_add(*, only: Collection[str] | None = None, new_file: str = NEW_FILE) -> str:
    shared = {**PythonAgent.model_fields, **LangGraphAgent.model_fields}
    said = {name: field.description for name, field in shared.items() if field.description}
    entry, graph = said.pop("entry"), said.pop("graph")
    return WHAT_TO_ADD.format(
        file=AGENTS_FILE,
        new_file=new_file,
        module=new_file.removesuffix(".py"),
        entry=entry,
        graph=graph,
        fields="\n".join(f"- `{name}`: {text}." for name, text in said.items() if only is None or name in only),
        function=EXAMPLE_FUNCTION,
    )


def prompt() -> str:
    """For any coding agent that can change files, started in the repository."""
    another = NEW_FILE.replace(".py", "_2.py")
    return COPIED.format(
        what_to_add=what_to_add(),
        command=_fields(CommandAgent),
        http=_fields(HttpAgent),
        file=AGENTS_FILE,
        new_file=NEW_FILE,
        another_file=another,
    )
