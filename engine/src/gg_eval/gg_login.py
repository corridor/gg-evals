"""Runs the user's own Claude Code through gg-login, and offers it to Inspect as a model.

https://github.com/corridor/gg-login
"""

import base64
import json
import os
import uuid
from dataclasses import dataclass

import anyio
import httpx
from inspect_ai.model import ChatMessage, GenerateConfig, ModelAPI, ModelOutput, ModelUsage, modelapi
from inspect_ai.tool import ToolChoice, ToolInfo

START = "curl -fsSL https://ggskills.genguardx.ai/gg-login.mjs | node --input-type=module -"
HEADERS = {"x-gg-login-client": "gg-eval"}
RUN_TIMEOUT_S = 600
BUSY_WAIT_S = 2.0


class GgLoginError(Exception):
    pass


@dataclass
class Answer:
    text: str
    usage: ModelUsage | None = None
    """The tokens it took, when the agent reports them."""


def _url() -> str:
    return f"http://127.0.0.1:{os.environ.get('GG_LOGIN_PORT', '5180')}"


def check() -> None:
    """Raises unless gg-login is running and has found Claude Code."""
    try:
        health = httpx.get(f"{_url()}/health", headers=HEADERS, timeout=5, trust_env=False).json()
    except (httpx.HTTPError, ValueError):
        health = None
    if not isinstance(health, dict) or health.get("name") != "gg-login":
        raise GgLoginError(f"gg-login isn't running. Start it in another terminal and leave it open:\n\n  {START}")
    if not health.get("clis", {}).get("claude", {}).get("found"):
        raise GgLoginError("gg-login can't find Claude Code. Install it, sign in, then restart gg-login.")


async def run_claude(prompt: str, *, model: str, files: dict[str, bytes] | None = None, web: bool = False) -> Answer:
    spec = {
        "workspace": f"gg-eval-{uuid.uuid4()}",
        "cli": "claude",
        "model": model,
        "prompt": prompt,
        "files": {path: base64.b64encode(data).decode() for path, data in (files or {}).items()},
        "web": web,
        "timeout_s": RUN_TIMEOUT_S,
    }
    # gg-login stops the run itself when its time is up, so reading has no limit of its own.
    timeout = httpx.Timeout(10, read=None)
    async with httpx.AsyncClient(base_url=_url(), headers=HEADERS, timeout=timeout, trust_env=False) as client:
        while True:
            async with client.stream("POST", "/run", json=spec) as response:
                # It runs four at a time, shared with every other app that uses it.
                if response.status_code != 429:
                    return await _read(response)
            await anyio.sleep(BUSY_WAIT_S)


async def _read(response: httpx.Response) -> Answer:
    if response.status_code != 200:
        raise GgLoginError(f"gg-login answered {response.status_code}")
    result: dict = {}
    async for raw in response.aiter_lines():
        if not raw.strip():
            continue
        message = json.loads(raw)
        if message["type"] == "line":
            line = _decode(message["line"])
            if line.get("type") == "result":
                result = line
        elif message["type"] == "exit":
            if message["error"]:
                raise GgLoginError(f"Claude Code: {message.get('message') or message['error']}")
            if result.get("is_error") or not isinstance(result.get("result"), str):
                raise GgLoginError("Claude Code finished without an answer")
            return Answer(result["result"], _usage(result.get("usage") or {}))
    raise GgLoginError("Lost contact with gg-login")


def _usage(reported: dict) -> ModelUsage:
    sent, received = reported.get("input_tokens", 0), reported.get("output_tokens", 0)
    read, written = reported.get("cache_read_input_tokens", 0), reported.get("cache_creation_input_tokens", 0)
    return ModelUsage(
        input_tokens=sent,
        output_tokens=received,
        total_tokens=sent + received + read + written,
        input_tokens_cache_read=read,
        input_tokens_cache_write=written,
    )


def _decode(line: str) -> dict:
    try:
        data = json.loads(line)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@modelapi(name="gg-login")
class GgLoginModel(ModelAPI):
    """The models an eval needs for itself, such as a grader, on the user's own Claude plan.

    Claude Code adds its own system prompt, and can't be given an eval's tools or sampling settings.
    """

    async def generate(
        self, input: list[ChatMessage], tools: list[ToolInfo], tool_choice: ToolChoice, config: GenerateConfig
    ) -> ModelOutput:
        if tools:
            raise GgLoginError("A model used through gg-login can't be given tools")
        if len(input) != 1 or input[0].role != "user":
            raise GgLoginError("A model used through gg-login takes a single user message")
        answer = await run_claude(input[0].text, model=self.model_name)
        output = ModelOutput.from_content(model=self.model_name, content=answer.text)
        output.usage = answer.usage
        return output
