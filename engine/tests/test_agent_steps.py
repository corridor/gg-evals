"""What a Claude Code agent did, as it is recorded from its stream."""

import json
import math

import pytest

from gg_eval import agent_steps
from gg_eval.agent_steps import MOST_CALLS, MOST_NAME, MOST_STEPS, MOST_TEXT, Paths, Steps

FOLDER = "/tmp/runs/gg-eval-1"
WINDOWS = "C:\\Users\\Jane Doe\\AppData\\Local\\Temp\\runs\\gg-eval-3"


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        (f"{FOLDER}/a.md", "./a.md"),
        (f"cd {FOLDER}", "cd ."),
        (f"{FOLDER}\\a.md", ".\\a.md"),
        ("/Users/Jane Doe/notes.txt", "~/notes.txt"),
        # Only the folder itself, not one whose name starts the same way.
        ("/tmp/runs/gg-eval-1-backup/foo", "/tmp/runs/gg-eval-1-backup/foo"),
        ("/Users/Jane Doe2/notes.txt", "/Users/Jane Doe2/notes.txt"),
        # Only as it is written: in JSON with its slashes escaped, it stays.
        (f"{FOLDER}/a.md".replace("/", "\\/"), f"{FOLDER}/a.md".replace("/", "\\/")),
    ],
)
def test_the_folders_are_written_short(said, shown):
    assert Paths(FOLDER, home="/Users/Jane Doe")(said) == shown


def test_a_folder_named_like_the_start_of_another_is_left_as_it_is():
    paths = Paths("/tmp/runs", home="/Users/jane")
    assert paths("/tmp/runs-backup/foo /tmp/runs/foo /tmp/runs") == "/tmp/runs-backup/foo ./foo ."


def test_windows_paths_with_spaces():
    paths = Paths(WINDOWS, home="C:\\Users\\Jane Doe")
    assert paths(f"{WINDOWS}\\x.md") == ".\\x.md"
    assert paths(json.dumps({"path": f"{WINDOWS}\\x.md"})) == json.dumps({"path": ".\\x.md"})
    assert paths("C:\\Users\\Jane Doe\\Desktop and C:\\Users\\Jane Doe") == "~\\Desktop and ~"


def test_a_folder_at_the_top_is_left_as_it_is():
    assert Paths("/", home="/")("/a /b") == "/a /b"


def test_a_long_text_takes_little_time():
    # As many places that start like the folder as there can be.
    assert Paths(FOLDER, home="/Users/jane")("/tmp/runs/gg-eval-" * 200_000 + FOLDER) == (
        "/tmp/runs/gg-eval-" * 200_000 + "."
    )


def steps(*lines: dict, folder: str = FOLDER) -> dict:
    kept: list[dict] = []
    recorder = Steps(kept.append)
    recorder.add({"type": "system", "subtype": "init", "cwd": folder})
    for line in lines:
        recorder.add(line)
    return kept[-1] if kept else recorder.record


def said(*blocks: object) -> dict:
    return {"type": "assistant", "message": {"content": list(blocks)}}


def results(*blocks: object) -> dict:
    return {"type": "user", "message": {"content": list(blocks)}}


def text(value: object) -> dict:
    return {"type": "text", "text": value}


def call(name: object, given: object = None, id_: str = "t1") -> dict:
    return {"type": "tool_use", "id": id_, "name": name, "input": {} if given is None else given}


def test_a_text_is_cut_after_its_paths_are_written_short():
    # Each path, written short, is much shorter: what follows them is kept.
    record = steps(said(text(f"{FOLDER}/f " * 1000)))
    assert record["steps"][0]["text"] == "./f " * 1000
    # And a text cut just after a path never ends in part of it.
    long = steps(said(text("x" * (MOST_TEXT - 3) + f"{FOLDER}/end")))["steps"][0]["text"]
    assert long == "x" * (MOST_TEXT - 3) + "./en"
    assert len(long) == MOST_TEXT + 1


def test_a_tools_name_is_a_plain_name_or_tool():
    record = steps(
        said(
            call(f"{FOLDER}/run", id_="a"),
            call("x" * 101, id_="b"),
            call("mcp__notes__read", id_="c"),
            call(3, id_="d"),
        ),
        results(
            {"type": "tool_result", "tool_use_id": "a", "content": "done"},
            {"type": "tool_result", "tool_use_id": "d", "content": "done"},
        ),
    )
    assert [c["name"] for c in record["steps"][0]["tool_calls"]] == ["tool", "tool", "mcp__notes__read"]
    # The name of a call that wasn't kept isn't known.
    assert [(s["tool"], s["text"]) for s in record["steps"][1:]] == [("tool", "done"), (None, "done")]


def test_only_text_tool_calls_and_tool_results_are_kept():
    record = steps(
        said({"type": "thinking", "thinking": "A plan."}, {"type": "thinking", "text": "B"}, "x", text(3)),
        said(call("Read", "not a dict")),
        results(
            {
                "type": "tool_result",
                "tool_use_id": "t1",
                "content": [text("a"), {"type": "image", "source": {}}, text(5), {"type": "thinking", "text": "c"}],
            },
            {"type": "tool_result", "tool_use_id": "t1", "content": {"type": "text", "text": "d"}},
            {"type": "request", "text": "e"},
        ),
    )
    assert [(s["role"], s["text"]) for s in record["steps"]] == [("tool", "a")]


def test_calls_steps_and_the_tasks_text_are_capped():
    many = steps(said(*(call("Read", id_=str(n)) for n in range(MOST_CALLS + 10))))
    assert (len(many["steps"][0]["tool_calls"]), many["cut"]) == (MOST_CALLS, True)
    record = steps(*(said(text("y" * MOST_TEXT)) for _ in range(150)))
    assert (len(record["steps"]), record["cut"]) == (agent_steps.MOST_CHARS // MOST_TEXT, True)
    record = steps(*(said(text("z")) for _ in range(MOST_STEPS + 1)))
    assert (len(record["steps"]), record["cut"]) == (MOST_STEPS, True)


def test_only_counts_that_could_be_one_are_kept():
    usage = {
        "input_tokens": 3,
        "output_tokens": math.inf,
        "cache_read_input_tokens": -1,
        "cache_creation_input_tokens": 10**13,
        "made_up_tokens": 5,
    }
    record = steps({"type": "result", "total_cost_usd": math.nan, "usage": usage})
    assert (record["cost_usd"], record["usage"]) == (None, {"input_tokens": 3})
    record = steps({"type": "result", "total_cost_usd": 0.25, "usage": {"output_tokens": True}})
    assert (record["cost_usd"], record["usage"]) == (0.25, None)


def test_a_count_too_large_for_a_float_is_dropped():
    record = steps(
        {"type": "result", "total_cost_usd": 10**401, "usage": {"input_tokens": 10**401, "output_tokens": 2}}
    )
    assert (record["cost_usd"], record["usage"]) == (None, {"output_tokens": 2})


def test_a_folder_that_cant_be_written_as_utf_8():
    record = steps(said(text("/tmp/\ud800/a")), folder="/tmp/\ud800")
    assert record["steps"][0]["text"] == "./a"


def test_the_final_answer_is_kept_with_its_folders_written_short():
    record = steps({"type": "result", "result": f"See {FOLDER}/out.md", "usage": {}})
    assert record["answer"] == "See ./out.md"
    assert steps({"type": "result", "result": 3})["answer"] is None


def test_a_long_tool_name_is_cut_as_it_is_read():
    recorder = Steps(lambda record: None)
    recorder.add(said(call("x" * 1_000_000, id_="i" * 1_000_000)))
    assert [len(name) for name in recorder.tools.values()] == [len("tool")]
    assert [len(key) for key in recorder.tools] == [MOST_NAME]


def test_tool_names_count_towards_the_tasks_text():
    recorder = Steps(lambda record: None)
    recorder.add(said(call("Read", {}, id_="a")))
    recorder.add(results({"type": "tool_result", "tool_use_id": "a", "content": "abc"}))
    # The call's name and arguments, then the result's text and the name of its tool.
    assert recorder.chars == len("Read") + len("{}") + len("abc") + len("Read")
