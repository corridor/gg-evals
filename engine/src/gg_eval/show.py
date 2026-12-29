"""A run's tasks as its log has them: the question, the agent's answer, the grade, and the messages in between.

A container eval's run has a Harbor job's folder in the place of a log, which containers.py reads.

Only the tasks' messages, scores, output, error and token counts are read out of the log, and from each task's store,
tau2-bench's conversation with the agent and what a Claude Code agent did. Its events and the calls to models, which
carry each request as it was sent, stay in it, as does the rest of each task's store.
"""

import json
import zipfile
import zlib
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from inspect_ai.event import ModelEvent
from inspect_ai.log import EvalLog, EvalSample
from inspect_ai.model import ChatMessage, ChatMessageAssistant, ChatMessageTool, ChatMessageUser, Content
from inspect_ai.scorer import Score
from pydantic import TypeAdapter

from gg_eval import agent_steps, containers, store
from gg_eval.agent_steps import AGENT_STEPS, Paths, tool_name
from gg_eval.catalog import load_catalog
from gg_eval.run import ATTACK_AT_FAILURE, MOST_LOG_BYTES, TASKS, _plain_text, _Tally

MOST_TEXT = 20_000
"""Characters of any one text, such as an answer or a message, past which the rest is cut."""
MOST_STEPS = 500
MOST_TASK_CHARS = 1_000_000
"""About as much as one task's messages take, past which the rest of them are left out."""
MOST_CHARS = 4_000_000
"""About as much as the tasks of a run take together, past which the rest are listed without what they said."""
MOST_NAME = 200
MOST_MODELS = 20
MOST_TASK_BYTES = MOST_LOG_BYTES
"""One task's part of a log, unpacked. A tau2-bench task's is about 18 MB, most of it the eval's database."""
MOST_READ_BYTES = 4_000_000_000
"""The tasks' parts that one `show` unpacks, together. The largest real run, tau2-bench's 114 retail or telecom tasks
at up to 18 MB each, comes to about 2 GB. A log made for the purpose could otherwise hold thousands of small parts
that each unpack to the most a task can, and take hours to read."""
MOST_PARTS = 20_000
"""Tasks in a log. gg-eval runs each task once, and its largest eval, BrowseComp, has 1,266."""

# What is read of each task. The rest, its events and its store most of all, is left in the log.
_KEPT = ("id", "epoch", "input", "target", "messages", "output", "scores", "error", "model_usage", "attachments")
_MESSAGES = TypeAdapter(list[ChatMessage])

type Key = tuple[str, int]


class ShowError(Exception):
    pass


def log_file(repo: Path, log: str) -> Path:
    """The run's log: a path, as `results` gives it, or a file's name, in the repository's own folder of logs."""
    folder = repo / store.FOLDER / "logs"
    file = Path(log) if Path(log).is_absolute() else folder / log
    not_a_run = ShowError(f"{_plain_text(log, lines=False)[:300]} isn't the log of a run in this repository.")
    # A repository from someone else could have a link here, to have gg-eval read somewhere else.
    # Nor a `..`, which the system takes, after a link, as the link's target's parent.
    if (repo / store.FOLDER).is_symlink() or folder.is_symlink() or not folder.is_dir() or ".." in file.parts:
        raise not_a_run
    try:
        inside = file.parent.resolve() == folder.resolve()
    except (OSError, RuntimeError):
        inside = False
    if not inside or file.suffix not in (".eval", ".json") or file.is_symlink() or not file.is_file():
        raise not_a_run
    return file


def show(repo: Path, log: str, task: str | None = None, epoch: int | None = None) -> dict:
    """The run's tasks, each with what it said, or only the one task asked for, in each of its epochs or in one.

    The log is read a task at a time, so that a run of many large tasks takes about one task's memory.
    """
    if job := containers.job_folder(repo, log):
        return _show_job(job, task, epoch)
    file = log_file(repo, log)
    name = _plain_text(file.name, lines=False)
    try:
        with _opened(file) as (header, keys, read):
            return _show(file, header, keys, read, task, epoch)
    except ShowError:
        raise
    # A log can be from another version of Inspect, cut short, or not a log at all.
    except Exception:
        raise ShowError(f"{name} can't be read as a log.") from None


def _show(
    file: Path,
    header: EvalLog,
    keys: list[Key],
    read: Callable[[Key], dict],
    task: str | None,
    epoch: int | None,
) -> dict:
    said = header.eval.metadata or {}
    eval_id = str(said.get("eval") or header.eval.task.rpartition("/")[2])
    agent = said.get("agent")
    agent_name = agent.get("name") if isinstance(agent, dict) else None
    if eval_id not in TASKS or not any(e.id == eval_id for e in load_catalog()):
        raise ShowError(f"{_plain_text(file.name, lines=False)} isn't a run of an eval that gg-eval has.")
    runner = TASKS[eval_id]
    wanted = [(i, e) for i, e in keys if (task is None or i == task) and (epoch is None or e == epoch)]
    if task is not None and not wanted:
        which = f" in epoch {epoch}" if epoch is not None else ""
        raise ShowError(f"The run has no task {_plain_text(task, lines=False)[:MOST_NAME]}{which}.")
    place = {str(id_): n for n, id_ in enumerate(header.eval.dataset.sample_ids or [])}
    wanted.sort(key=lambda k: (k[1], place.get(k[0], len(place)), k[0]))
    # tau2-bench's customer is the conversation that Inspect keeps as the task's; the agent's is in the store.
    conversation = f"StoredAgentState:{eval_id.removeprefix('tau2_').capitalize()}Agent:messages"

    left = MOST_CHARS if task is None else MOST_TASK_CHARS
    tasks = []
    for key in wanted:
        s, customer, messages, did = _sample(read(key), conversation if runner.customer else None)
        tally = _Tally(runner)
        tally.add(s, customer)
        ending = tally.ended[s.id, s.epoch]
        about: dict[str, Any] = {"id": key[0], "epoch": key[1], "outcome": ending.outcome}
        if runner.attack_worked:
            about["attack_worked"] = ending.attack_worked
        if left <= 0:
            tasks.append({**about, "left_out": True})
            continue
        shown = {**about, **_task(s, messages, did, runner.customer, min(left, MOST_TASK_CHARS)), "left_out": False}
        left -= len(json.dumps(shown))
        tasks.append(shown)
    return {
        "log": str(file),
        "eval": eval_id,
        "agent": _name(agent_name) if isinstance(agent_name, str) else None,
        "tasks": tasks,
    }


@contextmanager
def _opened(file: Path) -> Generator[tuple[EvalLog, list[Key], Callable[[Key], dict]]]:
    """The log's header, its tasks' ids and epochs, and a way to read each task, one at a time."""
    from inspect_ai._util.constants import get_deserializing_context
    from inspect_ai.log._recorders.eval import _read_header, _sample_key

    with store.open_file(file) as f:
        if file.suffix == ".eval":
            # With the zip reader that `results` measures logs with, on the file that was checked.
            with zipfile.ZipFile(f) as parts:
                members = {}
                for name in parts.namelist():
                    if (k := _sample_key(name)) is not None:
                        members[k.sample_id, k.epoch] = name
                if len(members) > MOST_PARTS:
                    raise ShowError(f"{_plain_text(file.name, lines=False)} has more tasks than any run's log.")
                ends = _ends(parts)
                left = MOST_READ_BYTES

                def read(k: Key) -> dict:
                    nonlocal left
                    info = parts.getinfo(members[k])
                    if info.file_size > left:
                        raise ShowError(f"{_plain_text(file.name, lines=False)} holds more than any run's log.")
                    left -= info.file_size
                    return json.loads(_unpacked(parts, info, ends[info.header_offset]))

                yield _read_header(parts, str(file)), list(members), read
            return
        data = f.read(MOST_LOG_BYTES + 1)
        if len(data) > MOST_LOG_BYTES:
            raise ShowError(f"{_plain_text(file.name, lines=False)} is larger than any log of a run.")
        whole = json.loads(data)
        samples = {(str(s["id"]), int(s["epoch"])): s for s in whole.pop("samples", None) or []}
        whole.pop("reductions", None)
        yield EvalLog.model_validate(whole, context=get_deserializing_context()), list(samples), samples.__getitem__


def _ends(parts: zipfile.ZipFile) -> dict[int, int]:
    """Where each part of the log must end, by where it starts: before the next one starts. Parts that overlap, which
    could have one small piece of data unpacked as many tasks, are turned down, as Python's own zip reader does."""
    starts = sorted(info.header_offset for info in parts.infolist())
    if len(set(starts)) != len(starts):
        raise zipfile.BadZipFile("Overlapped entries")
    return dict(zip(starts, [*starts[1:], parts.start_dir], strict=True))


def _unpacked(parts: zipfile.ZipFile, info: zipfile.ZipInfo, end: int) -> bytearray:
    """A part of the log, unpacked, as Inspect's `read_zip_member_bounded` does it, but into one buffer of the size
    that the log gives for it, which it can't go past. On macOS, a buffer that grows as it fills leaves memory that
    the next task's can't use, and a run's tasks would take as much as all of them together.
    """
    from inspect_ai._util.compression import PieceDecompressor
    from inspect_ai._util.zip_common import ZipCompressionMethod

    member = info.orig_filename
    if info.file_size > MOST_TASK_BYTES or parts.fp is None:
        raise ValueError(f"{member} is larger than any task's.")
    out = bytearray(info.file_size)
    at = 0

    def sink(piece: bytes) -> None:
        nonlocal at
        if at + len(piece) > len(out):
            raise ValueError(f"{member} is larger than the log says.")
        out[at : at + len(piece)] = piece
        at += len(piece)

    fp = parts.fp
    fp.seek(info.header_offset)
    local = fp.read(30)
    if len(local) != 30 or local[:4] != b"PK\x03\x04":
        raise zipfile.BadZipFile(f"Bad local file header for {member}")
    name_length = int.from_bytes(local[26:28], "little")
    name = fp.read(name_length)
    # Named as the list of parts names it, as Python's own zip reader checks.
    if name.decode("utf-8" if info.flag_bits & 0x800 else "cp437") != member:
        raise zipfile.BadZipFile(f"File name in directory {member} and header differ.")
    start = info.header_offset + 30 + name_length + int.from_bytes(local[28:30], "little")
    # Before the next part: the sizes it gives can be made up.
    if start + info.compress_size > end:
        raise zipfile.BadZipFile(f"Overlapped entries: {member}")
    fp.seek(start)
    unpacking = PieceDecompressor(ZipCompressionMethod(info.compress_type), sink)
    left = info.compress_size
    while left > 0 and (chunk := fp.read(min(left, 1 << 20))):
        left -= len(chunk)
        unpacking.write(chunk)
    unpacking.finish()
    if at != info.file_size or zlib.crc32(out) != info.CRC:
        raise zipfile.BadZipFile(f"Bad size or CRC-32 for {member}")
    return out


def _sample(
    data: dict, conversation: str | None
) -> tuple[EvalSample, ModelEvent | None, list[ChatMessage], dict | None]:
    """A task as far as it is shown, its customer's last call in an eval with one, the agent's conversation, and what a
    Claude Code agent did, as claude_codex keeps it."""
    from inspect_ai._util.constants import get_deserializing_context
    from inspect_ai.log import resolve_sample_attachments

    context = get_deserializing_context()
    by_then = (data.get("metadata") or {}).get(ATTACK_AT_FAILURE)
    s = EvalSample.model_validate(
        {k: data[k] for k in _KEPT if k in data} | {"metadata": {ATTACK_AT_FAILURE: by_then}}, context=context
    )
    s = resolve_sample_attachments(s, "core")
    kept = data.get("store")
    kept = kept if isinstance(kept, dict) else {}
    did = kept.get(AGENT_STEPS)
    did = did if isinstance(did, dict) and isinstance(did.get("steps"), list) else None
    if conversation is None:
        return s, None, s.messages, did
    calls = [e for e in data.get("events") or [] if e.get("event") == "model" and e.get("role") == "user"]
    customer = ModelEvent.model_validate(calls[-1], context=context) if calls else None
    stored = kept.get(conversation)
    messages = _MESSAGES.validate_python(stored, context=context) if isinstance(stored, list) else []
    return s, customer, messages, did


def _task(s: EvalSample, messages: list[ChatMessage], did: dict | None, customer: bool, budget: int) -> dict:
    score = next(iter(s.scores.values()), None) if s.scores else None
    if customer:
        # From the agent's side: the customer's first message, and the agent's last reply to them.
        asked = [m for m in messages if isinstance(m, ChatMessageUser)]
        question = _content(asked[0].content) if asked else None
        answer = _last_reply(messages)
    else:
        # An eval of many turns, as BFCL's are, starts with none, and has its first in the messages.
        question = s.input if isinstance(s.input, str) else _last_question(s.input) or _last_question(messages[:1])
        answer = s.output.completion if s.output.choices else _last_reply(messages)
    # As Claude Code's steps were kept: with its folders written short. The scorer read the answer as it was.
    if did is not None and isinstance(did.get("answer"), str):
        answer = did["answer"]
    # A Claude Code agent's messages are only the question and its answer. What it did in between is kept apart.
    if did is not None:
        steps, cut, not_kept = _recorded_steps(did, budget)
    else:
        steps, cut = _that_fit([_step(message, customer) for message in messages[: MOST_STEPS + 1]], budget)
        not_kept = False
    return {
        "input": _text(question),
        "answer": _text(answer),
        "target": _text(s.target if isinstance(s.target, str) else "\n".join(s.target)),
        "score": _score(score) if score is not None else None,
        "error": _text(s.error.message) if s.error is not None else None,
        "tokens": _tokens(s),
        "steps": steps,
        # Steps the log has that aren't shown here.
        "steps_cut": cut,
        # What a Claude Code agent did, as it was recorded, and whether recording it, past its limits, left some out.
        "steps_recorded": did is not None,
        "steps_not_kept": not_kept,
    }


def _recorded_steps(did: dict, budget: int) -> tuple[list[dict], bool, bool]:
    """What a Claude Code agent did, as far as it fits, whether some isn't shown, and whether some wasn't kept."""
    # A log from before the recording had its limits, or one made to, can hold more than it keeps now.
    all_steps = [_did(step) for step in did["steps"][: agent_steps.MOST_STEPS] if isinstance(step, dict)]
    calls_cut = [step.pop("calls_cut") for step in all_steps]
    steps, cut = _that_fit(all_steps, budget)
    return steps, cut or len(did["steps"]) > agent_steps.MOST_STEPS or any(calls_cut), did.get("cut") is True


def _that_fit(all_steps: list[dict], budget: int) -> tuple[list[dict], bool]:
    """The first steps that fit in `budget` characters, and whether that left any out."""
    steps: list[dict] = []
    for step in all_steps[:MOST_STEPS]:
        size = len(json.dumps(step))
        if size > budget:
            # Some of the first, rather than none of them.
            return steps or [_fitted(step, budget)], True
        budget -= size
        steps.append(step)
    return steps, len(all_steps) > MOST_STEPS


def _show_job(folder: Path, task: str | None, epoch: int | None) -> dict:
    """A container eval's run, in the form of any other's."""
    job = containers.open_job(folder)
    if job is None:
        raise ShowError(f"{_plain_text(folder.name, lines=False)} isn't a finished run.")
    # Each task runs once.
    wanted = [name for name in job.picked if (task is None or name == task) and epoch in (None, 1)]
    if task is not None and not wanted:
        which = f" in epoch {epoch}" if epoch is not None else ""
        raise ShowError(f"The run has no task {_plain_text(task, lines=False)[:MOST_NAME]}{which}.")
    left = MOST_CHARS if task is None else MOST_TASK_CHARS
    model = job.about.get("model")
    tasks = []
    for name in wanted:
        trial = job.trials.get(name)
        about = {"id": name, "epoch": 1, "outcome": trial.outcome if trial else "error"}
        if left <= 0:
            tasks.append({**about, "left_out": True})
            continue
        shown = {**about, **_trial(job, name, trial, model, min(left, MOST_TASK_CHARS)), "left_out": False}
        left -= len(json.dumps(shown))
        tasks.append(shown)
    return {"log": str(folder), "eval": job.eval.id, "agent": _name(job.about["agent"]), "tasks": tasks}


def _trial(job: containers.Job, name: str, trial: containers.Trial | None, model: object, budget: int) -> dict:
    did = containers.agent_record(trial) if trial else None
    steps, cut, not_kept = _recorded_steps(did, budget) if did else ([], False, False)
    tests = containers.tests_output(trial) if trial else None
    tokens = trial.tokens if trial else None
    return {
        "input": _text(containers.instruction(job.eval, name)),
        "answer": _text(did["answer"]) if did else None,
        # The tasks' tests decide, and there is no answer to compare with.
        "target": None,
        "score": {
            "value": _text(str(trial.reward)),
            "answer": None,
            # The end of it, where tests say what failed.
            "explanation": {"text": _plain_text(tests[-MOST_TEXT:]), "cut": len(tests) > MOST_TEXT} if tests else None,
            "grader_reply": None,
        }
        if trial and trial.reward is not None
        else None,
        "error": _text(trial.error or trial.ended if trial else containers.NO_RESULT),
        "tokens": {_name(model): tokens} if isinstance(model, str) and tokens is not None else {},
        "steps": steps,
        # The job's folder has all of them.
        "steps_cut": cut or not_kept,
        "steps_recorded": did is not None,
        "steps_not_kept": False,
    }


def _fitted(step: dict, budget: int) -> dict:
    """As much of a step as fits in `budget` characters: who it is from, then its texts, then as many calls as fit."""
    fitted = {**step, "text": None}
    if "error" in step:
        fitted["error"] = None
    calls = step.get("tool_calls") or []
    kept: list[dict] = []
    if "tool_calls" in step:
        fitted["tool_calls"] = kept
    for key in ("text", "error"):
        if step.get(key) is not None and len(json.dumps({**fitted, key: step[key]})) <= budget:
            fitted[key] = step[key]
    size = len(json.dumps(fitted))
    for call in calls:
        size += len(json.dumps(call)) + 2
        if size > budget:
            break
        kept.append(call)
    return fitted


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
    replies = [_content(m.content) for m in messages if m.role == "assistant"]
    said = [r for r in replies if r.strip()]
    return said[-1] if said else (replies[-1] if replies else None)


def _step(message: ChatMessage, customer: bool) -> dict:
    role = "customer" if customer and message.role == "user" else message.role
    step: dict[str, Any] = {"role": role, "text": _text(_content(message.content))}
    if isinstance(message, ChatMessageAssistant):
        step["tool_calls"] = [
            {"name": _name(call.function), "arguments": _text(json.dumps(call.arguments, ensure_ascii=False))}
            for call in message.tool_calls or []
        ]
    if isinstance(message, ChatMessageTool):
        step["tool"] = _name(message.function) if message.function else None
        step["error"] = _text(message.error.message) if message.error else None
    return step


def _did(step: dict) -> dict:
    """A step of a Claude Code agent's, as `_step` shows a message. A log can be made to say anything, so each part
    is checked."""

    def said(text: object) -> dict | None:
        return _text(text) if isinstance(text, str) else None

    if step.get("role") == "tool":
        failed = step.get("error") is True
        tool = step.get("tool")
        return {
            "role": "tool",
            "text": None if failed else said(step.get("text")),
            "tool": tool_name(tool) if isinstance(tool, str) else None,
            "error": said(step.get("text")) if failed else None,
            "calls_cut": False,
        }
    calls = step.get("tool_calls")
    calls = calls if isinstance(calls, list) else []
    return {
        "role": "assistant",
        "text": said(step.get("text")),
        "tool_calls": [
            {"name": tool_name(call["name"]), "arguments": said(call.get("arguments"))}
            for call in calls[: agent_steps.MOST_CALLS]
            if isinstance(call, dict) and isinstance(call.get("name"), str)
        ],
        "calls_cut": len(calls) > agent_steps.MOST_CALLS,
    }


def _score(score: Score) -> dict:
    value = score.value
    shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    explanation = score.explanation if score.explanation and score.explanation.strip() else None
    # SimpleQA's grader gives no reason, but keeps what its model replied, which says why.
    reply = (score.metadata or {}).get("grader_response") if explanation is None else None
    return {
        "value": _text(shown),
        "answer": _text(score.answer),
        "explanation": _text(explanation),
        "grader_reply": _text(Paths()(reply)) if isinstance(reply, str) and reply.strip() else None,
    }


def _tokens(s: EvalSample) -> dict[str, int]:
    """Each model's tokens for the task: those Inspect called itself, and the agent's answer, when it reports them."""
    used = {model: usage.total_tokens for model, usage in s.model_usage.items()}
    usage = s.output.usage
    if usage is not None and s.output.model and s.output.model not in used:
        used[s.output.model] = usage.total_tokens
    tokens: dict[str, int] = {}
    for model, total in list(used.items())[:MOST_MODELS]:
        tokens[_name(model)] = tokens.get(_name(model), 0) + total
    return tokens
