"""What a Claude Code agent did, as it is recorded from its stream."""

import json
import math

import pytest

from gg_eval import agent_steps
from gg_eval.agent_steps import MOST_CALLS, MOST_STEPS, MOST_TEXT, Paths, Steps

MAC = "/private/var/folders/ab/xyz/T/gg-login/gg-eval-1"
WINDOWS = "C:\\Users\\Jane Doe\\AppData\\Local\\Temp\\gg-login\\gg-eval-3"


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        # As the system has it, or without macOS's /private.
        (f"{MAC}/a.md", "./a.md"),
        ("/var/folders/ab/xyz/T/gg-login/gg-eval-1/a.md", "./a.md"),
        # In JSON, with its slashes escaped, and in a URL.
        (json.dumps(f"{MAC}/a.md").replace("/", "\\/"), '".\\/a.md"'),
        ("file://%2Fvar%2Ffolders%2Fab%2Fxyz%2FT%2Fgg-login%2Fgg-eval-1%2Fa.md", "file://.%2Fa.md"),
        # The folder that holds it, and a path cut short at its start.
        ("/var/folders/ab/xyz/T/gg-login/other.log", "../other.log"),
        ("ls .../T/gg-login/gg-eval-1/b", "ls ./b"),
        # The home folder, wherever it is named, and only that folder.
        ("/Users/Jane Doe/notes.txt", "~/notes.txt"),
        ("/Users/Jane Doe2/notes.txt", "/Users/Jane Doe2/notes.txt"),
    ],
)
def test_the_folders_are_left_out_however_they_are_written(said, shown):
    assert Paths("gg-eval-1", MAC, home="/Users/Jane Doe")(said) == shown


def test_a_folder_under_home_written_from_home():
    paths = Paths("gg-eval-2", "/Users/jane/.gg-login/gg-eval-2", home="/Users/jane")
    assert paths("~/.gg-login/gg-eval-2/c $HOME/.gg-login/gg-eval-2/d ${HOME}/x") == "./c ./d ${HOME}/x"


def test_windows_paths_with_spaces():
    paths = Paths("gg-eval-3", WINDOWS, home="C:\\Users\\Jane Doe")
    assert paths(json.dumps({"path": f"{WINDOWS}\\x.md"})) == json.dumps({"path": ".\\x.md"})
    assert paths(WINDOWS.replace("\\", "/") + "/x.md") == "./x.md"
    assert paths("C:\\Users\\Jane Doe\\Desktop and C:/Users/Jane Doe/Music") == "~\\Desktop and ~/Music"


def steps(*lines: dict, folder: str = MAC) -> dict:
    kept: list[dict] = []
    recorder = Steps("gg-eval-1", kept.append)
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


def test_a_text_is_cut_after_its_paths_are_left_out():
    # Each path, left out, is much shorter: what follows them is kept.
    record = steps(said(text(f"{MAC}/f " * 1000)))
    assert record["steps"][0]["text"] == "./f " * 1000
    # And a text cut just after a path never ends in part of it.
    long = steps(said(text("x" * (MOST_TEXT - 3) + f"{MAC}/end")))["steps"][0]["text"]
    assert long == "x" * (MOST_TEXT - 3) + "./en"
    assert len(long) == MOST_TEXT + 1


def test_a_tools_name_is_a_plain_name_or_tool():
    record = steps(
        said(
            call(f"{MAC}/run", id_="a"), call("x" * 101, id_="b"), call("mcp__notes__read", id_="c"), call(3, id_="d")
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
