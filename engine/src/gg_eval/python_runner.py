"""Asks a Python agent one question, inside the agent's own environment.

Started as a script by that environment's interpreter, so it may only use the standard library and what the agent itself
needs, and must not import gg_eval. Reads the question from stdin and writes the answer to stdout, both as JSON.
"""

import asyncio
import contextlib
import importlib
import importlib.util
import inspect
import json
import os
import sys
import uuid

NOBODY_THERE = "Nobody is there to continue it during an eval."


def main() -> None:
    # Whatever the agent prints goes to stderr, so stdout holds only the answer.
    answer_out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    kind, entry, *folders = sys.argv[1:]
    # Python put this file's folder first on the path, where gg_eval's modules would hide the agent's own.
    sys.path[0] = os.getcwd()
    sys.path += folders

    question = json.loads(sys.stdin.buffer.read())
    target = load(entry)
    if kind == "langgraph":
        text, usage = asyncio.run(ask_graph(target, question))
    else:
        text, usage = ask_function(target, question), None
    if not isinstance(text, str):
        raise TypeError(f"{entry} returned {type(text).__name__}, not text")
    with answer_out:
        json.dump({"text": text, "usage": usage}, answer_out)


def load(entry: str):
    """`entry` is module:name or path/to/file.py:name."""
    source, _, name = entry.rpartition(":")
    if not source.endswith(".py"):
        return getattr(importlib.import_module(source), name)
    folder, file = os.path.split(os.path.abspath(source))
    # Lets the file import the ones next to it, as `python file.py` would. Last, so nothing that already worked changes.
    sys.path.append(folder)
    try:
        return getattr(load_file(source), name)
    except ImportError as err:
        if "relative import" not in str(err):
            raise
    # The file is part of a package, so it has to be imported as one.
    package = [file.removesuffix(".py")]
    while os.path.isfile(os.path.join(folder, "__init__.py")):
        folder, parent = os.path.split(folder)
        package.insert(0, parent)
    here = os.path.relpath(os.path.abspath(source), os.getcwd())
    if len(package) == 1 and not here.startswith(".."):
        # No __init__.py, so it's a package only by where it is, starting from the folder the agent runs in.
        folder, package = os.getcwd(), here.removesuffix(".py").split(os.sep)
    sys.path.insert(0, folder)
    return getattr(importlib.import_module(".".join(package).removesuffix(".__init__")), name)


def load_file(source: str):
    module_name = "".join(c if c.isalnum() else "_" for c in source)
    spec = importlib.util.spec_from_file_location(module_name, source)
    if spec is None or spec.loader is None:
        raise ImportError(f"Can't load {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def ask_function(function, question: str):
    answer = function(question)
    if not inspect.isawaitable(answer):
        return answer

    async def wait():
        return await answer

    return asyncio.run(wait())


async def ask_graph(target, question: str):
    """`target` is a LangGraph graph, or a function that makes one."""
    from langchain_core.callbacks import BaseCallbackHandler
    from langchain_core.messages import HumanMessage, convert_to_messages

    class Usage(BaseCallbackHandler):
        def __init__(self):
            self.calls = []

        def on_llm_end(self, response, **kwargs):
            message = getattr(response.generations[0][0], "message", None)
            self.calls.append(getattr(message, "usage_metadata", None))

    usage = Usage()
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    async with contextlib.AsyncExitStack() as stack:
        graph = target
        if callable(graph):
            graph = graph(config) if inspect.signature(graph).parameters else graph()
            if inspect.isawaitable(graph):
                graph = await graph
        if hasattr(graph, "__aenter__"):
            graph = await stack.enter_async_context(graph)
        elif hasattr(graph, "__enter__"):
            graph = stack.enter_context(graph)
        if hasattr(graph, "compile"):
            graph = graph.compile()
        if "messages" not in graph.channels:
            raise TypeError("This graph has no `messages` in its state. Use a Python agent that calls it instead.")
        if graph.interrupt_before_nodes or graph.interrupt_after_nodes:
            raise RuntimeError(f"The graph has breakpoints. {NOBODY_THERE}")
        if graph.checkpointer:
            from langgraph.checkpoint.memory import InMemorySaver

            # Eval questions don't belong in the database where the agent keeps its real conversations.
            graph.checkpointer = InMemorySaver()
        state = await graph.ainvoke({"messages": [HumanMessage(question)]}, config={**config, "callbacks": [usage]})
    if state.get("__interrupt__"):
        raise RuntimeError(f"The graph stopped to wait for a person. {NOBODY_THERE}")
    last = convert_to_messages(state["messages"][-1:])[0]
    if last.type != "ai":
        raise RuntimeError(f"The graph ended on a message of type {last.type}, not an answer.")
    return message_text(last.content), total(usage.calls)


def message_text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(x if isinstance(x, str) else x.get("text", "") for x in content)


def total(calls: list):
    """Adds up the tokens, or returns None if any call didn't report them, since a part would look like the whole."""
    if not calls or not all(calls):
        return None
    cached = [c.get("input_token_details") or {} for c in calls]
    return {
        "input": sum(c["input_tokens"] for c in calls),
        "output": sum(c["output_tokens"] for c in calls),
        "cache_read": sum(d.get("cache_read") or 0 for d in cached),
        "cache_write": sum(d.get("cache_creation") or 0 for d in cached),
    }


# Agents that start worker processes make Python load this file again in each one.
if __name__ == "__main__":
    main()
