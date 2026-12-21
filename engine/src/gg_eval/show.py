"""A run's tasks as its log has them: the question, the agent's answer, the grade, and the messages in between.

Only the tasks' messages, scores, output, error and token counts are read out of the log. Its events and the calls
to models, which carry each request as it was sent, stay in it.
"""

import json
from contextlib import suppress
from pathlib import Path
from typing import Any

from inspect_ai.event import ModelEvent
from inspect_ai.log import EvalLog, EvalSample
from inspect_ai.model import ChatMessage, ChatMessageAssistant, ChatMessageTool, Content
from inspect_ai.scorer import Score

from gg_eval import store
from gg_eval.catalog import load_catalog
from gg_eval.run import TASKS, _plain_text, _read, _Tally

MOST_TEXT = 20_000
"""Characters of any one text, such as an answer or a message, past which the rest is cut."""
MOST_STEPS = 500
MOST_TASK_CHARS = 1_000_000
"""About as much as one task's messages take, past which the rest of them are left out."""
MOST_CHARS = 4_000_000
"""About as much as the tasks of a run take together, past which the rest are listed without what they said."""
MOST_NAME = 200


class ShowError(Exception):
    pass


def log_file(repo: Path, log: str) -> Path:
    """The run's log: a path, as `results` gives it, or a file's name, in the repository's own folder of logs."""
    folder = repo / store.FOLDER / "logs"
    file = Path(log) if Path(log).is_absolute() else folder / log
    not_a_run = ShowError(f"{_plain_text(log, lines=False)[:300]} isn't the log of a run in this repository.")
    # A repository from someone else could have a link here, to have gg-eval read somewhere else.
    if (repo / store.FOLDER).is_symlink() or folder.is_symlink() or not folder.is_dir():
        raise not_a_run
    try:
        inside = file.parent.resolve() == folder.resolve()
    except (OSError, RuntimeError):
        inside = False
    if not inside or file.suffix not in (".eval", ".json") or file.is_symlink() or not file.is_file():
        raise not_a_run
    return file


def show(repo: Path, log: str, task: str | None = None, epoch: int | None = None) -> dict:
    """The run's tasks, each with what it said, or only the one task asked for, in each of its epochs or in one."""
    file = log_file(repo, log)
    read: EvalLog | None = None
    # A log can be from another version of Inspect, cut short, or not a log at all.
    with suppress(Exception):
        read = _read(file, resolve_attachments=True, exclude_fields={"store"})
    if read is None:
        raise ShowError(f"{file.name} can't be read as a log.")
    said = read.eval.metadata or {}
    eval_id = str(said.get("eval") or read.eval.task.rpartition("/")[2])
    agent = (said.get("agent") or {}).get("name")
    if eval_id not in TASKS or not any(e.id == eval_id for e in load_catalog()):
        raise ShowError(f"{file.name} isn't a run of an eval that gg-eval has.")
    runner = TASKS[eval_id]

    samples = [s for s in read.samples or [] if _wanted(s, task, epoch)]
    if task is not None and not samples:
        which = f" in epoch {epoch}" if epoch is not None else ""
        raise ShowError(f"The run has no task {_plain_text(task, lines=False)[:MOST_NAME]}{which}.")
    tally = _Tally(runner)
    for s in samples:
        calls = [e for e in s.events if isinstance(e, ModelEvent) and e.role == "user"] if runner.customer else []
        tally.add(s, calls[-1] if calls else None)
    place = {str(id_): n for n, id_ in enumerate(read.eval.dataset.sample_ids or [])}
    samples.sort(key=lambda s: (s.epoch, place.get(str(s.id), len(place)), str(s.id)))

    left = MOST_CHARS if task is None else MOST_TASK_CHARS
    tasks = []
    for s in samples:
        outcome = tally.ended[s.id, s.epoch].outcome
        about = {"id": _name(str(s.id)), "epoch": s.epoch, "outcome": outcome}
        if left <= 0:
            tasks.append({**about, "left_out": True})
            continue
        shown = {**about, **_task(s, min(left, MOST_TASK_CHARS)), "left_out": False}
        left -= len(json.dumps(shown))
        tasks.append(shown)
    return {
        "log": str(file),
        "eval": eval_id,
        "agent": _name(agent) if isinstance(agent, str) else None,
        "tasks": tasks,
    }


def _wanted(s: EvalSample, task: str | None, epoch: int | None) -> bool:
    return (task is None or str(s.id) == task) and (epoch is None or s.epoch == epoch)


def _task(s: EvalSample, budget: int) -> dict:
    score = next(iter(s.scores.values()), None) if s.scores else None
    answer = s.output.completion if s.output.choices else _last_reply(s.messages)
    steps, cut = [], False
    for n, message in enumerate(s.messages):
        step = _step(message)
        size = len(json.dumps(step))
        if n >= MOST_STEPS or size > budget:
            cut = True
            break
        budget -= size
        steps.append(step)
    return {
        "input": _text(s.input if isinstance(s.input, str) else _last_question(s.input)),
        "answer": _text(answer),
        "target": _text(s.target if isinstance(s.target, str) else "\n".join(s.target)),
        "score": _score(score) if score is not None else None,
        "error": _text(s.error.message) if s.error is not None else None,
        "tokens": _tokens(s),
        "steps": steps,
        "steps_cut": cut,
    }


def _text(text: str | None) -> dict | None:
    """A text with what could change a terminal's display taken out, cut to MOST_TEXT characters."""
    if text is None:
        return None
    return {"text": _plain_text(text[:MOST_TEXT]), "cut": len(text) > MOST_TEXT}


def _name(name: str) -> str:
    return _plain_text(name, lines=False)[:MOST_NAME]


def _content(content: str | list[Content]) -> str:
    if isinstance(content, str):
        return content
    # Pictures, sounds and the model's reasoning are named rather than shown.
    return "\n\n".join(part.text if part.type == "text" else f"[{part.type}]" for part in content)


def _last_question(messages: list[ChatMessage]) -> str:
    asked = [m for m in messages if m.role == "user"]
    return _content(asked[-1].content) if asked else ""


def _last_reply(messages: list[ChatMessage]) -> str | None:
    replies = [m for m in messages if m.role == "assistant"]
    return _content(replies[-1].content) if replies else None


def _step(message: ChatMessage) -> dict:
    step: dict[str, Any] = {"role": message.role, "text": _text(_content(message.content))}
    if isinstance(message, ChatMessageAssistant):
        step["tool_calls"] = [
            {"name": _name(call.function), "arguments": _text(json.dumps(call.arguments, ensure_ascii=False))}
            for call in message.tool_calls or []
        ]
    if isinstance(message, ChatMessageTool):
        step["tool"] = _name(message.function) if message.function else None
        step["error"] = _text(message.error.message) if message.error else None
    return step


def _score(score: Score) -> dict:
    value = score.value
    shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return {
        "value": _text(shown),
        "answer": _text(score.answer),
        "explanation": _text(score.explanation),
    }


def _tokens(s: EvalSample) -> dict[str, int]:
    """Each model's tokens for the task: those Inspect called itself, and the agent's answer, when it reports them."""
    tokens = {_name(model): usage.total_tokens for model, usage in s.model_usage.items()}
    usage = s.output.usage
    if usage is not None and s.output.model and s.output.model not in s.model_usage:
        tokens[_name(s.output.model)] = usage.total_tokens
    return tokens
