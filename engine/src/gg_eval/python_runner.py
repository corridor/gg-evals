"""Asks a Python agent one question, inside the agent's own environment.

Started as a script by that environment's interpreter, so it may only use the standard library and what the agent itself
needs, and must not import gg_eval. Reads the question from stdin and writes the answer to stdout, both as JSON.
"""

import asyncio
import contextlib
import importlib
import importlib.machinery
import importlib.util
import inspect
import json
import os
import sys
import traceback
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
    folder = os.path.realpath(os.path.dirname(source) or ".")
    file = os.path.join(folder, os.path.basename(source))
    finds_neighbours = False
    while True:
        # By itself first, so that a file which loads that way is never loaded any other way.
        try:
            return getattr(load_file(source), name)
        except ImportError as err:
            if not raised_in(err, file):
                raise
            if "relative import" in str(err):
                break
            missing = (err.name or "").partition(".")[0]
            if finds_neighbours or not missing or not is_next_to(folder, missing):
                raise
            # The file imports one next to it, as it could if it were run with `python file.py`.
            sys.meta_path.append(LastResort(folder))
            finds_neighbours = True
    # The file is part of a package, so Python has to import it as one.
    module = name_in_package(folder, file)
    if module is None:
        raise ImportError(
            f"{source} uses relative imports, but Python can't import its folder as a package from here. "
            "Another module may already have the folder's name."
        )
    return getattr(importlib.import_module(module), name)


def load_file(source: str):
    module_name = "".join(c if c.isalnum() else "_" for c in source)
    spec = importlib.util.spec_from_file_location(module_name, source)
    if spec is None or spec.loader is None:
        raise ImportError(f"Can't load {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[module_name]
        raise
    return module


class LastResort:
    """Finds modules in one folder, and only when Python found them nowhere else, so that nothing it finds changes."""

    def __init__(self, folder, only=None):
        self.folder, self.only = folder, only

    def find_spec(self, name, path=None, target=None):
        if path is None and self.only in (None, name):
            return importlib.machinery.PathFinder.find_spec(name, [self.folder])
        return None


def raised_in(err: BaseException, file: str) -> bool:
    """Whether it was a line of this file that failed, and not one in something that it imports."""
    frames = traceback.extract_tb(err.__traceback__)
    return bool(frames) and same_place(frames[-1].filename, file)


def is_next_to(folder: str, module: str) -> bool:
    return os.path.isfile(os.path.join(folder, f"{module}.py")) or os.path.isdir(os.path.join(folder, module))


def name_in_package(folder: str, file: str):
    """The name under which Python imports this very file, or None if there isn't one.

    Each part of the name is checked to lead to the file's own folders before anything is imported, because a package
    that is installed under the same name would otherwise be run in its place.
    """
    module = os.path.basename(file)[: -len(".py")]
    # Python loads an __init__.py as a package already, and a dot can't be part of a module's name.
    if module == "__init__" or "." in module:
        return None
    folders = [folder]
    while has_init(folders[0]) and has_init(os.path.dirname(folders[0])) and os.path.dirname(folders[0]) != folders[0]:
        folders.insert(0, os.path.dirname(folders[0]))
    shortest = list(folders)
    # The shortest name first, then with the folders above, which are packages by where they are.
    here = os.path.realpath(os.getcwd())
    while True:
        if leads_here(folders, file):
            return dotted(folders, module)
        if not is_inside(os.path.dirname(folders[0]), here):
            break
        folders.insert(0, os.path.dirname(folders[0]))
    # Python finds it under no name. If the shortest one is free, it can have that one.
    top = os.path.basename(shortest[0])
    if top and "." not in top and top not in sys.modules and find_spec(top) is None:
        finder = LastResort(os.path.dirname(shortest[0]), only=top)
        sys.meta_path.append(finder)
        if leads_here(shortest, file):
            return dotted(shortest, module)
        sys.meta_path.remove(finder)
    return None


def dotted(folders, module: str) -> str:
    return ".".join([os.path.basename(folder) for folder in folders] + [module])


def leads_here(folders, file: str) -> bool:
    """Whether importing the folders by their names, outermost first, gets these folders and then this file."""
    names = [os.path.basename(folder) for folder in folders]
    if not all(names) or any("." in name for name in names):
        return False
    for depth, folder in enumerate(folders):
        # Past the first name this imports the packages above, which are the file's own by then.
        spec = (
            find_spec(".".join(names[: depth + 1]))
            if depth == 0
            else importlib.util.find_spec(".".join(names[: depth + 1]))
        )
        if not spec or not any(same_place(path, folder) for path in spec.submodule_search_locations or []):
            return False
    spec = importlib.util.find_spec(dotted(folders, os.path.basename(file)[: -len(".py")]))
    return bool(spec) and same_place(spec.origin or "", file)


def find_spec(name: str):
    """What Python would import under a name that has no dots, without importing it. False if it can't say."""
    try:
        return importlib.util.find_spec(name)
    except (ImportError, ValueError, AttributeError):
        return False


def has_init(folder: str) -> bool:
    return os.path.isfile(os.path.join(folder, "__init__.py"))


def same_place(one: str, other: str) -> bool:
    return bool(one) and os.path.normcase(os.path.realpath(one)) == os.path.normcase(os.path.realpath(other))


def is_inside(folder: str, outer: str) -> bool:
    folder, outer = os.path.normcase(folder), os.path.normcase(outer)
    try:
        return os.path.commonpath([folder, outer]) == outer and folder != outer
    except ValueError:
        # On another drive.
        return False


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
