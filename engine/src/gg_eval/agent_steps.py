"""What a Claude Code agent did on the way to its answer, read from its stream-json output as gg-login passes it on.

A task keeps it in its store, which Inspect writes to the log, under AGENT_STEPS:
{"steps": [...], "cut": bool, "cost_usd": float | None, "usage": dict | None}. Each step is an assistant's message,
{"role": "assistant", "text", "tool_calls": [{"name", "arguments"}]}, with its calls' arguments as JSON, or a tool's
result, {"role": "tool", "tool", "text", "error": bool}. `cut` says that some of it was dropped for good.

Only what the stream's messages say is kept, and of that only text and tool calls and results: never its first line,
which says how the CLI was set up, nor the agent's thinking. Paths to the folder it ran in, to the folder that holds
that, to the system's temporary folder and to the user's home folder are written as `.`, `..`, `$TMPDIR` and `~`.
"""

import json
import math
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

AGENT_STEPS = "gg-eval:agent-steps"
MOST_STEPS = 500
MOST_CALLS = 50
"""Tool calls kept of one message."""
MOST_TEXT = 20_000
"""Characters of a text that are kept, as `show` shows them. One more is kept of a longer text, so that `show` can
tell that it was cut."""
MOST_CHARS = 2_000_000
"""Characters of text kept for a task, past which its steps are dropped."""
MOST_NAME = 100
USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
MOST_NUMBER = 1e12
# Characters that end a path in a text, looking back from the run's folder's name.
PATH_ENDS = frozenset(" \t\r\n\"'`<>|()[]{},;=")
# A tool's name as Claude Code names them, such as Read or mcp__server__tool.
TOOL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]*")


class Paths:
    """Takes the folders that would say who ran the agent, and where, out of a text."""

    def __init__(self, workspace: str | None, folder: str | None = None, home: str | None = None) -> None:
        self.workspace = workspace
        home = home if home is not None else str(Path.home())
        names: dict[str, str] = {}
        for path in _same(folder) if folder else []:
            names[path] = "."
        for path in _same(tempfile.gettempdir()):
            names.setdefault(path, "$TMPDIR")
        for path in _same(home):
            names.setdefault(path, "~")
        # The folder that holds the run's, unless that is one of those above, or too near the top to say anything.
        for path in _same(folder) if folder else []:
            parent = Path(path).parent
            if len(parent.parts) > 2:
                names.setdefault(str(parent), "..")
        # Each folder as a tool could write it: with either separator, in JSON, in a URL, and from the home folder.
        forms: dict[str, str] = {}
        for path, name in names.items():
            for written in _written(path, home):
                forms.setdefault(written, name)
        longest = sorted((f for f in forms if len(f) > 2), key=len, reverse=True)
        self.forms = forms
        # Not a folder whose name only starts the same way, such as /Users/jan in /Users/jane.
        self.pattern = re.compile("|".join(map(re.escape, longest)) + r"(?![\w.-])") if longest else None

    def __call__(self, text: str) -> str:
        if self.pattern is not None:
            text = self.pattern.sub(lambda found: self.forms[found.group(0)], text)
        return _without(text, self.workspace) if self.workspace else text


def _same(path: str) -> list[str]:
    """The path and the others the system takes for it: macOS's /var is /private/var."""
    paths = [path.rstrip("/\\") or path]
    if path.startswith("/private/"):
        paths.append(path.removeprefix("/private"))
    elif path.startswith(("/var/", "/tmp/", "/etc/")):
        paths.append("/private" + path)
    return paths


def _written(path: str, home: str) -> set[str]:
    plain = {path, path.replace("\\", "/")}
    top = home.rstrip("/\\")
    if top and len(path) > len(top) and path.startswith(top) and path[len(top)] in "/\\":
        rest = path[len(top) :]
        plain |= {"~" + rest, "$HOME" + rest, "${HOME}" + rest}
    forms = set()
    for p in plain:
        forms |= {p, p.replace("\\", "\\\\"), p.replace("/", "\\/"), quote(p), quote(p, safe="")}
    return forms


def _without(text: str, name: str) -> str:
    """The text with each path to the folder `name` that is left, such as one cut short at its start, written as `.`."""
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


class Steps:
    """Reads the lines of Claude Code's stream as they come, and gives `keep` the record each time it changes."""

    def __init__(self, workspace: str, keep: Callable[[dict], None]) -> None:
        self.keep = keep
        self.paths = Paths(workspace)
        self.record: dict = {"steps": [], "cut": False, "cost_usd": None, "usage": None}
        self.chars = 0
        self.tools: dict[str, str] = {}
        """The name of each tool call, by its id, for its result."""

    def add(self, line: dict) -> None:
        kind = line.get("type")
        message = line.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if kind == "system" and line.get("subtype") == "init":
            folder = line.get("cwd")
            if isinstance(folder, str) and folder:
                self.paths = Paths(self.paths.workspace, folder)
        elif kind == "assistant" and isinstance(content, list):
            self._assistant(content)
        elif kind == "user" and isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self._result(block)
        elif kind == "result":
            self.record["cost_usd"] = _number(line.get("total_cost_usd"))
            usage = line.get("usage")
            if isinstance(usage, dict):
                kept = {k: n for k in USAGE if (n := _number(usage.get(k))) is not None}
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
                self.tools[str(block.get("id"))] = name
                if len(calls) == MOST_CALLS:
                    self.record["cut"] = True
                    continue
                calls.append({"name": self._name(name), "arguments": self._text(json.dumps(given, ensure_ascii=False))})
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
        name = self.tools.get(str(block.get("tool_use_id")))
        self._step(
            {
                "role": "tool",
                "tool": self._name(name) if name is not None else None,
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

    def _name(self, name: str) -> str:
        name = self.paths(name)
        return name if len(name) <= MOST_NAME and TOOL_NAME.fullmatch(name) else "tool"


def _texts(step: dict) -> list[str]:
    texts = [t for t in (step.get("text"),) if isinstance(t, str)]
    return texts + [part for call in step.get("tool_calls", []) for part in (call["name"], call["arguments"])]


def _number(value: object) -> float | int | None:
    """A count or cost as a number that could be one, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) and 0 <= value < MOST_NUMBER else None


def home_and_temp(text: str) -> str:
    """The text with the user's home folder and the system's temporary folder named as `~` and `$TMPDIR`."""
    return Paths(None)(text)
