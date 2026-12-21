"""Runs the user's own Claude Code or Codex through gg-login, and offers them to Inspect as models.

https://github.com/corridor/gg-login
"""

import base64
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import anyio
import httpx
from inspect_ai.model import ChatMessage, GenerateConfig, ModelAPI, ModelOutput, ModelUsage, modelapi
from inspect_ai.tool import ToolChoice, ToolInfo

from gg_eval.agent_steps import Paths, Steps, count, folder_of

# Straight from gg-login's repository until gg-login is on npm; then it becomes `npx gg-login`.
START = "npx -y github:corridor/gg-login"
HEADERS = {"x-gg-login-client": "gg-eval"}
RUN_TIMEOUT_S = 600
BUSY_WAIT_S = 2.0
CLIS = {"claude": "Claude Code", "codex": "Codex"}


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
    form of agent_steps.AGENT_STEPS, so that a run that fails part-way still has what it did."""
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
                    steps = Steps(keep_steps) if keep_steps and cli == "claude" else None
                    return await _read(response, cli, steps)
            await anyio.sleep(BUSY_WAIT_S)


async def _read(response: httpx.Response, cli: str, steps: Steps | None = None) -> Answer:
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
                said = Paths(folder_of(lines))(str(message.get("message") or message["error"]))
                raise GgLoginError(f"{CLIS[cli]}: {said}")
            answer = _claude_answer(lines) if cli == "claude" else _codex_answer(lines)
            if answer is None:
                raise GgLoginError(f"{CLIS[cli]} finished without an answer")
            return answer
    raise GgLoginError("Lost contact with gg-login")


def _claude_answer(lines: list[dict]) -> Answer | None:
    result = next((x for x in reversed(lines) if x.get("type") == "result"), {})
    if result.get("is_error") or not isinstance(result.get("result"), str):
        return None
    counts = _counts(
        result.get("usage"), ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )
    usage = None
    if counts is not None:
        sent, received, read, written = counts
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
    reported = next((x.get("usage") for x in reversed(lines) if x.get("type") == "turn.completed"), {})
    counts = _counts(reported, ("input_tokens", "output_tokens", "cached_input_tokens"))
    usage = None
    # Unlike Claude Code's, the input count already includes the cached tokens.
    if counts is not None and counts[2] <= counts[0]:
        sent, received, read = counts
        usage = ModelUsage(
            input_tokens=sent - read, output_tokens=received, total_tokens=sent + received, input_tokens_cache_read=read
        )
    # Codex can send several messages in a turn. The last is its answer.
    return Answer(messages[-1], usage)


def _counts(reported: object, keys: tuple[str, ...]) -> list[int] | None:
    """The counts of tokens the CLI reported, a missing one as 0, or None if any of them can't be a count."""
    if reported is None:
        reported = {}
    if not isinstance(reported, dict):
        return None
    counts = [count(reported.get(key, 0)) for key in keys]
    return None if None in counts else [n for n in counts if n is not None]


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
