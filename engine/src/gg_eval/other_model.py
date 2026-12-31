"""Runs a Python or LangGraph agent on another model than the one in its code.

For each task, a server on this computer takes the calls that the agent makes to its model, asks the chosen one, and
answers as the agent's own would have. The agent is given the server's address and a throwaway token, and redirect.py
sends it the calls of an agent that has an address of its own in its code. The chosen model's key stays here.

A run where a call went anywhere else, or where none was seen, has no score, as it isn't known to be the model's.
"""

import asyncio
import contextvars
import hmac
import secrets
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from typing import TYPE_CHECKING, Annotated, Any, NoReturn, TypedDict
from urllib.parse import urlsplit

import anyio
from aiohttp import web
from inspect_ai.log import EvalSample
from inspect_ai.model import ChatMessageAssistant, GenerateConfig, Model, ModelOutput, ModelUsage, get_model
from inspect_ai.solver._task_state import sample_state
from pydantic import ConfigDict, Field, with_config

from gg_eval import agent_key, local_server, models, own_keys, run_on
from gg_eval.agents import MOST_ERROR_CHARS, AgentError, redact
from gg_eval.claude_codex import Answer
from gg_eval.failures import NO_ANSWER
from gg_eval.first_tasks import FirstTasks, RunEnded
from gg_eval.model_calls import DIALECTS, CantPassOn, Dialect
from gg_eval.redirect import DEPLOYMENT, SEARCHES, SERVER, STOPPED, TOKEN, TOKEN_HEADER, TRACES

if TYPE_CHECKING:
    from gg_eval.agents import Ask, Launch

RECORD = "gg-eval:other_model"
"""Where a task's metadata has what became of its agent's calls."""
MOST_BODY_BYTES = 100_000_000
MOST_NAMES = 20
# What an agent could sign in with or be billed to besides a key, or have added to its calls.
NOT_FOR_IT = (
    *("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS"),
    *("AZURE_OPENAI_AD_TOKEN", "OPENAI_ADMIN_KEY", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "OPENAI_CUSTOM_HEADERS"),
)

_Name = Annotated[str, Field(max_length=200)]


@with_config(ConfigDict(extra="forbid", strict=True))
class OnOtherModel(TypedDict):
    """That a run's agent was put on another model than its own."""

    model: _Name
    """The one that was used, as PROVIDER/MODEL."""
    asked_for: Annotated[list[_Name], Field(max_length=MOST_NAMES)]
    """Those that its code asked for, the most asked first. None for a run whose every task failed before that."""
    changed: Annotated[list[_Name], Field(max_length=MOST_NAMES)]
    """What its code set for its model that the other wasn't given."""


class OtherModelError(AgentError):
    pass


def short(name: str) -> str:
    """A model's name without its provider or the server that it is on."""
    provider, _, model = name.partition("/")
    return model.partition("/")[2] or model if provider in models.SERVICES else model or name


def ran_on(used: str, own: list[str]) -> str:
    """`own` is what is known of the models that its code asked for, or none if that isn't known."""
    return f"Ran on {used} instead of {_and(own) or 'its own model'}. {_cant_see(own)}"


def _cant_see(own: list[str]) -> str:
    still = own[0] if len(own) == 1 else "its own models" if own else "its own model"
    return f"gg-eval can't see every call, so part of this score may still come from {still}."


def said(on: OnOtherModel) -> str:
    """What is to be read wherever the run's score is."""
    used = short(on["model"])
    if not on["asked_for"]:
        return f"Put on {used}, but it failed before it asked its model anything."
    own = [name for name in on["asked_for"] if name != used]
    text = ran_on(used, own) if own else f"Ran on {used}, asked through gg-eval. {_cant_see(own)}"
    if on["changed"]:
        text += f" Not passed on to {used}: {_and(on['changed'])}."
    return text


def _and(names: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(names[:-1]), *names[-1:]]))


def check(name: str) -> None:
    """Fails unless an agent can be put on this model."""
    provider, _, model = name.partition("/")
    if not model:
        raise OtherModelError(
            f"{name} isn't the name of a model that an agent with a model in its own code can be put on. Write"
            " PROVIDER/MODEL, such as anthropic/claude-sonnet-5-6."
        )
    why = run_on.on_a_subscription(name)
    if why is None and models.cloud_of(provider, model):
        why = "It would need your account with a cloud, which gg-eval can't keep from the agent."
    if why:
        raise OtherModelError(
            f"{name} can't answer for the agent. {why} Choose one on an API key, a server you connected or this "
            "computer with --agent-model."
        )


@dataclass
class OtherModel:
    """The model that a run's agent is put on."""

    name: str
    agent: str
    tasks: FirstTasks

    @property
    def stopped(self) -> str | None:
        """Why the run can't have a score, once that is known. No more is asked of the model then."""
        return self.tasks.ended

    @cached_property
    def model(self) -> Model:
        model = get_model(self.name)
        return local_server.Watched(model, self._gone, self.tasks.over) if local_server.is_here(model) else model

    def _gone(self, where: str) -> NoReturn:
        self.stop(f"the server at {where} stopped answering.", None, "Start it, and run again.")
        raise RuntimeError(self.stopped)

    def stop(self, why: str, env: Mapping[str, str] | None, then: str = "It can only run on its own model.") -> None:
        """Ends the run. With the agent's environment, as the reason can have a secret of its in it."""
        with suppress(RunEnded):
            self.tasks.end(f"{self.agent} can't be scored on {short(self.name)}: {redact(why, env)} {then}")

    def without_keys(self, env: dict[str, str], instead: str = "none") -> dict[str, str]:
        """The agent's variables, with another value for every key of a model, this one's too."""
        key = getattr(self.model.api, "api_key", None) or ""
        return {
            name: instead
            if (own_keys.is_models_key(name) and name.endswith(own_keys.KEY))
            or (len(key) >= own_keys.SHORTEST_SECRET and key in value)
            else value
            for name, value in env.items()
            if name not in NOT_FOR_IT
        }

    def ask(self, launch: "Launch", ask_with: "Callable[[Launch], Ask]") -> "Ask":
        """How the agent is asked a question, given how it is with its own model."""

        async def ask(question: str) -> Answer:
            task = await Serving.start(self, launch)
            try:
                answer = await ask_with(task.launch)(question)
                task.check_seen()
                task.check_answered()
            except Exception:
                if not task.problem:
                    raise
            finally:
                await task.close()
                if state := sample_state():
                    state.metadata[RECORD] = task.record()
            # Rather than what the agent made of it.
            if task.problem:
                raise AgentError(task.problem)
            # Without the models that it says it called: it was told that its own answered.
            return Answer(answer.text, task.take_used())

        return ask


@dataclass
class Serving:
    """The server for one task's agent."""

    other: OtherModel
    launch: "Launch"
    """How to start the agent, so that its calls come here."""
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    failed: str | None = None
    """Why the model didn't answer a call. The task fails then, whatever its agent made of it."""
    calls: int = 0
    answered: int = 0
    """How many calls there had been when the model last answered one."""
    asked_for: Counter[str] = field(default_factory=Counter)
    changed: dict[str, None] = field(default_factory=dict)
    """In the order they were first seen."""
    used: ModelUsage | None = field(default_factory=ModelUsage)
    """Since it was last taken, or None once a call's tokens are unknown."""
    replies: dict[str, ChatMessageAssistant] = field(default_factory=dict)
    """The model's own messages, by the first tool call in each: they have its reasoning, which the agent isn't given,
    and which some models need back with the tool's result."""
    runner: web.AppRunner | None = None

    @classmethod
    async def start(cls, other: OtherModel, launch: "Launch") -> "Serving":
        if other.stopped:
            raise AgentError(other.stopped)
        task = cls(other, launch)
        # Apart from the eval's task: Inspect would put the model's calls and tokens in with those of the eval's own.
        port = await asyncio.create_task(task._serve(), context=contextvars.Context())
        task.launch = replace(launch, given=lambda env: task._environment(env, port))
        return task

    async def _serve(self) -> int:
        # An agent that stops waiting for an answer, as when it tries again, has no more use for it.
        app = web.Application(client_max_size=MOST_BODY_BYTES, middlewares=[self._only_the_agent])
        for path, dialect in DIALECTS.items():
            app.router.add_post(path, partial(self._answer, dialect))
        app.router.add_post(STOPPED, self._was_stopped)
        app.router.add_post(TRACES, self._drop)
        app.router.add_route("*", "/{path:.*}", self._not_served)
        self.runner = web.AppRunner(app, access_log=None, handler_cancellation=True, shutdown_timeout=0)
        await self.runner.setup()
        site = web.TCPSite(self.runner, models.HERE, 0)
        await site.start()
        return self.runner.addresses[0][1]

    async def close(self) -> None:
        if self.runner:
            # Also when the task was ended.
            with anyio.CancelScope(shield=True):
                await self.runner.cleanup()

    def _environment(self, env: dict[str, str], port: int) -> dict[str, str]:
        """The agent's, with every model's key in it swapped for the token, and the server as OpenAI's and Anthropic's
        address. A library that asks another service then gets no answer there."""
        # Without a proxy, which would be sent what is for this computer.
        direct = {
            name: _with(env.get(name) or env.get(name.swapcase()), models.HERE) for name in ("NO_PROXY", "no_proxy")
        }
        kept = self.other.without_keys(env, self.token)
        server = f"http://{models.HERE}:{port}"
        openai, anthropic = dict.fromkeys(("OPENAI_BASE_URL", "OPENAI_API_BASE"), f"{server}/v1"), server
        keys = dict.fromkeys(("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "AZURE_OPENAI_API_KEY"), self.token)
        # Azure's libraries don't start without these. The agent's own are kept, as its calls come here all the same.
        azure = {"AZURE_OPENAI_ENDPOINT": server, "OPENAI_API_VERSION": "2024-10-21"}
        # And `openai.chat`, with no client made, doesn't start with a key for each and nothing to say which to use.
        azure["OPENAI_API_TYPE"] = "openai"
        addresses = openai | {"ANTHROPIC_BASE_URL": anthropic}
        # Left as it is, a call there is stopped: the model that answers here in its place doesn't search.
        for name in addresses:
            own = env.get(name) or agent_key.in_dotenv(self.launch.folder, name) or ""
            if (urlsplit(own).hostname or "").endswith(SEARCHES):
                addresses[name] = own
        return azure | kept | direct | addresses | {SERVER: server, TOKEN: self.token} | keys

    @web.middleware
    async def _only_the_agent(self, request: web.Request, handler: Any) -> web.StreamResponse:
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        given = (request.headers.get(TOKEN_HEADER), bearer, request.headers.get("x-api-key"))
        if not any(hmac.compare_digest(token.encode(), self.token.encode()) for token in given if token):
            return _refused("This server is for one run of gg-eval, which has its own key for it.", 401)
        return await handler(request)

    async def _was_stopped(self, request: web.Request) -> web.Response:
        where = str((await request.json()).get("where"))
        self.other.stop(
            f"it called {self._shown(where)}, and gg-eval can't put that on another model.", self.launch.env
        )
        return web.json_response({})

    async def _drop(self, _request: web.Request) -> web.Response:
        return web.json_response({})

    async def _not_served(self, request: web.Request) -> web.Response:
        # Reading, such as a list of models, does nothing that a score could be from.
        if request.method not in ("GET", "HEAD"):
            what = f"it asked its model's service for {self._shown(request.path)}"
            self.other.stop(f"{what}, and gg-eval can only pass on questions to a model.", self.launch.env)
        return _refused(self.other.stopped or "gg-eval doesn't have this.", 404)

    async def _answer(self, dialect: Dialect, request: web.Request) -> web.Response:
        if self.other.stopped:
            return _refused(self.other.stopped)
        try:
            body = await request.json()
            body["model"] = body.get("model") or request.headers.get(DEPLOYMENT) or "unnamed"
            call = await dialect.read(body)
        except CantPassOn as err:
            self.other.stop(f"{err}, and gg-eval can't pass that on to another model.", self.launch.env)
            return _refused(str(self.other.stopped))
        except Exception as err:
            self.other.stop(
                f"gg-eval couldn't read one of its calls to its model ({type(err).__name__}).", self.launch.env
            )
            return _refused(str(self.other.stopped))
        self.calls += 1
        self.asked_for[self._shown(call.model)] += 1
        self.changed |= dict.fromkeys(call.changed)
        try:
            output = await self._ask(self.other.model, call)
        except asyncio.CancelledError:
            # The agent stopped waiting, and what the call used isn't known.
            self.used = None
            raise
        except Exception as err:
            # Inspect has the whole request before what went wrong.
            why = redact(str(err).rpartition("\n}\n\n")[2], self.launch.env)[:MOST_ERROR_CHARS]
            self.failed = self.failed or f"{self.other.name}{NO_ANSWER}{why}"
            # Not as an error that the agent's library would try again after: Inspect has tried.
            return _refused(self.failed)
        self.answered = self.calls
        reply = output.choices[0].message
        if reply.tool_calls:
            self.replies[reply.tool_calls[0].id] = reply
        sent, kind = dialect.write(body, output, int(time.time()))
        return web.Response(text=sent, content_type=kind)

    async def _ask(self, model: Model, call: Any) -> ModelOutput:
        messages = [self._as_it_was(m) if isinstance(m, ChatMessageAssistant) else m for m in call.messages]
        config = GenerateConfig(
            stop_seqs=call.stop, response_schema=call.schema, parallel_tool_calls=call.parallel_tool_calls
        )
        output = await model.generate(messages, call.tools, call.tool_choice, config)
        self.used = self.used + output.usage if self.used and output.usage else None
        if output.error or not output.choices:
            raise RuntimeError(output.error or "it sent nothing back")
        for made in output.choices[0].message.tool_calls or []:
            if made.parse_error:
                # Inspect has no arguments for it then, and an agent would take that as a call without any.
                raise RuntimeError(f"it called {made.function} with arguments that aren't JSON")
        # As Inspect says that a model doesn't take a choice of tool that must be used.
        if "tool_choice_degraded" in (output.metadata or {}):
            self.changed |= {"having to use a tool": None}
        return output

    def _as_it_was(self, message: ChatMessageAssistant) -> ChatMessageAssistant:
        """The model's own message in the place of what the agent sent back of it, unless the agent changed it."""
        own = self.replies.get(message.tool_calls[0].id) if message.tool_calls else None
        if own is None or own.text.strip() != message.text.strip():
            return message
        made = [[(c.id, c.function, c.arguments) for c in m.tool_calls or []] for m in (own, message)]
        return own if made[0] == made[1] else message

    def _shown(self, text: str) -> str:
        """What the agent wrote, without its secrets. They go first, as one that is cut short can't be told."""
        return _shown(redact(text, self.launch.env))

    def take_used(self) -> ModelUsage | None:
        """The tokens since this was last asked."""
        used, self.used = self.used, ModelUsage()
        return used

    @property
    def problem(self) -> str | None:
        """Why nothing that the agent says now counts."""
        return self.other.stopped or self.failed

    def check_seen(self) -> None:
        """For a task that the agent has done: the run has no score if no call of it came here."""
        if not self.calls:
            self.other.stop(
                "it answered a task without any call to a model that gg-eval could see, so the answer may be another "
                "model's.",
                self.launch.env,
            )

    def check_answered(self) -> None:
        """For when the agent has said something: its task fails if the model hasn't answered since its last call began.
        An agent can ask again when an answer is slow, or ask twice and take the first, but not go on without one."""
        if self.calls > self.answered:
            self.failed = self.failed or (
                f"The agent went on without an answer to its last call to {short(self.other.name)}, as when it stops "
                "waiting for one, so what it said may not be from the model."
            )

    def record(self) -> dict[str, Any]:
        asked_for = [name for name, _ in self.asked_for.most_common(MOST_NAMES)]
        return {"calls": self.calls, "asked_for": asked_for, "changed": [*self.changed][:MOST_NAMES]} | (
            {"stopped": self.other.stopped} if self.other.stopped else {}
        )


@dataclass
class Tally:
    """What became of a run's calls, from the records of its tasks."""

    model: str
    asked_for: Counter[str] = field(default_factory=Counter)
    """By how many tasks."""
    changed: dict[str, None] = field(default_factory=dict)
    seen: bool = True

    def add(self, s: EvalSample, *, failed: bool) -> None:
        record = (s.metadata or {}).get(RECORD)
        record = record if isinstance(record, dict) else {}
        # A task that failed may not have come as far as a call.
        self.seen &= "stopped" not in record and (failed or bool(record.get("calls")))
        self.asked_for.update(_names(record.get("asked_for")))
        self.changed |= dict.fromkeys(_names(record.get("changed")))

    def result(self) -> OnOtherModel | None:
        """None for a run whose score isn't known to be the model's."""
        if not self.seen:
            return None
        asked_for = [name for name, _ in self.asked_for.most_common(MOST_NAMES)]
        return {"model": _shown(self.model), "asked_for": asked_for, "changed": [*self.changed][:MOST_NAMES]}


def plain(on: OnOtherModel) -> OnOtherModel:
    """As a kept result has it, without what could change what a terminal shows."""
    return {
        "model": _shown(on["model"]),
        "asked_for": [_shown(name) for name in on["asked_for"]],
        "changed": [_shown(what) for what in on["changed"]],
    }


def _names(value: object) -> Iterable[str]:
    return [_shown(name) for name in value if isinstance(name, str)] if isinstance(value, list) else []


def _shown(text: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in text)[:200]


def _with(hosts: str | None, host: str) -> str:
    return hosts if hosts == "*" else ",".join(filter(None, [hosts, host]))


def _refused(why: str, status: int = 400) -> web.Response:
    """An error as OpenAI and Anthropic both write theirs."""
    return web.json_response(
        {"type": "error", "error": {"type": "invalid_request_error", "message": why}}, status=status
    )
