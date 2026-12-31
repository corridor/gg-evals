"""The calls that an agent makes to its model, in OpenAI's two formats and Anthropic's, read for any of Inspect's models
and answered in the format that they came in.

Inspect has the same in its agent bridge, whose modules are its own. This uses only what Inspect offers to others: how
it reads the messages of each format. An answer has no reasoning in it, which Inspect's would have as text.
"""

import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, cast

from inspect_ai.model import (
    ChatMessage,
    ChatMessageSystem,
    ChatMessageUser,
    ModelOutput,
    ModelUsage,
    ResponseSchema,
    messages_from_anthropic,
    messages_from_openai,
    messages_from_openai_responses,
)
from inspect_ai.tool import ToolChoice, ToolFunction, ToolInfo, ToolParams
from inspect_ai.util import JSONSchema


class CantPassOn(Exception):
    """What the agent did that no other model can be asked for, to follow the agent's name."""


@dataclass
class Call:
    model: str
    messages: list[ChatMessage]
    tools: list[ToolInfo] = field(default_factory=list)
    tool_choice: ToolChoice | None = None
    parallel_tool_calls: bool | None = None
    schema: ResponseSchema | None = None
    stop: list[str] | None = None
    changed: list[str] = field(default_factory=list)
    """What it sets that isn't passed on, in plain words."""


@dataclass(frozen=True)
class Dialect:
    read: Callable[[dict[str, Any]], Awaitable[Call]]
    write: Callable[[dict[str, Any], ModelOutput, int], tuple[str, str]]
    """Given the call, what the model said and the time: the answer's text and its type."""


# A field that is in neither of these is said to be changed, as an agent could rely on it.
READ = {
    *("model", "messages", "input", "instructions", "system", "tools", "tool_choice", "parallel_tool_calls"),
    *("response_format", "text", "output_config", "output_format", "stop", "stop_sequences", "stream"),
}
SAYS_NOTHING = {
    # Of what the model is to do: who asks, how it is billed, kept or sent.
    *("user", "metadata", "store", "service_tier", "safety_identifier", "prompt_cache_key", "prompt_cache_retention"),
    *("prompt_cache_options", "stream_options", "include", "cache_control", "background", "inference_geo", "betas"),
}
# A setting that is made for one model can be wrong for another, or refused by it: Claude's newer models take no
# temperature, and a limit on GPT-4.1's answer would cut a model that reasons first short.
NAMES = {
    **dict.fromkeys(("max_tokens", "max_completion_tokens", "max_output_tokens"), "token limit"),
    **dict.fromkeys(("reasoning", "reasoning_effort", "thinking"), "reasoning effort"),
    **dict.fromkeys(("logprobs", "top_logprobs"), "log probabilities"),
}
DEFAULTS: dict[str, Any] = {"n": 1, "truncation": "disabled", "logprobs": False, "top_logprobs": 0}


# What has the provider search as the model answers: a field that does so even when it is empty, and the models that
# always do.
SEARCH_FIELDS = ("web_search_options", "search_parameters")
SEARCHES = re.compile(
    r"-search-(preview|api)|[:-]online\b|-deep-research|(^|[/.-])sonar\b|(^|/)compound(-beta)?(-mini)?$", re.IGNORECASE
)


def _call(body: dict[str, Any], messages: list[ChatMessage]) -> Call:
    if any(body.get(name) is not None for name in SEARCH_FIELDS) or SEARCHES.search(str(body["model"])):
        raise CantPassOn("it uses its provider's web search")
    if (body.get("n") or 1) != 1:
        raise CantPassOn("it asks for several answers at once")
    for name in ("previous_response_id", "conversation", "prompt", "container", "mcp_servers", "plugins"):
        if body.get(name):
            raise CantPassOn(f"it uses {name}, which only its provider has")
    if body.get("background"):
        raise CantPassOn("it asks for answers to fetch later")
    call = Call(str(body["model"]), messages)
    for name, value in body.items():
        if name not in READ | SAYS_NOTHING and value not in (None, [], {}) and value != DEFAULTS.get(name):
            _changed(call, NAMES.get(name, name.replace("_", " ")))
    return call


def _changed(call: Call, what: str) -> None:
    if what not in call.changed:
        call.changed.append(what)


def _tool(call: Call, name: str, description: str | None, schema: dict[str, Any] | None, strict: Any = None) -> None:
    if strict:
        _changed(call, "strict tool calls")
    # Without additionalProperties, which Inspect would otherwise add as false.
    parameters = {"additionalProperties": None, **_plain_schema(call, schema or {}), "type": "object"}
    call.tools.append(
        ToolInfo(name=name, description=description or "", parameters=ToolParams.model_validate(parameters))
    )


def _schema(call: Call, name: str, schema: dict[str, Any], description: str | None = None, strict: Any = None) -> None:
    call.schema = ResponseSchema(
        name=name,
        json_schema=JSONSchema.model_validate(_plain_schema(call, schema)),
        description=description,
        strict=strict,
    )


def _plain_schema(call: Call, schema: dict[str, Any]) -> dict[str, Any]:
    """A schema in the words that Inspect passes on. It leaves the rest out, `$ref` too, which Pydantic writes for any
    model inside another and without which the model isn't told what goes there."""
    kept = {*JSONSchema.model_fields, "title", "$schema", "$id", "$comment", "deprecated", "readOnly", "writeOnly"}

    def plain(node: Any, inside: tuple[str, ...]) -> Any:
        if not isinstance(node, dict):
            return node
        node = {k: v for k, v in node.items() if v is not None or k in ("default", "const")}
        ref = node.pop("$ref", None)
        if ref is not None:
            if ref in inside:
                # One that holds itself, which can only be told so deep.
                _changed(call, "part of a schema")
                return {k: v for k, v in node.items() if k == "description"}
            found: Any = schema
            for part in str(ref).removeprefix("#/").split("/"):
                found = found[part.replace("~1", "/").replace("~0", "~")]
            return plain({**found, **node}, (*inside, ref))
        node.pop("$defs", None)
        node.pop("definitions", None)
        if len(node.get("allOf") or []) == 1:
            [only] = node.pop("allOf")
            return plain({**only, **node}, inside)
        if "const" in node:
            node["enum"] = [node.pop("const")]
        if "oneOf" in node and "anyOf" not in node:
            _changed(call, "part of a schema")
            node["anyOf"] = node.pop("oneOf")
            node.pop("discriminator", None)
        for name in [name for name in node if name not in kept]:
            _changed(call, "part of a schema")
            del node[name]
        for name in ("items", "additionalProperties"):
            if name in node:
                node[name] = plain(node[name], inside)
        if node.get("properties"):
            node["properties"] = {name: plain(value, inside) for name, value in node["properties"].items()}
        if node.get("anyOf"):
            node["anyOf"] = [plain(value, inside) for value in node["anyOf"]]
        return node

    return plain(schema, ())


def _choice(value: Any) -> ToolChoice | None:
    if value is None or value in ("auto", "none"):
        return value
    if value == "required":
        return "any"
    name = (value.get("function") or value).get("name") if value.get("type") == "function" else None
    if name is None:
        raise CantPassOn("it limits which tools can be used, in a way only its provider has")
    return ToolFunction(name=name)


def _own_tool(kind: Any) -> CantPassOn:
    return CantPassOn(f"it uses {kind}, a tool its provider runs")


# OpenAI's Chat Completions.


async def _read_chat(body: dict[str, Any]) -> Call:
    # Without what is null, which the library's own messages have for all that isn't there, and Inspect can't read.
    messages = [{k: v for k, v in message.items() if v is not None or k == "content"} for message in body["messages"]]
    call = _call(body, await messages_from_openai(cast(Any, messages)))
    for tool in body.get("tools") or []:
        if tool.get("type") != "function":
            raise _own_tool(tool.get("type"))
        function = tool["function"]
        _tool(call, function["name"], function.get("description"), function.get("parameters"), function.get("strict"))
    call.tool_choice = _choice(body.get("tool_choice"))
    call.parallel_tool_calls = body.get("parallel_tool_calls")
    call.stop = _stop(body.get("stop"))
    _read_format(call, body.get("response_format"), "json_schema")
    return call


def _stop(value: str | list[str] | None) -> list[str] | None:
    return [value] if isinstance(value, str) else value or None


def _read_format(call: Call, wanted: dict[str, Any] | None, inside: str | None) -> None:
    kind = (wanted or {}).get("type")
    if wanted and kind == "json_schema":
        said = wanted[inside] if inside else wanted
        _schema(call, said.get("name") or "answer", said["schema"], said.get("description"), said.get("strict"))
    elif kind not in (None, "text"):
        _changed(call, "JSON mode" if kind == "json_object" else "answer format")


def _write_chat(body: dict[str, Any], output: ModelOutput, now: int) -> tuple[str, str]:
    message = output.choices[0].message
    calls = [
        {"id": c.id, "type": "function", "function": {"name": c.function, "arguments": json.dumps(c.arguments)}}
        for c in message.tool_calls or []
    ]
    said = {"role": "assistant", "content": message.text or (None if calls else ""), "refusal": None}
    reasons = {"max_tokens": "length", "model_length": "length", "content_filter": "content_filter"}
    finish = reasons.get(output.stop_reason, "tool_calls" if calls else "stop")
    about = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": now, "model": body["model"]}
    usage = _openai_usage(output.usage, "prompt", "completion")
    if not body.get("stream"):
        choice = {"index": 0, "message": said | ({"tool_calls": calls} if calls else {}), "finish_reason": finish}
        whole = {**about, "object": "chat.completion", "choices": [{**choice, "logprobs": None}]}
        return _whole(whole | ({"usage": usage} if usage else {}))
    about["object"] = "chat.completion.chunk"
    delta = said | ({"tool_calls": [{"index": n, **c} for n, c in enumerate(calls)]} if calls else {})
    chunks: list[dict[str, Any]] = [
        {**about, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
        {**about, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
    ]
    if usage and (body.get("stream_options") or {}).get("include_usage"):
        chunks.append({**about, "choices": [], "usage": usage})
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n", STREAM


STREAM = "text/event-stream"


def _whole(said: dict[str, Any]) -> tuple[str, str]:
    return json.dumps(said), "application/json"


def _openai_usage(usage: ModelUsage | None, asked: str, answered: str) -> dict[str, Any] | None:
    if usage is None:
        return None
    read, written = usage.input_tokens_cache_read or 0, usage.input_tokens_cache_write or 0
    total_in = usage.input_tokens + read + written
    return {
        f"{asked}_tokens": total_in,
        f"{answered}_tokens": usage.output_tokens,
        "total_tokens": total_in + usage.output_tokens,
        f"{asked}_tokens_details": {"cached_tokens": read, "cache_write_tokens": written},
        f"{answered}_tokens_details": {"reasoning_tokens": usage.reasoning_tokens or 0},
    }


# OpenAI's Responses.


async def _read_responses(body: dict[str, Any]) -> Call:
    asked = body.get("input") or []
    messages = (
        [ChatMessageUser(content=asked)] if isinstance(asked, str) else await messages_from_openai_responses(asked)
    )
    if body.get("instructions"):
        messages.insert(0, ChatMessageSystem(content=body["instructions"]))
    call = _call(body, messages)
    for tool in body.get("tools") or []:
        if tool.get("type") != "function":
            raise _own_tool(tool.get("type"))
        _tool(call, tool["name"], tool.get("description"), tool.get("parameters"), tool.get("strict"))
    call.tool_choice = _choice(body.get("tool_choice"))
    call.parallel_tool_calls = body.get("parallel_tool_calls")
    text = body.get("text") or {}
    _read_format(call, text.get("format"), None)
    if text.get("verbosity"):
        _changed(call, "verbosity")
    return call


def _write_responses(body: dict[str, Any], output: ModelOutput, now: int) -> tuple[str, str]:
    message = output.choices[0].message
    items: list[dict[str, Any]] = []
    if message.text or not message.tool_calls:
        part = {"type": "output_text", "text": message.text, "annotations": [], "logprobs": []}
        items.append({"type": "message", "id": f"msg_{uuid.uuid4().hex}", "role": "assistant", "content": [part]})
    for c in message.tool_calls or []:
        about = {"type": "function_call", "id": f"fc_{uuid.uuid4().hex}", "call_id": c.id}
        items.append({**about, "name": c.function, "arguments": json.dumps(c.arguments)})
    items = [{**item, "status": "completed"} for item in items]
    why = {"max_tokens": "max_output_tokens", "model_length": "max_output_tokens", "content_filter": "content_filter"}
    cut = why.get(output.stop_reason)
    whole = {
        "id": f"resp_{uuid.uuid4().hex}",
        "object": "response",
        "created_at": now,
        "model": body["model"],
        "status": "incomplete" if cut else "completed",
        "incomplete_details": {"reason": cut} if cut else None,
        "error": None,
        "instructions": body.get("instructions"),
        "metadata": body.get("metadata") or {},
        "output": items,
        "parallel_tool_calls": body.get("parallel_tool_calls") is not False,
        "tool_choice": body.get("tool_choice") or "auto",
        "tools": body.get("tools") or [],
        "usage": _openai_usage(output.usage, "input", "output"),
    }
    if not body.get("stream"):
        return _whole(whole)
    events: list[dict[str, Any]] = []
    started = {**whole, "status": "in_progress", "incomplete_details": None, "output": [], "usage": None}
    events += [{"type": f"response.{said}", "response": started} for said in ("created", "in_progress")]
    for n, item in enumerate(items):
        at = {"output_index": n, "item_id": item["id"]}
        opened = {**item, "status": "in_progress"}
        if item["type"] == "message":
            [part] = item["content"]
            at["content_index"] = 0
            events += [
                {"type": "response.output_item.added", "output_index": n, "item": {**opened, "content": []}},
                {"type": "response.content_part.added", **at, "part": {**part, "text": ""}},
                {"type": "response.output_text.delta", **at, "delta": part["text"], "logprobs": []},
                {"type": "response.output_text.done", **at, "text": part["text"], "logprobs": []},
                {"type": "response.content_part.done", **at, "part": part},
            ]
        else:
            said = item["arguments"]
            done = {"type": "response.function_call_arguments.done", **at, "name": item["name"], "arguments": said}
            events += [
                {"type": "response.output_item.added", "output_index": n, "item": {**opened, "arguments": ""}},
                {"type": "response.function_call_arguments.delta", **at, "delta": said},
                done,
            ]
        events.append({"type": "response.output_item.done", "output_index": n, "item": item})
    events.append({"type": "response.incomplete" if cut else "response.completed", "response": whole})
    return _events([{**event, "sequence_number": n} for n, event in enumerate(events)])


def _events(events: list[dict[str, Any]]) -> tuple[str, str]:
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events), STREAM


# Anthropic's Messages.


async def _read_anthropic(body: dict[str, Any]) -> Call:
    system = body.get("system") or ""
    if not isinstance(system, str):
        system = "\n\n".join(part["text"] for part in system)
    call = _call(body, await messages_from_anthropic(body["messages"], system or None))
    for tool in body.get("tools") or []:
        if tool.get("type") not in (None, "custom"):
            raise _own_tool(tool.get("name") or tool.get("type"))
        _tool(call, tool["name"], tool.get("description"), tool.get("input_schema"), tool.get("strict"))
    choice = body.get("tool_choice") or {}
    kind = choice.get("type")
    call.tool_choice = ToolFunction(name=choice["name"]) if kind == "tool" else cast(ToolChoice | None, kind)
    if choice.get("disable_parallel_tool_use"):
        call.parallel_tool_calls = False
    call.stop = _stop(body.get("stop_sequences"))
    config = body.get("output_config") or {}
    _read_format(call, config.get("format") or body.get("output_format"), None)
    if config.get("effort"):
        _changed(call, "reasoning effort")
    return call


def _write_anthropic(body: dict[str, Any], output: ModelOutput, _now: int) -> tuple[str, str]:
    message = output.choices[0].message
    calls = message.tool_calls or []
    content: list[dict[str, Any]] = [{"type": "text", "text": message.text}] if message.text else []
    content += [{"type": "tool_use", "id": c.id, "name": c.function, "input": c.arguments} for c in calls]
    reasons = {"max_tokens": "max_tokens", "model_length": "model_context_window_exceeded", "content_filter": "refusal"}
    usage = output.usage or ModelUsage()
    counted = {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_input_tokens": usage.input_tokens_cache_read or 0,
        "cache_creation_input_tokens": usage.input_tokens_cache_write or 0,
    }
    ended = {
        "stop_reason": reasons.get(output.stop_reason, "tool_use" if calls else "end_turn"),
        "stop_sequence": None,
    }
    about = {"id": f"msg_{uuid.uuid4().hex}", "type": "message", "role": "assistant", "model": body["model"]}
    if not body.get("stream"):
        return _whole({**about, "content": content, **ended, "usage": counted})
    started = {**about, "content": [], "stop_reason": None, "stop_sequence": None, "usage": counted}
    events: list[dict[str, Any]] = [{"type": "message_start", "message": started}]
    for n, block in enumerate(content):
        if block["type"] == "text":
            opened, delta = {**block, "text": ""}, {"type": "text_delta", "text": block["text"]}
        else:
            opened = {**block, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        events += [
            {"type": "content_block_start", "index": n, "content_block": opened},
            {"type": "content_block_delta", "index": n, "delta": delta},
            {"type": "content_block_stop", "index": n},
        ]
    events.append({"type": "message_delta", "delta": ended, "usage": counted})
    return _events([*events, {"type": "message_stop"}])


DIALECTS = {
    "/v1/chat/completions": Dialect(_read_chat, _write_chat),
    "/v1/responses": Dialect(_read_responses, _write_responses),
    "/v1/messages": Dialect(_read_anthropic, _write_anthropic),
}
"""By where each is asked for."""
