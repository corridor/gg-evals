import json
import os
import shutil
import struct
import sys
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.log import EvalLog, read_eval_log, write_eval_log
from inspect_ai.model import (
    ChatMessageAssistant,
    ChatMessageTool,
    ChatMessageUser,
    ModelOutput,
    ModelUsage,
    get_model,
)
from inspect_ai.tool import ToolCall, ToolCallError
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import agent_steps, store
from gg_eval import run as run_module
from gg_eval import show as show_module
from gg_eval.cli import app


# Made up for these tests: the eval's own questions must not be in this repository.
def small_eval(_grader: str) -> Task:
    samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 4)]
    return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())


@pytest.fixture(autouse=True)
def use_small_eval(monkeypatch):
    runner = replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    monkeypatch.setitem(run_module.TASKS, "simpleqa_verified", runner)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "bot.py").write_text("def answer(q):\n    n = int(q.split()[2])\n    return str(n + n)\n")
    (tmp_path / "broken.py").write_text("def answer(q):\n    raise RuntimeError('no key')\n")
    (tmp_path / "gg-eval.yaml").write_text(f"""
agents:
  - {{name: bot, type: python, entry: "bot:answer", python: '{sys.executable}'}}
  - {{name: broken, type: python, entry: "broken:answer", python: '{sys.executable}'}}
  - {{name: claude, type: claude-code, model: claude-sonnet-5-5, web: true}}
""")
    return tmp_path


def run(repo: Path, agent: str = "bot") -> str:
    """Runs the eval, and gives back the run's log as `results` lists it."""
    CliRunner().invoke(app, ["run", "simpleqa_verified", "--repo", str(repo), "--agent", agent])
    [log] = (repo / ".gg-eval/logs").glob("*.eval")
    return str(log)


def show(repo: Path, *args: str):
    return CliRunner().invoke(app, ["show", *args, "--repo", str(repo)])


def shown(repo: Path, *args: str) -> dict:
    result = show(repo, *args, "--json")
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_each_task_with_its_question_answer_and_grade(repo, gg_login):
    log = run(repo)
    found = shown(repo, log)
    assert (found["log"], found["eval"], found["agent"]) == (log, "simpleqa_verified", "bot")
    # In the order the run picked them in, as `results` lists them.
    assert [t["id"] for t in found["tasks"]] == ["2", "3", "1"]
    first = found["tasks"][2]
    assert first["outcome"] == "correct"
    assert first["input"] == {"text": "What is 1 plus 1?", "cut": False}
    assert first["answer"] == {"text": "2", "cut": False}
    assert first["target"] == {"text": "2", "cut": False}
    assert json.loads(first["score"]["value"]["text"]) == {"correct": 1.0, "incorrect": 0.0, "not_attempted": 0.0}
    assert first["score"]["answer"] == {"text": "2", "cut": False}
    # SimpleQA's scorer keeps only the grader's verdict, in the value.
    assert first["score"]["explanation"] is None
    assert first["error"] is None
    assert first["tokens"] == {"gg-login/claude-sonnet-5-5": 15}
    assert [(s["role"], s["text"]["text"]) for s in first["steps"]] == [
        ("user", "What is 1 plus 1?"),
        ("assistant", "2"),
    ]
    assert first["steps_cut"] is False
    assert first["left_out"] is False


def test_only_what_the_tasks_said_and_never_how_models_were_called(repo, gg_login):
    found = shown(repo, run(repo))
    assert set(found) == {"log", "eval", "agent", "tasks"}
    keys = {"id", "epoch", "outcome", "input", "answer", "target", "score", "error", "tokens", "steps", "steps_cut"}
    keys |= {"steps_recorded", "steps_not_kept"}
    assert set(found["tasks"][0]) == keys | {"left_out"}
    # The grader's request, as it was sent to gg-login, stays in the log.
    assert "x-gg-login-client" not in json.dumps(found)
    assert "events" not in json.dumps(found)


def test_one_task_by_its_id_from_the_logs_name(repo, gg_login):
    log = Path(run(repo))
    found = shown(repo, log.name, "--task", "2")
    assert [(t["id"], t["epoch"], t["answer"]["text"]) for t in found["tasks"]] == [("2", 1, "4")]
    assert shown(repo, log.name, "--task", "2", "--epoch", "1")["tasks"][0]["id"] == "2"
    missing = show(repo, log.name, "--task", "9")
    assert missing.exit_code == 1
    assert "The run has no task 9." in missing.output
    assert "The run has no task 2 in epoch 2." in show(repo, log.name, "--task", "2", "--epoch", "2").output


def test_a_task_that_failed_says_why(repo, gg_login):
    found = shown(repo, run(repo, "broken"))
    first = found["tasks"][0]
    assert first["outcome"] == "error"
    assert "no key" in first["error"]["text"]
    assert first["answer"] is None
    assert first["score"] is None


def test_only_logs_of_this_repositorys_runs(repo, gg_login, tmp_path_factory):
    log = Path(run(repo))
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    copy = elsewhere / log.name
    copy.write_bytes(log.read_bytes())
    for given in (str(copy), f"../../../{elsewhere.name}/{log.name}", "../results", str(log.with_suffix(".txt"))):
        result = show(repo, given)
        assert result.exit_code == 1
        assert "isn't the log of a run in this repository." in result.output
    link = log.parent / "link.eval"
    link.symlink_to(copy)
    assert show(repo, link.name).exit_code == 1
    (log.parent / "inner").mkdir()
    (log.parent / "sub").symlink_to(log.parent / "inner")
    assert show(repo, str(log.parent / "sub" / ".." / log.name)).exit_code == 1


def test_not_a_log(repo, gg_login):
    log = Path(run(repo))
    (log.parent / "junk.eval").write_bytes(b"not a zip")
    result = show(repo, "junk.eval")
    assert result.exit_code == 1
    assert "junk.eval can't be read as a log." in result.output


def steps_log(repo: Path, log: Path) -> Path:
    """The run's log with the first task's messages as an agent with tools would have them."""
    read = read_eval_log(str(log))
    assert read.samples
    long = "x" * (show_module.MOST_TEXT + 5)
    sample = next(x for x in read.samples if x.id == 1)
    sample.messages = [
        ChatMessageUser(content="What is 1 plus 1?"),
        ChatMessageAssistant(
            content="Let me add.",
            tool_calls=[ToolCall(id="c1", function="calculate", arguments={"expression": "1 + 1"})],
        ),
        ChatMessageTool(content="2", tool_call_id="c1", function="calculate"),
        ChatMessageTool(
            content="", tool_call_id="c2", function="lookup", error=ToolCallError("unknown", "No such thing")
        ),
        ChatMessageAssistant(content=long),
    ]
    scores = sample.scores
    assert scores
    next(iter(scores.values())).explanation = "The answer matches."
    made = log.with_name("with-steps.eval")
    write_eval_log(read, str(made))
    return made


def test_the_steps_with_tool_calls_and_long_text_cut(repo, gg_login):
    made = steps_log(repo, Path(run(repo)))
    task = shown(repo, made.name, "--task", "1")["tasks"][0]
    assert task["score"]["explanation"] == {"text": "The answer matches.", "cut": False}
    steps = task["steps"]
    assert steps[1]["tool_calls"] == [
        {"name": "calculate", "arguments": {"text": '{"expression": "1 + 1"}', "cut": False}}
    ]
    assert (steps[2]["role"], steps[2]["tool"], steps[2]["text"]["text"], steps[2]["error"]) == (
        "tool",
        "calculate",
        "2",
        None,
    )
    assert steps[3]["error"] == {"text": "No such thing", "cut": False}
    assert steps[4]["text"]["cut"] is True
    assert len(steps[4]["text"]["text"]) == show_module.MOST_TEXT
    assert "tool_calls" not in steps[0]


def test_a_large_run_leaves_out_what_doesnt_fit(repo, gg_login, monkeypatch):
    log = run(repo)
    monkeypatch.setattr(show_module, "MOST_CHARS", 1)
    tasks = shown(repo, log)["tasks"]
    assert tasks[0]["left_out"] is False
    assert tasks[1] == {"id": "3", "epoch": 1, "outcome": "correct", "left_out": True}
    # Asked for alone, a task left out is shown.
    assert shown(repo, log, "--task", "3")["tasks"][0]["left_out"] is False
    monkeypatch.setattr(show_module, "MOST_TASK_CHARS", 1)
    first = shown(repo, log, "--task", "1")["tasks"][0]
    # Who the first message is from, without what it says, rather than nothing.
    assert (first["steps"], first["steps_cut"]) == ([{"role": "user", "text": None}], True)


def test_shown_as_text(repo, gg_login):
    result = show(repo, run(repo), "--task", "1")
    assert result.exit_code == 0, result.output
    assert "Task 1: correct\n  Question: What is 1 plus 1?\n  Answer: 2\n  Expected: 2\n" in result.output


def rewritten(log: Path, name: str, change: Callable[[EvalLog], None]) -> Path:
    """A copy of the run's log, beside it, changed."""
    read = read_eval_log(str(log))
    change(read)
    made = log.with_name(name)
    write_eval_log(read, str(made))
    return made


def test_tau2_bench_shows_the_agents_side_of_the_conversation(tmp_path):
    from inspect_ai import eval as inspect_eval
    from inspect_evals.tau2.tau2 import tau2_retail

    # Made up for this test: the eval's own tasks must not be in this repository.
    tasks = tmp_path / "tasks.json"
    scenario = {"actions": [], "communicate_info": [], "nl_assertions": []}
    tasks.write_text(
        json.dumps(
            [{"id": "0", "user_scenario": {"instructions": "Find your account."}, "evaluation_criteria": scenario}]
        )
    )
    agent = get_model(
        "mockllm/model",
        custom_outputs=[
            ModelOutput.for_tool_call("mockllm/model", "find_user_id_by_email", {"email": "someone@example.com"}),
            ModelOutput.from_content("mockllm/model", "I looked you up."),
        ],
    )
    customer = get_model(
        "mockllm/model",
        custom_outputs=[
            ModelOutput.from_content("mockllm/model", "Hi, my email is someone@example.com."),
            ModelOutput.from_content("mockllm/model", "###STOP###"),
        ],
    )
    [log] = inspect_eval(
        tau2_retail(shuffle=False, tasks_file_override=str(tasks)),
        model=agent,
        model_roles={"user": customer},
        log_dir=str(store.folder(tmp_path, "logs")),
        display="none",
        metadata={"eval": "tau2_retail", "agent": {"name": "bot"}},
    )
    [task] = shown(tmp_path, log.location)["tasks"]
    assert task["outcome"] == "correct"
    assert task["input"]["text"] == "Hi, my email is someone@example.com."
    assert task["answer"]["text"] == "I looked you up."
    steps = task["steps"]
    # The eval's policy, given to the agent, and not the customer's instructions.
    assert steps[0]["role"] == "system"
    assert "customer service agent" in steps[0]["text"]["text"]
    assert [(s["role"], [c["name"] for c in s.get("tool_calls", [])], s.get("tool")) for s in steps[1:]] == [
        ("customer", [], None),
        ("assistant", ["find_user_id_by_email"], None),
        ("tool", [], "find_user_id_by_email"),
        ("assistant", [], None),
    ]
    assert "###STOP###" not in json.dumps(task)
    # The eval's database, in the task's store, stays in the log.
    assert "StoredAgentState" not in json.dumps(task)
    assert "users" not in {s["text"]["text"] for s in steps if s["text"]}


def test_a_log_larger_than_results_reads_is_shown_a_task_at_a_time(repo, gg_login, monkeypatch):
    log = Path(run(repo))
    monkeypatch.setattr(run_module, "MOST_LOG_BYTES", 1000)
    assert [t["id"] for t in shown(repo, log.name)["tasks"]] == ["2", "3", "1"]
    # One task is read without the others, which here can't be read at all.
    broken = log.with_name("broken-task.eval")
    with zipfile.ZipFile(log) as old, zipfile.ZipFile(broken, "w") as new:
        for item in old.infolist():
            new.writestr(item, b"junk" if item.filename == "samples/2_epoch_1.json" else old.read(item))
    assert shown(repo, broken.name, "--task", "1")["tasks"][0]["answer"]["text"] == "2"
    assert "broken-task.eval can't be read as a log." in show(repo, broken.name).output


def test_tasks_are_named_as_results_names_them(repo, gg_login):
    long = "q\t" + "x" * 250

    def rename(log: EvalLog) -> None:
        assert log.samples
        sample = next(s for s in log.samples if s.id == 1)
        sample.id = long
        log.eval.dataset.sample_ids = [long if i == 1 else i for i in log.eval.dataset.sample_ids or []]

    made = rewritten(Path(run(repo)), "renamed.eval", rename)
    listed = json.loads(CliRunner().invoke(app, ["results", "--repo", str(repo), "--json"]).output)
    [from_results] = [r for r in listed if r["log"] == str(made)]
    assert [t["id"] for t in shown(repo, made.name)["tasks"]] == [t["id"] for t in from_results["tasks"]]
    assert long in [t["id"] for t in shown(repo, made.name)["tasks"]]
    assert shown(repo, made.name, "--task", long)["tasks"][0]["id"] == long
    # On a terminal, with what could change its display taken out.
    assert "Task q?xxx" in show(repo, made.name).output


def test_each_epoch_is_named_in_a_run_of_more_than_one(repo, gg_login):
    def twice(log: EvalLog) -> None:
        assert log.samples
        log.samples += [s.model_copy(update={"epoch": 2}) for s in log.samples]

    output = show(repo, rewritten(Path(run(repo)), "twice.eval", twice).name).output
    assert "Task 2, epoch 1: correct" in output
    assert "Task 2, epoch 2: correct" in output


def test_a_log_swapped_for_a_link_after_it_was_checked_isnt_read(repo, gg_login, monkeypatch, tmp_path_factory):
    log = Path(run(repo))
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "other.eval"
    shutil.copy(steps_log(repo, log), elsewhere)
    check = show_module.log_file

    def swapped(repo: Path, given: str) -> Path:
        file = check(repo, given)
        file.unlink()
        file.symlink_to(elsewhere)
        return file

    monkeypatch.setattr(show_module, "log_file", swapped)
    result = show(repo, log.name)
    assert result.exit_code == 1
    assert "The answer matches." not in result.output


def test_a_file_swapped_as_it_is_opened_isnt_read(tmp_path, monkeypatch):
    file, other = tmp_path / "a.eval", tmp_path / "b.eval"
    file.write_bytes(b"checked")
    other.write_bytes(b"swapped")
    with store.open_file(file) as f:
        assert f.read() == b"checked"
    opened = os.open

    def swapping(path, *args, **kwargs):
        os.replace(other, file)
        return opened(path, *args, **kwargs)

    monkeypatch.setattr(store.os, "open", swapping)
    with pytest.raises(OSError):
        store.open_file(file)
    monkeypatch.undo()
    link = tmp_path / "link.eval"
    link.symlink_to(file)
    with pytest.raises(OSError):
        store.open_file(link)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows doesn't allow control characters in file names")
def test_a_logs_name_is_shown_without_what_could_change_a_terminal(repo, gg_login):
    run(repo)
    (repo / ".gg-eval/logs/bad\x1b[2J.eval").write_bytes(b"not a zip")
    result = show(repo, "bad\x1b[2J.eval")
    assert result.exit_code == 1
    assert "\x1b" not in result.output
    assert "bad?[2J.eval can't be read as a log." in result.output


def test_an_agent_named_otherwise_than_gg_eval_names_it(repo, gg_login):
    def unnamed(log: EvalLog) -> None:
        assert log.eval.metadata
        log.eval.metadata["agent"] = "bot"

    found = shown(repo, rewritten(Path(run(repo)), "unnamed.eval", unnamed).name)
    assert (found["agent"], len(found["tasks"])) == (None, 3)


def test_a_tasks_models_are_capped(repo, gg_login):
    def many(log: EvalLog) -> None:
        assert log.samples
        for s in log.samples:
            s.model_usage = {f"provider/{n}-" + "m" * 300: ModelUsage(total_tokens=n) for n in range(30)}

    tokens = shown(repo, rewritten(Path(run(repo)), "many.eval", many).name)["tasks"][0]["tokens"]
    assert len(tokens) == show_module.MOST_MODELS
    assert all(len(name) <= show_module.MOST_NAME for name in tokens)


def test_a_task_larger_than_any_is_not_read(repo, gg_login, monkeypatch):
    log = run(repo)
    monkeypatch.setattr(show_module, "MOST_TASK_BYTES", 100)
    assert "can't be read as a log." in show(repo, log).output


class ZipMaker:
    """Writes a zip part by part, with a list of parts that can say what it likes, as a log made to do harm could."""

    def __init__(self) -> None:
        self.body = bytearray()
        self.records: list[tuple[bytes, int, int, int, int, int]] = []

    def add(self, name: str, data: bytes, *, method: int = 8, local_name: str | None = None) -> tuple:
        packed = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = packed.compress(data) + packed.flush() if method == 8 else data
        crc, at = zlib.crc32(data), len(self.body)
        local = (local_name or name).encode()
        self.body += struct.pack(
            "<4s5H3L2H", b"PK\x03\x04", 20, 0, method, 0, 0, crc, len(packed), len(data), len(local), 0
        )
        self.body += local + packed
        self.records.append((name.encode(), method, crc, len(packed), len(data), at))
        return self.records[-1]

    def alias(self, name: str, record: tuple) -> None:
        self.records.append((name.encode(), *record[1:]))

    def bytes(self) -> bytes:
        listed = b"".join(
            struct.pack("<4s6H3L5H2L", b"PK\x01\x02", 20, 20, 0, m, 0, 0, crc, cs, us, len(n), 0, 0, 0, 0, 0, at) + n
            for n, m, crc, cs, us, at in self.records
        )
        end = struct.pack(
            "<4s4H2LH", b"PK\x05\x06", 0, 0, len(self.records), len(self.records), len(listed), len(self.body), 0
        )
        return bytes(self.body) + listed + end


def remade(log: Path, name: str, make: Callable[[ZipMaker, dict[str, bytes]], None]) -> Path:
    """The run's log, its parts other than its tasks' kept, and its tasks' made by `make` from them."""
    from inspect_ai._util.zipfile import read_zip_member_bounded

    with zipfile.ZipFile(log) as z:
        parts = {n: read_zip_member_bounded(z, n, 10**9) for n in z.namelist()}
    maker = ZipMaker()
    for n, data in parts.items():
        if not n.startswith("samples/"):
            maker.add(n, data)
    make(maker, parts)
    made = log.with_name(name)
    made.write_bytes(maker.bytes())
    return made


def test_one_part_listed_as_many_tasks_is_turned_down(repo, gg_login):
    def aliased(maker: ZipMaker, parts: dict[str, bytes]) -> None:
        record = maker.add("samples/1_epoch_1.json", parts["samples/1_epoch_1.json"] + b" " * 100_000)
        for n in range(40):
            maker.alias(f"samples/x{n}_epoch_1.json", record)

    result = show(repo, remade(Path(run(repo)), "aliased.eval", aliased).name)
    assert result.exit_code == 1
    assert "aliased.eval can't be read as a log." in result.output


def test_a_part_named_otherwise_in_its_own_header_is_turned_down(repo, gg_login):
    def renamed(maker: ZipMaker, parts: dict[str, bytes]) -> None:
        for n, data in parts.items():
            if n.startswith("samples/"):
                maker.add(n, data, local_name="samples/other_epoch_1.json" if n == "samples/1_epoch_1.json" else None)

    made = remade(Path(run(repo)), "renamed.eval", renamed)
    assert shown(repo, made.name, "--task", "2")["tasks"][0]["id"] == "2"
    assert "renamed.eval can't be read as a log." in show(repo, made.name, "--task", "1").output


def test_a_log_that_unpacks_to_more_than_any_run_is_turned_down(repo, gg_login, monkeypatch):
    def padded(maker: ZipMaker, parts: dict[str, bytes]) -> None:
        sample = parts["samples/1_epoch_1.json"] + b" " * 100_000
        for n in range(40):
            maker.add(f"samples/{n}_epoch_1.json", sample.replace(b'"id":1', f'"id":{n}'.encode(), 1))

    made = remade(Path(run(repo)), "padded.eval", padded)
    assert len(shown(repo, made.name)["tasks"]) == 40
    monkeypatch.setattr(show_module, "MOST_READ_BYTES", 10 * 100_000)
    result = show(repo, made.name)
    assert result.exit_code == 1
    assert "padded.eval holds more than any run's log." in result.output
    # A task of it alone is less.
    assert shown(repo, made.name, "--task", "3")["tasks"][0]["id"] == "3"
    monkeypatch.setattr(show_module, "MOST_PARTS", 39)
    assert "padded.eval has more tasks than any run's log." in show(repo, made.name, "--task", "3").output


def asked(spec: dict) -> int | None:
    """The number in a question to the agent, or None for the grader's."""
    words = spec["prompt"].split()
    return int(words[2]) if spec["prompt"].startswith("What is") else None


def answered(spec: dict) -> str:
    """The grader's verdict, A for right, or the agent's answer, which is right."""
    n = asked(spec)
    return "A" if n is None else str(2 * n)


def claude_steps(spec: dict) -> list[dict]:
    """What a Claude Code agent does for a question, as its stream says: a search it may not make, and a file read."""
    if asked(spec) is None:
        return []
    where = f"/tmp/gg-login/{spec['workspace']}"
    search = {"type": "tool_use", "id": "t1", "name": "WebSearch", "input": {"query": "plus"}}
    read = {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": f"{where}/notes.md"}}
    blocked = {"type": "tool_result", "tool_use_id": "t1", "content": "Web search isn't allowed.", "is_error": True}
    notes = [{"type": "text", "text": f"{where}/notes.md: add them."}, {"type": "image", "source": {}}]
    return [
        {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "A plan."}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Let me look."}, search]}},
        {"type": "user", "message": {"content": [blocked]}},
        {"type": "assistant", "message": {"content": [read]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": notes}]}},
        {"type": "stream_event", "event": {"delta": "ignored"}},
    ]


def test_a_claude_code_agents_steps_and_the_graders_reply(repo, gg_login):
    gg_login.steps = claude_steps
    gg_login.answer = answered
    log = run(repo, "claude")
    first = shown(repo, log, "--task", "1")["tasks"][0]
    # What the eval saw and graded is the answer alone.
    assert (first["outcome"], first["answer"]["text"]) == ("correct", "2")
    assert first["score"]["grader_reply"] == {"text": "A", "cut": False}
    assert first["steps"] == [
        {
            "role": "assistant",
            "text": {"text": "Let me look.", "cut": False},
            "tool_calls": [{"name": "WebSearch", "arguments": {"text": '{"query": "plus"}', "cut": False}}],
        },
        {
            "role": "tool",
            "text": None,
            "tool": "WebSearch",
            "error": {"text": "Web search isn't allowed.", "cut": False},
        },
        {
            "role": "assistant",
            "text": None,
            "tool_calls": [{"name": "Read", "arguments": {"text": '{"file_path": "./notes.md"}', "cut": False}}],
        },
        {
            "role": "tool",
            "text": {"text": "./notes.md: add them.", "cut": False},
            "tool": "Read",
            "error": None,
        },
    ]
    assert first["steps_cut"] is False
    [sample] = [s for s in read_eval_log(log).samples or [] if s.id == 1]
    kept = sample.store["gg-eval:agent-steps"]
    assert (kept["cost_usd"], kept["usage"]["output_tokens"]) == (0.01, 2)
    # Nothing of where it ran, or of how the CLI was set up, or of its thinking.
    written = json.dumps(sample.store)
    assert "gg-login/" not in written and "apiKeySource" not in written and "A plan." not in written
    assert sample.messages[-1].text == "2"
    printed = show(repo, log, "--task", "1").output
    assert "  Grader: A\n" in printed
    # The steps, a line each.
    assert (
        "  Steps:\n"
        "    Agent: Let me look.\n"
        '    Calls WebSearch {"query": "plus"}\n'
        "    WebSearch failed: Web search isn't allowed.\n"
        '    Calls Read {"file_path": "./notes.md"}\n'
        "    Read: ./notes.md: add them.\n"
    ) in printed


def test_a_claude_code_agent_that_failed_still_has_its_steps(repo, gg_login):
    gg_login.steps = claude_steps
    gg_login.answer = lambda spec: {"error": "timeout", "message": "It took too long."} if asked(spec) else "A"
    first = shown(repo, run(repo, "claude"), "--task", "1")["tasks"][0]
    assert first["outcome"] == "error" and "It took too long." in first["error"]["text"]
    assert [s["role"] for s in first["steps"]] == ["assistant", "tool", "assistant", "tool"]


def test_a_claude_code_agents_steps_are_capped(repo, gg_login):
    def many(spec: dict) -> list[dict]:
        if asked(spec) is None:
            return []
        said = {"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 30_000}]}}
        return [said] * 600

    gg_login.steps = many
    gg_login.answer = answered
    log = run(repo, "claude")
    [sample] = [s for s in read_eval_log(log).samples or [] if s.id == 1]
    kept = sample.store["gg-eval:agent-steps"]
    # As many as the task's text allows.
    most = agent_steps.MOST_CHARS // 20_001
    assert (len(kept["steps"]), kept["cut"], len(kept["steps"][0]["text"])) == (most, True, 20_001)
    first = shown(repo, log, "--task", "1")["tasks"][0]
    assert first["steps_cut"] is True and first["steps"][0]["text"] == {"text": "x" * 20_000, "cut": True}


def test_steps_kept_in_a_log_are_checked_before_they_are_shown():
    assert show_module._did({"role": "tool", "tool": 3, "text": ["x"], "error": "yes"}) == {
        "role": "tool",
        "text": None,
        "tool": None,
        "error": None,
        "calls_cut": False,
    }
    assert show_module._did({"role": "system", "text": "hi", "tool_calls": [{"name": 1}, "x", {"name": "f"}]}) == {
        "role": "assistant",
        "text": {"text": "hi", "cut": False},
        "tool_calls": [{"name": "f", "arguments": None}],
        "calls_cut": False,
    }


def test_a_claude_code_agents_answer_is_shown_as_its_steps_are(repo, gg_login):
    gg_login.answer = lambda spec: f"2, from /tmp/gg-login/{spec['workspace']}/sum" if asked(spec) else "A"
    log = run(repo, "claude")
    [first] = shown(repo, log, "--task", "1")["tasks"]
    assert first["answer"] == {"text": "2, from ./sum", "cut": False}
    # The scorer had the answer as the agent gave it.
    [sample] = [s for s in read_eval_log(log).samples or [] if s.id == 1]
    assert sample.output.completion.startswith("2, from /tmp/gg-login/gg-eval-")


def recorded_log(log: Path, record: dict | None = None, explanation: str | None = None, reply: str = "") -> Path:
    """The run's log with what a Claude Code agent did on the first task, or its grader's reason and reply, made up."""
    from gg_eval.agent_steps import AGENT_STEPS

    read = read_eval_log(str(log))
    sample = next(x for x in read.samples or [] if x.id == 1)
    if record is not None:
        sample.store[AGENT_STEPS] = record
    score = next(iter((sample.scores or {}).values()))
    score.explanation, score.metadata = explanation, {"grader_response": reply}
    made = log.with_name("made.eval")
    write_eval_log(read, str(made))
    return made


def test_steps_left_out_of_what_is_shown_are_said_to_be(repo, gg_login):
    log = Path(run(repo))
    # A log from before the recording had its limits holds more calls, and steps, than it keeps now.
    calls = [{"name": "Read", "arguments": "{}"}] * 51
    many = recorded_log(log, {"steps": [{"role": "assistant", "text": "t", "tool_calls": calls}], "cut": False})
    [first] = shown(repo, str(many), "--task", "1")["tasks"]
    assert (len(first["steps"][0]["tool_calls"]), first["steps_cut"], first["steps_recorded"]) == (50, True, True)
    assert first["steps_not_kept"] is False
    assert "    Some steps in the log aren't shown here.\n" in show(repo, str(many), "--task", "1").output
    steps = [{"role": "tool", "tool": "x" * 101, "text": "t", "error": False}] * 501
    many = recorded_log(log, {"steps": steps, "cut": False})
    [first] = shown(repo, str(many), "--task", "1")["tasks"]
    assert (len(first["steps"]), first["steps_cut"], first["steps"][0]["tool"]) == (500, True, "tool")
    # A first step larger than a task can show is shown in part.
    calls = [{"name": "Read", "arguments": "x" * 30_000}] * 50
    large = recorded_log(log, {"steps": [{"role": "assistant", "text": "t", "tool_calls": calls}], "cut": False})
    [first] = shown(repo, str(large), "--task", "1")["tasks"]
    assert first["steps_cut"] is True and len(first["steps"]) == 1
    assert first["steps"][0]["text"]["text"] == "t" and 0 < len(first["steps"][0]["tool_calls"]) < 50


def test_steps_that_werent_kept_are_told_apart_from_those_not_shown(repo, gg_login):
    log = Path(run(repo))
    cut = recorded_log(log, {"steps": [{"role": "assistant", "text": "t", "tool_calls": []}], "cut": True})
    [first] = shown(repo, str(cut), "--task", "1")["tasks"]
    assert (first["steps_cut"], first["steps_not_kept"]) == (False, True)
    printed = show(repo, str(cut), "--task", "1").output
    assert "    gg-eval didn't keep some of the agent's steps, past its limits.\n" in printed
    assert "aren't shown here" not in printed


def test_the_graders_reply_without_where_it_ran(repo, gg_login):
    gg_login.answer = lambda spec: f"A, from {Path.home()}/notes"
    log = run(repo)
    [first] = shown(repo, log, "--task", "1")["tasks"]
    assert first["score"]["grader_reply"] == {"text": "A, from ~/notes", "cut": False}
    # An explanation of nothing isn't one, and doesn't hide the reply.
    made = recorded_log(Path(log), explanation="  ", reply="B")
    [first] = shown(repo, str(made), "--task", "1")["tasks"]
    assert (first["score"]["explanation"], first["score"]["grader_reply"]) == (None, {"text": "B", "cut": False})
    assert "  Grader: B\n" in show(repo, str(made), "--task", "1").output
