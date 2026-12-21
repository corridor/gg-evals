"""Runs the user's own Claude Code or Codex through gg-login, and offers them to Inspect as models.

https://github.com/corridor/gg-login
"""

import base64
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import anyio
import httpx
from inspect_ai.model import ChatMessage, GenerateConfig, ModelAPI, ModelOutput, ModelUsage, modelapi
from inspect_ai.tool import ToolChoice, ToolInfo

# Straight from gg-login's repository until gg-login is on npm; then it becomes `npx gg-login`.
START = "npx -y github:corridor/gg-login"
HEADERS = {"x-gg-login-client": "gg-eval"}
RUN_TIMEOUT_S = 600
BUSY_WAIT_S = 2.0
CLIS = {"claude": "Claude Code", "codex": "Codex"}

# Where a task keeps what a Claude Code agent did on the way to its answer, in its store, which Inspect writes to the
# log: {"steps": [...], "cut": bool, "cost_usd": float | None, "usage": dict | None}. Each step is an assistant's
# message, {"role": "assistant", "text", "tool_calls": [{"name", "arguments"}]}, with its calls' arguments as JSON, or a
# tool's result, {"role": "tool", "tool", "text", "error": bool}.
AGENT_STEPS = "gg-eval:agent-steps"
MOST_STEPS = 500
MOST_STEP_TEXT = 20_000
PATH_ENDS = frozenset(" \t\r\n\"'`<>|()[]{},;=")
"""Characters of a step's text that are kept, as `show` shows them. One more is kept of a longer text, so that `show`
can tell that it was cut."""


class GgLoginError(Exception):
    pass


@dataclass
class Answer:
    text: str
    usage: ModelUsage | None = None
    """The tokens it took, when the agent reports them."""


def _url() -> str:
    return f"http://127.0.0.1:{os.environ.get('GG_LOGIN_PORT', '5180')}"


def cli_for(model: str) -> str:
    return "codex" if model.startswith("gpt-") else "claude"


def connected() -> list[str]:
    """The CLIs gg-login has found. Raises when it isn't running."""
    try:
        health = httpx.get(f"{_url()}/health", headers=HEADERS, timeout=5, trust_env=False).json()
    except (httpx.HTTPError, ValueError):
        health = None
    if not isinstance(health, dict) or health.get("name") != "gg-login":
        raise GgLoginError(f"gg-login isn't running. Start it in another terminal and leave it open:\n\n  {START}")
    return [cli for cli in CLIS if health.get("clis", {}).get(cli, {}).get("found")]


def check(cli: str) -> None:
    if cli not in connected():
        raise GgLoginError(f"gg-login can't find {CLIS[cli]}. Install it, sign in, then restart gg-login.")


async def ask(
    prompt: str,
    *,
    cli: str,
    model: str,
    files: dict[str, bytes] | None = None,
    web: bool = False,
    keep_steps: Callable[[dict], None] | None = None,
) -> Answer:
    """The CLI's answer. With `keep_steps`, what Claude Code did on the way to it is given to that as it comes, in the
    form of AGENT_STEPS, so that a run that fails part-way still has what it did."""
    workspace = f"gg-eval-{uuid.uuid4()}"
    spec = {
        "workspace": workspace,
        "cli": cli,
        "model": model,
        "prompt": prompt,
        "files": {path: base64.b64encode(data).decode() for path, data in (files or {}).items()},
        "web": web,
        "timeout_s": RUN_TIMEOUT_S,
    }
    # gg-login stops the run itself when its time is up. Silence for longer than that means gg-login is stuck.
    timeout = httpx.Timeout(10, read=RUN_TIMEOUT_S + 30)
    async with httpx.AsyncClient(base_url=_url(), headers=HEADERS, timeout=timeout, trust_env=False) as client:
        while True:
            async with client.stream("POST", "/run", json=spec) as response:
                # It runs four at a time, shared with every other app that uses it.
                if response.status_code != 429:
                    steps = _Steps(workspace, keep_steps) if keep_steps and cli == "claude" else None
                    return await _read(response, cli, steps)
            await anyio.sleep(BUSY_WAIT_S)


async def _read(response: httpx.Response, cli: str, steps: "_Steps | None" = None) -> Answer:
    if response.status_code != 200:
        raise GgLoginError(f"gg-login answered {response.status_code}")
    lines: list[dict] = []
    async for raw in response.aiter_lines():
        if not raw.strip():
            continue
        message = json.loads(raw)
        if message["type"] == "line":
            lines.append(_decode(message["line"]))
            if steps is not None:
                steps.add(lines[-1])
        elif message["type"] == "exit":
            if message["error"]:
                raise GgLoginError(f"{CLIS[cli]}: {message.get('message') or message['error']}")
            answer = _claude_answer(lines) if cli == "claude" else _codex_answer(lines)
            if answer is None:
                raise GgLoginError(f"{CLIS[cli]} finished without an answer")
            return answer
    raise GgLoginError("Lost contact with gg-login")


def _claude_answer(lines: list[dict]) -> Answer | None:
    result = next((x for x in reversed(lines) if x.get("type") == "result"), {})
    if result.get("is_error") or not isinstance(result.get("result"), str):
        return None
    reported = result.get("usage") or {}
    sent, received = reported.get("input_tokens", 0), reported.get("output_tokens", 0)
    read, written = reported.get("cache_read_input_tokens", 0), reported.get("cache_creation_input_tokens", 0)
    usage = ModelUsage(
        input_tokens=sent,
        output_tokens=received,
        total_tokens=sent + received + read + written,
        input_tokens_cache_read=read,
        input_tokens_cache_write=written,
    )
    return Answer(result["result"], usage)


def _codex_answer(lines: list[dict]) -> Answer | None:
    items = [x["item"] for x in lines if x.get("type") == "item.completed"]
    messages = [x["text"] for x in items if x.get("type") == "agent_message"]
    if not messages:
        return None
    reported = next((x["usage"] for x in reversed(lines) if x.get("type") == "turn.completed"), {})
    sent, received = reported.get("input_tokens", 0), reported.get("output_tokens", 0)
    read = reported.get("cached_input_tokens", 0)
    # Unlike Claude Code's, the input count already includes the cached tokens.
    usage = ModelUsage(
        input_tokens=sent - read, output_tokens=received, total_tokens=sent + received, input_tokens_cache_read=read
    )
    # Codex can send several messages in a turn. The last is its answer.
    return Answer(messages[-1], usage)


def _decode(line: str) -> dict:
    try:
        data = json.loads(line)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@modelapi(name="gg-login")
class GgLoginModel(ModelAPI):
    """The models an eval needs for itself, such as a grader, on the user's own Claude or ChatGPT plan.

    Claude Code and Codex add their own system prompts, and can't be given an eval's tools or sampling settings.
    """

    async def generate(
        self, input: list[ChatMessage], tools: list[ToolInfo], tool_choice: ToolChoice, config: GenerateConfig
    ) -> ModelOutput:
        if tools:
            raise GgLoginError("A model used through gg-login can't be given tools")
        if len(input) != 1 or input[0].role != "user":
            raise GgLoginError("A model used through gg-login takes a single user message")
        answer = await ask(input[0].text, cli=cli_for(self.model_name), model=self.model_name)
        output = ModelOutput.from_content(model=self.model_name, content=answer.text)
        output.usage = answer.usage
        return output


@dataclass
class _Steps:
    """What Claude Code did, read from the lines of its stream-json output as they come. Only what the stream's
    messages say is kept: never its first line, which says how the CLI was set up and where it ran."""

    workspace: str
    keep: Callable[[dict], None]
    record: dict = field(default_factory=lambda: {"steps": [], "cut": False, "cost_usd": None, "usage": None})
    tools: dict[str, str] = field(default_factory=dict)
    """The name of each tool call, by its id, for its result."""
    folder: str | None = None

    def add(self, line: dict) -> None:
        message = line.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        kind = line.get("type")
        if kind == "system" and line.get("subtype") == "init" and isinstance(line.get("cwd"), str):
            self.folder = line["cwd"]
            return
        if kind == "assistant" and isinstance(content, list):
            self._assistant(content)
        elif kind == "user" and isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self._step(
                        {
                            "role": "tool",
                            "tool": self.tools.get(str(block.get("tool_use_id")), "?"),
                            "text": self._text(_said(block.get("content"))),
                            "error": block.get("is_error") is True,
                        }
                    )
        elif kind == "result":
            cost = line.get("total_cost_usd")
            usage = line.get("usage")
            self.record["cost_usd"] = cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
            if isinstance(usage, dict):
                self.record["usage"] = {
                    k: v for k, v in usage.items() if isinstance(v, int) and not isinstance(v, bool) and len(k) <= 40
                }
            self.keep(self.record)

    def _assistant(self, content: list) -> None:
        texts, calls = [], []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(block["text"])
            elif block.get("type") == "tool_use":
                name = str(block.get("name"))
                self.tools[str(block.get("id"))] = name
                arguments = json.dumps(block.get("input"), ensure_ascii=False)
                calls.append({"name": self._text(name), "arguments": self._text(arguments)})
            # Its thinking isn't kept, as show names a model's reasoning rather than showing it.
        if texts or calls:
            self._step(
                {"role": "assistant", "text": self._text("\n\n".join(texts)) if texts else None, "tool_calls": calls}
            )

    def _step(self, step: dict) -> None:
        if len(self.record["steps"]) >= MOST_STEPS:
            self.record["cut"] = True
        else:
            self.record["steps"].append(step)
        self.keep(self.record)

    def _text(self, text: str) -> str:
        """Without the folder it ran in, which gg-login names after the run, and cut."""
        # Twice what is kept is enough to find what is kept in, and the time taken grows with the text.
        text = text[: 2 * MOST_STEP_TEXT]
        if self.folder:
            text = text.replace(self.folder, ".")
        return _without(text, self.workspace)[: MOST_STEP_TEXT + 1]


def _without(text: str, name: str) -> str:
    """The text with each path to the folder `name`, as a path or in JSON, written as `.`."""
    out, at = [], 0
    while (found := text.find(name, at)) != -1:
        start = found
        # Back to where the path starts.
        while start > at and text[start - 1] not in PATH_ENDS:
            start -= 1
        out.append(text[at:start] + ".")
        at = found + len(name)
    out.append(text[at:])
    return "".join(out)


def _said(content: object) -> str:
    """A tool result's content: its text, and what else it holds named."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif isinstance(block, dict):
            parts.append(f"[{str(block.get('type'))[:40]}]")
    return "\n\n".join(parts)
