"""The calls of an agent on another model, read and answered as the libraries that make them have them."""

import anyio
import pytest
from anthropic.types import Message, RawMessageStreamEvent
from inspect_ai.model import (
    ChatMessageAssistant,
    ChatMessageTool,
    Model,
    ModelOutput,
    ModelUsage,
    StopReason,
    get_model,
)
from inspect_ai.tool import ToolCall
from openai.types.chat import ChatCompletion, ChatCompletionChunk, ChatCompletionMessage
from openai.types.responses import (
    Response,
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseReasoningItem,
    ResponseStreamEvent,
)
from pydantic import TypeAdapter

from gg_eval.agents import Launch
from gg_eval.first_tasks import FirstTasks
from gg_eval.model_calls import DIALECTS, STREAM, CantPassOn
from gg_eval.other_model import OtherModel, Serving

CHAT, RESPONSES, MESSAGES = DIALECTS
Q = {"role": "user", "content": "Q"}
CALL = {"id": "c", "type": "function", "function": {"name": "go", "arguments": "{}"}}
NOTHING = dict.fromkeys(("name", "tool_calls", "refusal", "audio", "annotations", "function_call"))


def read(dialect: str, body: dict):
    return anyio.run(DIALECTS[dialect].read, {"model": "m"} | body)


def said(call) -> list[tuple[str, str, int]]:
    return [(m.role, m.text, len(getattr(m, "tool_calls", None) or [])) for m in call.messages]


@pytest.mark.parametrize(
    ("message", "as_read"),
    [
        ({"content": "A"}, ("assistant", "A", 0)),
        ({"content": "A", "annotations": []}, ("assistant", "A", 0)),
        ({"content": "A", "tool_calls": [CALL]}, ("assistant", "A", 1)),
        ({"content": None, "tool_calls": [CALL]}, ("assistant", "", 1)),
        ({"content": None, "refusal": "No"}, ("assistant", "No", 0)),
    ],
)
def test_a_message_can_be_sent_back_as_openais_library_dumps_it(message, as_read):
    dumped = ChatCompletionMessage.model_validate({"role": "assistant"} | message).model_dump()
    after = [{"role": "tool", "tool_call_id": "c", "content": "r", **NOTHING}] if as_read[2] else []
    call = read(CHAT, {"messages": [Q | NOTHING, dumped, *after, {"role": "system", "content": "S"} | NOTHING]})
    assert said(call) == [("user", "Q", 0), as_read, *([("tool", "r", 0)] if after else []), ("system", "S", 0)]
    assert call.changed == []


def test_an_item_can_be_sent_back_as_openais_library_dumps_it():
    of = {"id": "m", "type": "message", "role": "assistant", "status": "completed"}
    parts = [{"type": "output_text", "text": "A", "annotations": []}, {"type": "refusal", "refusal": "No"}]
    called = {"type": "function_call", "call_id": "c", "name": "go", "arguments": "{}"}
    dumped = [
        *(ResponseOutputMessage.model_validate({**of, "content": [part]}).model_dump() for part in parts),
        ResponseReasoningItem.model_validate({"id": "r", "type": "reasoning", "summary": []}).model_dump(),
        ResponseFunctionToolCall.model_validate(called).model_dump(),
    ]
    result = {"type": "function_call_output", "call_id": "c", "output": "r", "id": None, "status": None}
    call = read(RESPONSES, {"input": [Q, *dumped, result], "tools": None, "text": None, "conversation": None})
    assert "".join(m.text for m in call.messages).replace("\n", "") == "QANor" and call.changed == []
    assert [len(m.tool_calls) for m in call.messages if isinstance(m, ChatMessageAssistant) and m.tool_calls] == [1]


def test_a_message_can_be_sent_back_as_anthropics_library_dumps_it():
    content = [{"type": "text", "text": "A"}, {"type": "tool_use", "id": "c", "name": "go", "input": {"x": None}}]
    of = {"id": "m", "type": "message", "role": "assistant", "model": "m", "stop_reason": "tool_use"}
    usage = {"input_tokens": 1, "output_tokens": 1}
    dumped = Message.model_validate({**of, "content": content, "stop_sequence": None, "usage": usage}).model_dump()
    result = {"type": "tool_result", "tool_use_id": "c", "content": "r", "is_error": None, "cache_control": None}
    schema = {"type": "object", "properties": None, "required": None}
    tool = {"name": "go", "description": None, "input_schema": schema, "cache_control": None}
    messages = [Q, {"role": "assistant", "content": dumped["content"]}, {"role": "user", "content": [result]}]
    call = read(MESSAGES, {"messages": messages, "tools": [tool], "system": None, "tool_choice": None})
    [asked, made, back] = call.messages
    assert isinstance(made, ChatMessageAssistant) and isinstance(back, ChatMessageTool) and asked.text == "Q"
    assert (made.text, back.text, call.changed) == ("A", "r", [])
    assert [c.arguments for c in made.tool_calls or []] == [{"x": None}]


@pytest.mark.parametrize(
    "model",
    [
        *("sonar", "sonar-pro", "perplexity/sonar-pro", "openrouter/perplexity/sonar-reasoning-pro:nitro"),
        *("perplexity/llama-3.1-sonar-small-128k-online", "openai/gpt-4o:online", "openai/gpt-4o-mini-search-preview"),
        *("gpt-5-search-api", "openai/o4-mini-deep-research", "groq/compound-mini"),
    ],
)
def test_a_model_that_searches_is_known_by_its_name(model):
    with pytest.raises(CantPassOn, match="web search"):
        read(CHAT, {"model": model, "messages": [Q]})


@pytest.mark.parametrize("model", ["perplexity/r1-1776", "openai/gpt-4.1", "someone/resonar-7b", "research-7b"])
def test_nor_is_any_other_taken_for_one(model):
    assert read(CHAT, {"model": model, "messages": [Q]}).model == model


@pytest.mark.parametrize(("model", "changed"), [("openai/gpt-5", ["stop sequences"]), ("openai-api/my-box/llama", [])])
def test_so_is_one_that_inspect_leaves_out_for_the_model(monkeypatch, tmp_path, model, changed):
    monkeypatch.setenv("OPENAI_API_KEY", "made-up-key-0123456789")
    monkeypatch.setenv("MY_BOX_API_KEY", "made-up-key-0123456789")
    monkeypatch.setenv("MY_BOX_BASE_URL", "http://127.0.0.1:9/v1")
    asked = []

    async def generate(self, input, tools, tool_choice, config):
        asked.append(config.stop_seqs)
        return ModelOutput.from_content("m", "A")

    monkeypatch.setattr(Model, "generate", generate)
    task = Serving(OtherModel(model, "bot", FirstTasks("bot")), Launch(["bot"], tmp_path, None))
    anyio.run(task._ask, get_model(model, memoize=False), read(CHAT, {"messages": [Q], "stop": "END"}))
    assert asked == [["END"]] and [*task.changed] == changed


def test_each_setting_that_isnt_passed_on_is_listed():
    settings = ("temperature", "top_p", "seed", "frequency_penalty", "presence_penalty", "logit_bias")
    call = read(CHAT, {"messages": [Q], **dict.fromkeys(settings, 0)})
    assert call.changed == [name.replace("_", " ") for name in settings]


USAGE = ModelUsage(
    input_tokens=1, output_tokens=2, total_tokens=3, input_tokens_cache_read=4, input_tokens_cache_write=5
)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("usage", [USAGE, None])
@pytest.mark.parametrize("ending", ["stop", "max_tokens", "content_filter"])
@pytest.mark.parametrize(("text", "tools"), [("A", 0), ("A", 2), ("", 1), ("", 0)])
@pytest.mark.parametrize("dialect", DIALECTS)
def test_each_reply_is_one_that_its_library_takes(dialect, text, tools, ending: StopReason, usage, stream):
    """The libraries don't check a reply by themselves, so an agent would fail later, where it uses what is missing."""
    output = ModelOutput.from_content("m", text, ending)
    calls = [ToolCall(id=f"c{n}", function="go", arguments={"n": n}) for n in range(tools)]
    output.choices[0].message.tool_calls, output.usage = calls, usage
    body = {"model": "m", "stream": stream, "stream_options": {"include_usage": True}}
    written, kind = DIALECTS[dialect].write(body, output, 1)
    whole = {CHAT: ChatCompletion, RESPONSES: Response, MESSAGES: Message}
    event = {CHAT: ChatCompletionChunk, RESPONSES: ResponseStreamEvent, MESSAGES: RawMessageStreamEvent}
    if not stream:
        assert kind == "application/json"
        TypeAdapter(whole[dialect]).validate_json(written, strict=True)
        return
    assert kind == STREAM
    lines = [line.removeprefix("data: ") for line in written.splitlines() if line.startswith("data: ")]
    for line in lines[:-1] if dialect == CHAT else lines:
        TypeAdapter(event[dialect]).validate_json(line, strict=True)
