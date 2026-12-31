"""Offers a user's agent to Inspect as a model, for an eval that hands the agent its own tools and talks with it.

The eval then runs as published: its solver plays the customer, or says the user's turns, and runs the tools, and its
scorer reads the tool calls where the model's would be. The agent runs in its own interpreter, one process for each
task, and is sent what the model would be sent. See python_runner.py for how the two sides talk.
"""

import asyncio
import contextvars
import json
import locale
import math
import os
import signal
import sys
import tempfile
import uuid
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from typing import IO, Any, NoReturn, cast

import anyio
from anyio.abc import Process
from anyio.streams.buffered import BufferedByteReceiveStream
from inspect_ai.log._samples import sample_active
from inspect_ai.model import (
    ChatMessage,
    ChatMessageSystem,
    ChatMessageTool,
    ChatMessageUser,
    GenerateConfig,
    Model,
    ModelAPI,
    ModelOutput,
    modelapi,
)
from inspect_ai.solver import TaskState
from inspect_ai.tool import ToolChoice, ToolInfo
from inspect_ai.util import store

from gg_eval import own_keys
from gg_eval.agents import AgentError, Launch, for_an_error, redact, reported_usage
from gg_eval.other_model import RECORD, OtherModel, Serving

# How long the agent may take over a turn: from the customer's message to its reply, tool calls included.
TURN_TIMEOUT_S = 600
WINDOWS = sys.platform == "win32"
# How long the agent has to finish once its task has ended, before it is stopped.
END_WAIT_S = 5
MOST_LINE_BYTES = 50_000_000
# Read from the end of what the agent printed, before secrets are taken out and it is cut to MOST_ERROR_CHARS.
MOST_PRINTED_BYTES = 1_000_000

# Kept in each task's store, which Inspect writes to the log.
RUNNER = "gg-eval:runner"
# Each turn's tool calls, as the agent made them, each {"function": name, "arguments": dict}: those that the eval turned
# down as well, and with arguments that the eval's tools can't change since.
CALLS = "gg-eval:calls"
AGENT_MODELS = "gg-eval:agent-models"
"""Where an answer's metadata has the models that the agent called for it, or None if it didn't say."""


@dataclass
class _Runner:
    """python_runner.py, talking with the agent for one task."""

    process: Process
    lines: BufferedByteReceiveStream
    errors: IO[bytes]
    """What the agent printed, which python_runner.py sends to stderr."""
    env: dict[str, str] | None = field(repr=False)
    seen: int = 0
    """How many of the conversation's messages the agent has been sent, the system prompt included."""
    tools: list[dict] | None = None
    """The tools the agent was last sent, once it has started."""
    started: bool = False
    deadline: float = math.inf
    """When the agent's turn runs out, by anyio's clock."""
    on: Serving | None = None
    """What answers in the place of its own model, if another does."""
    acted: bool = False
    """Whether it has replied or called a tool."""

    async def send(self, message: dict) -> None:
        assert self.process.stdin
        await self.process.stdin.send(json.dumps(message).encode() + b"\n")

    async def receive(self) -> dict:
        line = await self.lines.receive_until(b"\n", MOST_LINE_BYTES)
        return json.loads(own_keys.without_models_keys(line.decode(), self.env))

    def printed(self) -> str:
        skipped = max(0, self.errors.seek(0, os.SEEK_END) - MOST_PRINTED_BYTES)
        self.errors.seek(skipped)
        text = self.errors.read().decode("utf-8", "replace")
        # Not half a line, which can start with half a key.
        return self.said(text.partition("\n")[2] or "It printed a line too long to show." if skipped else text)

    def said(self, text: str) -> str:
        """Something the agent wrote, fit to go in an error."""
        return for_an_error(text, self.env)

    async def close(self) -> None:
        try:
            await self._end()
        finally:
            if self.on:
                await self.on.close()

    async def _end(self) -> None:
        # The agent's own ending first, such as the exit of a graph's context manager. A child that never reads could
        # keep this waiting, as could one that doesn't end.
        with anyio.move_on_after(END_WAIT_S):
            with suppress(
                anyio.BrokenResourceError,
                anyio.ClosedResourceError,
                anyio.IncompleteRead,
                anyio.DelimiterNotFound,
                OSError,
                ValueError,
            ):
                await self.send({"type": "end"})
                while await self.receive() != {"type": "ended"}:
                    pass
        # Then whatever it left running. The runner waits for this, since once it is gone, Windows can't tell what it
        # started.
        if WINDOWS:
            taskkill = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "taskkill.exe")
            with anyio.move_on_after(END_WAIT_S), suppress(OSError):
                await anyio.run_process([taskkill, "/pid", str(self.process.pid), "/T", "/F"], check=False)
        else:
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(self.process.pid, signal.SIGKILL)
        if self.process.returncode is None:
            with suppress(ProcessLookupError):
                self.process.kill()
        with anyio.move_on_after(END_WAIT_S):
            await self.process.wait()
        await self.process.aclose()
        # anyio leaves the process's transport to the garbage collector, which on Windows then complains about its
        # pipes, closed by then. Closed here, it is let go of on the next turn of the event loop.
        transport = getattr(getattr(self.process, "_process", None), "_transport", None)
        if transport is not None:
            transport.close()
            await anyio.lowlevel.checkpoint()
        self.errors.close()


class AgentModel(ModelAPI):
    """The user's agent, in the place of the model that an eval would test."""

    def __init__(self, model_name: str, launch: Launch, other: OtherModel | None = None) -> None:
        super().__init__(model_name)
        self.launch = launch
        self.other = other
        self.runners: dict[str, _Runner] = {}
        self.tell: Callable[[tuple[str | int, int], str | None], None] = lambda task, error: None
        """Told of each task's failure, or None for one whose agent has answered. See first_tasks.py."""

    async def generate(
        self, input: list[ChatMessage], tools: list[ToolInfo], tool_choice: ToolChoice, config: GenerateConfig
    ) -> ModelOutput:
        # The eval's sampling settings, such as its temperature, are left to the agent, which has its own.
        runner = await self._runner(input)
        new = input[runner.seen :]
        if not new:
            # Inspect retrying a call. The agent has already been sent this, and would take it as another turn.
            self._fail(f"{self.model_name} was asked the same thing twice.")
        messages, said = [], []
        specs = [
            {"name": t.name, "description": t.description, "parameters": t.parameters.model_dump(exclude_none=True)}
            for t in tools
        ]
        if not runner.started:
            # An eval with no system prompt, such as BFCL multi-turn, starts with the user.
            system = input[0].text if isinstance(input[0], ChatMessageSystem) else ""
            messages.append({"type": "start", "system": system, "tools": specs})
            runner.tools = specs
        for message in new:
            if isinstance(message, ChatMessageTool):
                # As tau2-bench gives a tool's error to the agent.
                content = f"Error: {message.error.message}" if message.error else message.text
                messages.append({"type": "tool_result", "id": message.tool_call_id, "content": content})
            elif isinstance(message, ChatMessageUser):
                said.append(message.text)
            else:
                self._fail(f"The eval sent {self.model_name} a message from the {message.role}.")
        if said:
            # A new turn. The tool calls in it don't add to its time.
            runner.deadline = anyio.current_time() + TURN_TIMEOUT_S
            # Tools that the eval has changed since, as BFCL multi-turn adds some, which the agent takes from this turn
            # on. In the order the eval gives them, but a change of order alone isn't a change.
            if _by_name(specs) != _by_name(runner.tools or []):
                messages.append({"type": "tools", "tools": specs})
                runner.tools = specs
            messages.append({"type": "user", "text": "\n\n".join(said)})
            store().set(CALLS, [*store().get(CALLS, []), []])
        try:
            event = await apart(self._exchange(runner, messages))
        except TimeoutError:
            self._fail(f"{self.model_name} took longer than {TURN_TIMEOUT_S} seconds to answer.")
        except (anyio.IncompleteRead, anyio.BrokenResourceError, anyio.DelimiterNotFound, ValueError):
            self._fail(f"{self.model_name} stopped:\n{runner.printed()}")
        if runner.on:
            if event.get("type") == "reply":
                runner.on.check_answered()
            if runner.on.problem:
                self._fail(runner.on.problem)
        # And the message that this call returns, which the agent sent.
        runner.seen = len(input) + 1
        if event.get("type") in ("tool_call", "reply"):
            runner.acted = True
            self._tell(None)
        match event.get("type"):
            case "tool_call":
                *turns, calls = store().get(CALLS, [[]])
                made = {"function": event["name"], "arguments": json.loads(json.dumps(event["arguments"]))}
                store().set(CALLS, [*turns, [*calls, made]])
                return ModelOutput.for_tool_call(
                    self.model_name, event["name"], event["arguments"], tool_call_id=event["id"]
                )
            case "reply":
                output = ModelOutput.from_content(model=self.model_name, content=event["text"])
                output.usage = runner.on.take_used() if runner.on else reported_usage(event["usage"])
                # On another model, the agent is told that its own answered.
                output.metadata = {AGENT_MODELS: None if runner.on else event["models"]}
                return output
            case _:
                why = runner.said(event["message"]) if event.get("message") else runner.printed()
                # INSPECT_TRACEBACK_LOCALS=1 would log it, with any key that is in it.
                del event
                self._fail(f"{self.model_name} failed:\n{why}")

    async def _exchange(self, runner: _Runner, messages: list[dict]) -> dict:
        with anyio.fail_after(max(0.0, runner.deadline - anyio.current_time())):
            for message in messages:
                await runner.send(message)
            runner.started = True
            return await runner.receive()

    async def _runner(self, input: list[ChatMessage]) -> _Runner:
        """The agent's process for this task, started on the task's first call."""
        key = store().get(RUNNER)
        if key is not None:
            if key not in self.runners:
                self._fail(f"{self.model_name} was called after its task ended.")
            return self.runners[key]
        if not input:
            self._fail(f"The eval sent {self.model_name} nothing to start with.")
        key = uuid.uuid4().hex
        store().set(RUNNER, key)
        on = await self._on_other()
        launch = on.launch if on else self.launch
        errors = tempfile.TemporaryFile()
        try:
            process = await anyio.open_process(
                launch.command,
                **launch.there(),
                stderr=errors,
                # So that what the agent starts can be ended with it. Windows ends the whole tree instead.
                start_new_session=not WINDOWS,
            )
        except Exception as err:
            errors.close()
            if on:
                await on.close()
            if isinstance(err, AgentError):
                self._fail(str(err))
            self._fail(f"{self.model_name} couldn't start: {redact(str(err), self.launch.env)}")
        assert process.stdout
        runner = _Runner(process, BufferedByteReceiveStream(process.stdout), errors, self.launch.env, on=on)
        # The system prompt goes in the agent's start, and the rest as what the user says.
        runner.seen = 1 if isinstance(input[0], ChatMessageSystem) else 0
        self.runners[key] = runner
        return runner

    async def _on_other(self) -> Serving | None:
        try:
            return await Serving.start(self.other, self.launch) if self.other else None
        except AgentError as err:
            self._fail(str(err))

    def _tell(self, error: str | None) -> None:
        active = sample_active()
        if active is not None and active.sample.id is not None:
            self.tell((active.sample.id, active.epoch), error)

    def _fail(self, message: str) -> NoReturn:
        self._tell(message)
        end_task(message)

    async def end(self, state: TaskState) -> None:
        """Stops the agent's process for a task, and what it started, however the task ended."""
        runner = self.runners.pop(state.store.get(RUNNER), None)
        if runner is not None:
            await runner.close()
            if runner.on:
                if runner.acted:
                    runner.on.check_seen()
                state.metadata[RECORD] = runner.on.record()


def end_task(message: str) -> NoReturn:
    """Ends the task that is going on, with this error as its outcome.

    The eval's own loop catches whatever a model raises and carries on, which would score an agent that is broken, or
    whose customer is, as one that answered wrong.
    """
    error = _Failed(message)
    active = sample_active()
    if active is not None:
        active.sentinel_failed(error)
    # Not what it came from, which went through functions with all of the environment in their variables.
    raise error from None


class _Failed(AgentError):
    """An error whose text can be written in the system's encoding, and whose `message`, which Inspect logs in place
    of the error's repr, is the text as it was."""

    def __init__(self, text: str) -> None:
        super().__init__(_printable(text))
        self.message = repr(AgentError(text))


def _printable(text: str) -> str:
    """The text, with what the system's own encodings can't write escaped, as \\u03c4.

    The eval prints its model's errors, and Inspect writes each error's traceback to a file, both in the system's
    encoding, which on Windows is often cp1252. A character that can't be written there ends the whole run.
    """
    own = "utf-8" if sys.flags.utf8_mode else locale.getencoding()
    for encoding in {own, getattr(sys.stdout, "encoding", None) or own, getattr(sys.stderr, "encoding", None) or own}:
        with suppress(LookupError):
            text = text.encode(encoding, "backslashreplace").decode(encoding)
    return text


def _by_name(specs: list[dict]) -> dict[str, dict]:
    return {spec["name"]: spec for spec in specs}


async def apart[T](work: Coroutine[Any, Any, T]) -> T:
    """Does the work in a task that can't reach the task it's for.

    A deadline's timer stays in the event loop until its time, even once it is cancelled, and keeps what the task that
    set it could reach, its store included. In tau2-bench that is two copies of the eval's database, about 60 MB, for
    each task that has ended, until gg-eval's 10-minute deadline for its last turn comes.
    """
    return await asyncio.get_running_loop().create_task(work, context=contextvars.Context())


def agent_model(name: str, launch: Launch, other: OtherModel | None = None) -> tuple[Model, AgentModel]:
    """The agent as Inspect's model, and its API, which ends each task's process. With `other`, the agent is on that
    model and not its own.

    Made here and not by name through Inspect, which would write the agent's variables, given to it in `launch`, to the
    log.
    """
    api = cast(Any, _registered)(name, launch, other)
    return Model(api, GenerateConfig()), api


@modelapi(name="gg-agent")
def _registered() -> type[ModelAPI]:
    return AgentModel
