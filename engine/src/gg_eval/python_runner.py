"""Runs a Python agent inside the agent's own environment, for one question or one conversation.

Started as a script by that environment's interpreter, so it may only use the standard library and what the agent itself
needs, and must not import gg_eval.

For one question (kinds `langgraph` and `python`), it reads the question from stdin and writes the answer to stdout,
both as JSON. An agent that needs a file that isn't saved comes with it: {"question": str, "new_file": [path, text]}.

For a conversation with an eval's tools (kinds `langgraph-tools` and `python-tools`), it stays running for one task and
the two sides send each other JSON, one message to a line:

    gg-eval to agent: {"type": "start", "system": str, "tools": [{"name", "description", "parameters"}]}
                      {"type": "tools", "tools": [{"name", "description", "parameters"}]}
                      {"type": "user", "text": str}
                      {"type": "tool_result", "id": str, "content": str}
                      {"type": "end"}
    agent to gg-eval: {"type": "tool_call", "id": str, "name": str, "arguments": dict}
                      {"type": "reply", "text": str, "usage": dict | None, "models": list[str] | None}
                      {"type": "error", "message": str}
                      {"type": "ended"}

`system` is "" for an eval that has no system prompt, such as BFCL multi-turn. "tools" comes only from an eval that
changes the agent's tools part-way through a conversation, as BFCL multi-turn adds some. It comes just before a "user"
message, and holds every tool the agent has from then on. A LangGraph agent is built again with them, in the same
conversation. A plain Python agent's reply function keeps the conversation itself, so it can't be, and gg-eval doesn't
run such an eval on one.

Once the agent has ended, as after "end", it says "ended" and waits for gg-eval to stop it, with anything it started.
"""

import asyncio
import concurrent.futures
import contextlib
import importlib
import importlib.machinery
import importlib.util
import inspect
import json
import os
import sys
import threading
import traceback
import uuid

NOBODY_THERE = "Nobody is there to continue it during an eval."
# gg-eval shows far less of its start, once it has taken secrets out, so half of one at this cut isn't shown.
MOST_ERROR_CHARS = 1_000_000


def main() -> None:
    # Whatever the agent prints goes to stderr, so stdout holds only what gg-eval reads.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    kind, entry, *folders = sys.argv[1:]
    # Python put this file's folder first on the path, where gg_eval's modules would hide the agent's own.
    sys.path[0] = os.getcwd()
    sys.path += folders
    on_another_model()

    if kind.endswith("-tools"):
        # And whatever the agent reads from stdin, it doesn't take from what gg-eval sends.
        engine_in = os.fdopen(os.dup(0), "rb")
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
        talk(kind.removesuffix("-tools"), entry, Engine(out, engine_in))
        return

    question = json.loads(sys.stdin.buffer.read())
    if isinstance(question, dict):
        sys.meta_path.insert(0, NotSaved(*question["new_file"]))
        # Before Python 3.13, an error is shown with lines from saved files only, unless this module writes it.
        sys.excepthook = traceback.print_exception
        question = question["question"]
    target = load(entry)
    if kind == "langgraph":
        text, usage, models = asyncio.run(ask_graph(target, question))
    else:
        text, usage, models = ask_function(target, question), None, None
    if not isinstance(text, str):
        raise TypeError(f"{entry} returned {type(text).__name__}, not text")
    with out:
        out.write(json.dumps({"text": text, "usage": usage, "models": models}).encode())


class NotSaved(importlib.machinery.SourceFileLoader):
    """Finds and loads a module that isn't saved yet, as if its file were there."""

    def __init__(self, path: str, text: str):
        super().__init__(os.path.splitext(os.path.basename(path))[0], path)
        self.text = text

    def find_spec(self, name, path=None, target=None):
        return importlib.util.spec_from_file_location(name, self.path, loader=self) if name == self.name else None

    def path_stats(self, path):
        # So that nothing compiled is looked for or kept.
        raise OSError

    def get_data(self, path):
        return self.text.encode()


def on_another_model() -> None:
    """For a run that puts the agent on another model, has its calls go to gg-eval: see redirect.py."""
    if "GG_EVAL_MODEL_SERVER" in os.environ:
        load(f"{os.path.join(os.path.dirname(os.path.abspath(__file__)), 'redirect.py')}:install")()


def load(entry: str):
    """`entry` is module:name or path/to/file.py:name. A name such as `Bot.graph` is what a new Bot has by it."""
    source, _, name = entry.rpartition(":")
    first, *rest = name.split(".")
    found = getattr(module_of(source), first)
    for part in rest:
        found = getattr(found() if inspect.isclass(found) else found, part)
    return found


def module_of(source: str):
    if not source.endswith(".py"):
        return importlib.import_module(source)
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
    from langchain_core.messages import HumanMessage

    usage = usage_counter()
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    async with contextlib.AsyncExitStack() as stack:
        graph = target
        if callable(graph):
            graph = graph(config) if inspect.signature(graph).parameters else graph()
        graph = await opened(stack, graph, remember=False)
        state = await graph.ainvoke({"messages": [HumanMessage(question)]}, config={**config, "callbacks": [usage]})
    return reply_of(state), total(usage.calls), names_of(usage.models)


async def opened(stack: contextlib.AsyncExitStack, graph, *, remember: bool, saver=None):
    """The graph that a graph factory made, ready to invoke.

    With `remember`, it keeps the conversation between invocations, in memory: in `saver` if it is given, which a graph
    built again can carry on from.
    """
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
    if graph.checkpointer or remember:
        from langgraph.checkpoint.memory import InMemorySaver

        # Eval questions don't belong in the database where the agent keeps its real conversations.
        graph.checkpointer = saver or InMemorySaver()
    return graph


def reply_of(state, *, tools: bool = False) -> str:
    """The graph's answer. With `tools`, the graph was given an eval's tools, and an answer is never a call to one."""
    from langchain_core.messages import convert_to_messages

    if state.get("__interrupt__"):
        raise RuntimeError(f"The graph stopped to wait for a person. {NOBODY_THERE}")
    last = convert_to_messages(state["messages"][-1:])[0]
    if last.type != "ai":
        raise RuntimeError(f"The graph ended on a message of type {last.type}, not an answer.")
    if tools and (calls := getattr(last, "tool_calls", None)):
        raise RuntimeError(f"The graph ended its turn with a tool call it didn't run: {calls[0]['name']}")
    return message_text(last.content)


def usage_counter():
    from langchain_core.callbacks import BaseCallbackHandler

    class Usage(BaseCallbackHandler):
        def __init__(self):
            self.calls = []
            self.models = []

        def on_llm_end(self, response, **kwargs):
            message = getattr(response.generations[0][0], "message", None)
            self.calls.append(getattr(message, "usage_metadata", None))
            said = getattr(message, "response_metadata", None) or {}
            self.models.append(said.get("model_name") or said.get("model"))

    return Usage()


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


def names_of(models: list):
    """Each model that was called, once, or None if any call didn't say its model, since a part would look like all."""
    if not models or not all(isinstance(m, str) and m for m in models):
        return None
    return list(dict.fromkeys(models))


class Engine:
    """gg-eval, at the other end of stdin and stdout. It runs the eval's tools and plays the customer."""

    def __init__(self, out, engine_in):
        self.out = out
        self.engine_in = engine_in
        self.writing = threading.Lock()
        self.waiting: dict[str, concurrent.futures.Future] = {}
        self.loop: asyncio.AbstractEventLoop
        self.inbox: asyncio.Queue

    def send(self, message: dict) -> None:
        # Tools may be called from several threads at once.
        with self.writing:
            self.out.write(json.dumps(message).encode() + b"\n")
            self.out.flush()

    def call(self, name: str, arguments: dict) -> concurrent.futures.Future:
        """Asks gg-eval to run one of the eval's tools. The future holds what the tool returned."""
        call_id = uuid.uuid4().hex
        result = concurrent.futures.Future()
        self.waiting[call_id] = result
        self.send({"type": "tool_call", "id": call_id, "name": name, "arguments": arguments})
        return result

    def listen(self) -> None:
        """Starts reading what gg-eval sends, in a thread of its own."""
        self.loop = asyncio.get_running_loop()
        self.inbox = asyncio.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.engine_in:
            message = json.loads(line)
            if message["type"] == "tool_result":
                # A tool's result goes straight to whoever called it, which may be a thread that is waiting for it.
                waiting = self.waiting.pop(message["id"], None)
                # Not if the agent stopped waiting, as when it gave up on the call.
                with contextlib.suppress(concurrent.futures.InvalidStateError):
                    if waiting is not None:
                        waiting.set_result(message["content"])
            else:
                self.loop.call_soon_threadsafe(self.inbox.put_nowait, message)
        # gg-eval is gone. Nothing is left to do, even if the agent is still busy.
        os._exit(0)


def talk(kind: str, entry: str, engine: Engine) -> None:
    asyncio.run(converse(kind, entry, engine))
    engine.send({"type": "ended"})
    # Until gg-eval stops this, or is gone, which ends it from the thread that reads from gg-eval. On Windows, what
    # the agent started can only be found while this is running. Threads that the agent left running aren't waited for.
    threading.Event().wait()


async def converse(kind: str, entry: str, engine: Engine) -> None:
    engine.listen()
    try:
        start = await engine.inbox.get()
        if start["type"] != "start":
            return
        make = load(entry)
        async with contextlib.AsyncExitStack() as stack:
            if kind == "langgraph":
                turn, retool = await graph_turns(stack, make, start, engine)
            else:
                turn, retool = await function_turns(make, start, engine)
            while (message := await engine.inbox.get())["type"] in ("user", "tools"):
                if message["type"] == "tools":
                    await retool(message["tools"])
                    continue
                text, usage, models = await turn(message["text"])
                engine.send({"type": "reply", "text": text, "usage": usage, "models": models})
    except BaseException as e:
        message = traceback.format_exc()
        if len(message) > MOST_ERROR_CHARS:
            place = traceback.format_list(traceback.extract_tb(e.__traceback__)[-1:])
            message = "".join([*place, *traceback.format_exception_only(type(e), e)])[:MOST_ERROR_CHARS]
        engine.send({"type": "error", "message": message})


async def graph_turns(stack: contextlib.AsyncExitStack, make, start: dict, engine: Engine):
    """`make` takes LangChain tools and the system prompt, and returns a graph that uses them."""
    from langchain_core.messages import HumanMessage
    from langchain_core.tools import StructuredTool

    def langchain_tool(spec: dict) -> StructuredTool:
        def call(**arguments):
            return engine.call(spec["name"], arguments).result()

        async def call_async(**arguments):
            return await asyncio.wrap_future(engine.call(spec["name"], arguments))

        return StructuredTool.from_function(
            func=call,
            coroutine=call_async,
            name=spec["name"],
            description=spec["description"],
            args_schema=spec["parameters"],
        )

    from langgraph.checkpoint.memory import InMemorySaver

    # Where the conversation is kept, which a graph built again with other tools carries on from.
    saver = InMemorySaver()
    # The graph built with the tools the agent has now, and what it opened, such as a factory's context.
    graphs = []

    async def close(*failed) -> bool:
        # With the error that ended the conversation, if one did, as a factory's context manager would have it.
        if not graphs:
            return False
        return bool(await graphs.pop()[0].__aexit__(*failed))

    stack.push_async_exit(close)

    async def retool(specs: list) -> None:
        # The graph before is closed first, so that what it held can be opened again by the next.
        await close(None, None, None)
        own = contextlib.AsyncExitStack()
        try:
            graph = make([langchain_tool(spec) for spec in specs], start["system"])
            graphs.append((own, await opened(own, graph, remember=True, saver=saver)))
        except BaseException as e:
            await own.__aexit__(type(e), e, e.__traceback__)
            raise

    await retool(start["tools"])
    # One conversation, so one thread, and each turn sends only the customer's new message.
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}

    async def turn(text: str):
        usage = usage_counter()
        state = await graphs[-1][1].ainvoke({"messages": [HumanMessage(text)]}, config={**config, "callbacks": [usage]})
        return reply_of(state, tools=True), total(usage.calls), names_of(usage.models)

    return turn, retool


class Tool:
    """One of the eval's tools, for an agent written in plain Python.

    Called with keyword arguments, it returns the tool's result as text. Called from async code, it returns something to
    await for that text instead.
    """

    def __init__(self, engine: Engine, spec: dict):
        self.name = spec["name"]
        self.description = spec["description"]
        self.parameters = spec["parameters"]
        self._engine = engine

    def __call__(self, **arguments):
        result = self._engine.call(self.name, arguments)
        try:
            on_our_loop = asyncio.get_running_loop() is self._engine.loop
        except RuntimeError:
            on_our_loop = False
        # Waiting here would stop the loop that async agents run on.
        return asyncio.wrap_future(result) if on_our_loop else result.result()

    def __repr__(self):
        return f"Tool({self.name!r})"


async def function_turns(make, start: dict, engine: Engine):
    """`make` takes the tools and the system prompt, and returns a function that answers each of the customer's
    messages."""
    respond = make([Tool(engine, spec) for spec in start["tools"]], start["system"])
    if inspect.isawaitable(respond):
        respond = await respond

    async def turn(text: str):
        # In a thread of its own, so that the tools it calls can wait for their results. An async function only makes
        # its coroutine there, which then runs here.
        answer = await asyncio.to_thread(respond, text)
        if inspect.isawaitable(answer):
            answer = await answer
        if not isinstance(answer, str):
            raise TypeError(f"The agent returned {type(answer).__name__}, not text")
        return answer, None, None

    async def retool(specs: list) -> None:
        raise RuntimeError("A plain Python agent can't be given other tools part-way through a conversation.")

    return turn, retool


# Agents that start worker processes make Python load this file again in each one.
if __name__ == "__main__":
    main()
elif __name__ == "__mp_main__":
    on_another_model()
