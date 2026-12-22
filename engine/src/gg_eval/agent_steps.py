"""What a Claude Code agent did on the way to its answer, read from its stream-json output.

A task keeps it in its store, which Inspect writes to the log, under AGENT_STEPS:
{"steps": [...], "cut": bool, "answer": str | None, "cost_usd": float | None, "usage": dict | None}. Each step is an
assistant's message, {"role": "assistant", "text", "tool_calls": [{"name", "arguments"}]}, with its calls' arguments
as JSON, or a tool's result, {"role": "tool", "tool", "text", "error": bool}. `cut` says that some of it was dropped
for good. `answer` is the agent's final answer as `show` shows it; the eval's scorer reads the agent's own.

Only what the stream's messages say is kept, and of that only text and tool calls and results: never its first line,
which says how the CLI was set up, nor the agent's thinking. To make the paths in it shorter to read, the folder it
ran in is written as `.` and the user's home folder as `~`, where a text has them exactly as they are.
"""

import json
import math
import re
from collections.abc import Callable
from pathlib import Path

AGENT_STEPS = "gg-eval:agent-steps"
MOST_STEPS = 500
MOST_CALLS = 50
"""Tool calls kept of one message."""
MOST_TEXT = 20_000
"""Characters of a text that are kept, as `show` shows them. One more is kept of a longer text, so that `show` can
tell that it was cut."""
MOST_CHARS = 2_000_000
"""Characters of text and names kept of a task's steps, past which its steps are dropped."""
MOST_NAME = 100
USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
MOST_NUMBER = 10**12
# A tool's name as Claude Code names them, such as Read or mcp__server__tool.
TOOL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]*")


class Paths:
    """Writes `folder` as `.` and `home` as `~` in a text, where either is followed by a separator or ends the text."""

    def __init__(self, folder: str | None = None, home: str | None = None) -> None:
        home = home if home is not None else str(Path.home())
        # The run's folder first: it is inside the home folder, or could be.
        pairs = [(p, name) for path, name in [(folder, "."), (home, "~")] if path and len(p := path.rstrip("/\\")) > 1]
        # And as JSON has them, in a tool call's arguments, where a Windows path has its backslashes doubled.
        self.pairs = [
            (form, name)
            for path, name in pairs
            for form in dict.fromkeys([path, json.dumps(path, ensure_ascii=False)[1:-1]])
        ]

    def __call__(self, text: str) -> str:
        for path, name in self.pairs:
            text = _replaced(text, path, name)
        return text


def _replaced(text: str, path: str, name: str) -> str:
    out, at = [], 0
    while (found := text.find(path, at)) != -1:
        end = found + len(path)
        # Not a folder whose name only starts the same way, such as /tmp/run in /tmp/run-backup.
        if end == len(text) or text[end] in "/\\":
            out.append(text[at:found] + name)
            at = end
        else:
            out.append(text[at:end])
            at = end
    out.append(text[at:])
    return "".join(out)


def folder_of(lines: list[dict]) -> str | None:
    """The folder Claude Code ran in, as its first line says."""
    for line in lines:
        if line.get("type") == "system" and line.get("subtype") == "init":
            folder = line.get("cwd")
            return folder if isinstance(folder, str) else None
    return None


def count(value: object) -> int | None:
    """A count of tokens as a whole number that could be one, or None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value < MOST_NUMBER else None


def _cost(value: object) -> float | int | None:
    if isinstance(value, int):
        return count(value)
    if isinstance(value, float) and math.isfinite(value) and 0 <= value < MOST_NUMBER:
        return value
    return None


def tool_name(name: str) -> str:
    """The tool's name, or `tool` for a name no tool has."""
    return name if len(name) <= MOST_NAME and TOOL_NAME.fullmatch(name) else "tool"


def _id(value: object) -> str | None:
    return value[:MOST_NAME] if isinstance(value, str) else None


class Steps:
    """Reads the lines of Claude Code's stream as they come, and gives `keep` the record each time it changes."""

    def __init__(self, keep: Callable[[dict], None]) -> None:
        self.keep = keep
        self.paths = Paths()
        self.record: dict = {"steps": [], "cut": False, "answer": None, "cost_usd": None, "usage": None}
        self.chars = 0
        self.tools: dict[str, str] = {}
        """The name of each tool call, by its id, for its result."""

    def add(self, line: dict) -> None:
        kind = line.get("type")
        message = line.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if kind == "system" and line.get("subtype") == "init":
            self.paths = Paths(folder_of([line]))
        elif kind == "assistant" and isinstance(content, list):
            self._assistant(content)
        elif kind == "user" and isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self._result(block)
        elif kind == "result":
            answer = line.get("result")
            self.record["answer"] = self._text(answer) if isinstance(answer, str) else None
            self.record["cost_usd"] = _cost(line.get("total_cost_usd"))
            usage = line.get("usage")
            if isinstance(usage, dict):
                kept = {k: n for k in USAGE if (n := count(usage.get(k))) is not None}
                self.record["usage"] = kept or None
            self.keep(self.record)

    def _assistant(self, content: list) -> None:
        texts, calls = [], []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(block["text"])
            elif block.get("type") == "tool_use":
                name, given = block.get("name"), block.get("input")
                if not isinstance(name, str) or not isinstance(given, dict):
                    continue
                # One more character than a name can have, so that a longer one is still told apart.
                name = tool_name(name[: MOST_NAME + 1])
                if (key := _id(block.get("id"))) is not None:
                    self.tools[key] = name
                if len(calls) == MOST_CALLS:
                    self.record["cut"] = True
                    continue
                calls.append({"name": name, "arguments": self._text(json.dumps(given, ensure_ascii=False))})
            # Thinking, and any other kind of block, isn't kept.
        if texts or calls:
            self._step(
                {"role": "assistant", "text": self._text("\n\n".join(texts)) if texts else None, "tool_calls": calls}
            )

    def _result(self, block: dict) -> None:
        said = block.get("content")
        if isinstance(said, list):
            # Only its text: a picture, or anything else, isn't kept.
            said = "\n\n".join(
                b["text"]
                for b in said
                if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
            )
        if not isinstance(said, str):
            return
        key = _id(block.get("tool_use_id"))
        self._step(
            {
                "role": "tool",
                "tool": self.tools.get(key) if key is not None else None,
                "text": self._text(said),
                "error": block.get("is_error") is True,
            }
        )

    def _step(self, step: dict) -> None:
        size = sum(len(t) for t in _texts(step))
        if len(self.record["steps"]) >= MOST_STEPS or self.chars + size > MOST_CHARS:
            self.record["cut"] = True
        else:
            self.chars += size
            self.record["steps"].append(step)
        self.keep(self.record)

    def _text(self, text: str) -> str:
        # The whole text first, so that what is cut never leaves part of a path.
        return self.paths(text)[: MOST_TEXT + 1]


def _texts(step: dict) -> list[str]:
    """Every text and name a step keeps."""
    texts = [t for t in (step.get("text"), step.get("tool")) if isinstance(t, str)]
    return texts + [part for call in step.get("tool_calls", []) for part in (call["name"], call["arguments"])]
