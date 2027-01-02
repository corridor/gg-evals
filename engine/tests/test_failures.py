import asyncio
import json
import sys
from dataclasses import replace

import pytest
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_evals.simpleqa.scorer import simpleqa_scorer
from typer.testing import CliRunner

from gg_eval import first_tasks
from gg_eval import run as run_module
from gg_eval.agents import for_an_error
from gg_eval.cli import app
from gg_eval.failures import IN_THE_AGENT, MOST_FAILURES, end_of, grouped, plain, why
from gg_eval.first_tasks import TASKS_AT_ONCE, FirstTasks

FRAMES = """Traceback (most recent call last):
  File "/gg_eval/python_runner.py", line 80, in main
    text = ask_function(target, question)
  File "/repo/bot.py", line 3, in answer
    return cast(BaseChatModel, init_chat_model(model))
                               ~~~~~~~~~~~~~~~^^^^^^^
"""


def said_of(raised: str) -> str:
    return why(f"bot failed:\n{FRAMES}{raised}", "bot").reason


# As the libraries themselves say it.
@pytest.mark.parametrize(
    ("raised", "reason"),
    [
        (
            "openai.OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_key`,"
            " or set the `OPENAI_API_KEY` or `OPENAI_ADMIN_KEY` environment variable.",
            "OPENAI_API_KEY isn't set.",
        ),
        (
            "openai.OpenAIError: The api_key client option must be set either by passing api_key to the client or by"
            " setting the OPENAI_API_KEY environment variable\nDuring task with name 'model' and id '1a2b'",
            "OPENAI_API_KEY isn't set.",
        ),
        (
            "TypeError: Anthropic authentication failed: no API key or authorization credentials were provided. Set the"
            " ANTHROPIC_API_KEY environment variable, pass api_key=..., or set LANGSMITH_GATEWAY_API_KEY.",
            "ANTHROPIC_API_KEY isn't set.",
        ),
        (
            "pydantic_core._pydantic_core.ValidationError: 1 validation error for ChatGoogleGenerativeAI\n"
            "  Value error, API key required for Gemini Developer API. Provide api_key parameter or set GOOGLE_API_KEY/"
            "GEMINI_API_KEY environment variable. [type=value_error, input_value={}, input_type=dict]\n"
            "    For further information visit https://errors.pydantic.dev/2.14/v/value_error",
            "GOOGLE_API_KEY isn't set.",
        ),
        ("KeyError: 'TAVILY_API_KEY'", "TAVILY_API_KEY isn't set."),
        ("KeyError: 'TAVILY_API_KEY'\nDuring task with name 'model' and id '1a2b'", "TAVILY_API_KEY isn't set."),
        ("RuntimeError: MY_SERVICE_TOKEN environment variable is not set", "MY_SERVICE_TOKEN isn't set."),
        (
            'TypeError: "Could not resolve authentication method. Expected one of api_key, auth_token, or credentials'
            ' to be set."',
            "there is no API key for its model.",
        ),
        (
            "openai.AuthenticationError: Error code: 401 - {'error': {'message': 'Incorrect API key provided:"
            " [OPENAI_API_KEY]. You can find your API key at https://example.com.', 'code': 'invalid_api_key'}}",
            "OPENAI_API_KEY was turned down.",
        ),
        (
            "anthropic.AuthenticationError: Error code: 401 - {'type': 'error', 'error': {'type':"
            " 'authentication_error', 'message': 'invalid x-api-key'}}",
            "its API key was turned down.",
        ),
        (
            "anthropic.AuthenticationError: Error code: 401 - {'type': 'error', 'error': {'type':"
            " 'authentication_error', 'message': 'x-api-key header is required'}}",
            "there is no API key for its model.",
        ),
        (
            "ImportError: Initializing ChatOpenAI requires the langchain-openai package. Please install it with `pip"
            " install langchain-openai`",
            "the Python package langchain-openai isn't installed.",
        ),
        ("ModuleNotFoundError: No module named 'tools.search'", "Python can't find the module tools.search."),
        (
            "openai.NotFoundError: Error code: 404 - {'error': {'message': 'The model `gpt-0` does not exist or you do"
            " not have access to it.', 'code': 'model_not_found'}}",
            "the model gpt-0 doesn't exist, or its API key isn't allowed to use it.",
        ),
        (
            "anthropic.NotFoundError: Error code: 404 - {'type': 'error', 'error': {'type': 'not_found_error',"
            " 'message': 'model: claude-none'}}",
            "the model claude-none doesn't exist, or its API key isn't allowed to use it.",
        ),
        (
            "openai.APITimeoutError: Request timed out.",
            "something it called took too long to answer (APITimeoutError: Request timed out.).",
        ),
        # Any other is shown and not explained.
        ("app.errors.Refused: Not on a Sunday.\nTry on Monday.", "Refused: Not on a Sunday."),
        ("ValueError: [OPENAI_API_KEY] is odd", "ValueError: [OPENAI_API_KEY] is odd"),
        ("RuntimeError: OPENAI_API_KEY is set twice", "RuntimeError: OPENAI_API_KEY is set twice"),
        ("LookupError: The model 'User' was not found", "LookupError: The model 'User' was not found"),
        ("KeyError: 'messages'", "KeyError: 'messages'"),
        ("AssertionError", "AssertionError"),
    ],
)
def test_the_reason_is_what_the_error_itself_says(raised, reason):
    assert said_of(raised) == f"Your agent stopped with an error: {reason}"


def test_says_whose_problem_it_is_and_what_to_do():
    missing = why(f"bot failed:\n{FRAMES}KeyError: 'OPENAI_API_KEY'", "bot")
    assert missing.help and missing.help.startswith("Set OPENAI_API_KEY in your environment")
    assert "Your agent's own code can't use a key added in the app." in missing.help
    assert why(f"bot failed:\n{FRAMES}ValueError: odd", "bot").help == IN_THE_AGENT


def test_the_error_is_the_last_one_raised():
    chained = "KeyError: 'OPENAI_API_KEY'\n\nDuring handling of the above exception, another exception occurred:\n\n"
    assert said_of(f"{chained}{FRAMES}ValueError: no luck").endswith("ValueError: no luck")
    ending = f"Exception ignored in: <function Loop.__del__>\n{FRAMES}RuntimeError: Event loop is closed"
    assert said_of(f"ValueError: no luck\n{ending}").endswith("ValueError: no luck")


def test_an_error_inside_a_group_is_the_reason():
    async def fail():
        async with asyncio.TaskGroup() as group:
            group.create_task(asyncio.sleep(0))
            raise ValueError("no luck")

    import traceback

    try:
        asyncio.run(fail())
    except ExceptionGroup:
        printed = traceback.format_exc()
    assert why(f"bot failed:\n{printed}", "bot").reason.endswith("error: ValueError: no luck")


@pytest.mark.parametrize(
    ("model", "said", "reason"),
    [
        (
            "openai/gpt-4.1",
            "Error code: 401 - Incorrect API key provided: key_ABCD********WXYZ.",
            "OpenAI didn't accept your API key.",
        ),
        (
            "openai/gpt-4.1",
            "The model `gpt-4.1` does not exist or you do not have access to it.",
            "Your OpenAI API key can't use gpt-4.1.",
        ),
        (
            "openai/gpt-4.1",
            "The model `gpt-4.1` has been deprecated, learn more here: https://example.com",
            "Your OpenAI API key can't use gpt-4.1.",
        ),
        (
            "anthropic/claude-none",
            "authentication_error: invalid x-api-key",
            "Anthropic didn't accept your API key.",
        ),
        (
            "openai-api/box/m",
            "Incorrect API key provided",
            "openai-api/box/m didn't accept its API key.",
        ),
    ],
)
def test_a_refusal_of_the_model_an_agent_was_put_on_says_whether_it_is_the_key(model, said, reason):
    failure = why(f"{model} didn't answer the agent: {said}", "bot")
    assert failure.reason == reason and failure.setup
    assert "hoose another" in (failure.help or "")


def test_what_gg_eval_says_of_an_agent_isnt_put_on_its_code():
    raised = FRAMES.partition('  File "/repo')[0] + "TypeError: bot:answer returned int, not text"
    failure = why(f"bot failed:\n{raised}", "bot")
    assert failure.reason == "gg-eval couldn't run your agent: TypeError: bot:answer returned int, not text"
    assert failure.help and "gg-eval.yaml" in failure.help


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            "bot took longer than 600 seconds to answer.",
            "Your agent took longer than 10 minutes to answer, so gg-eval stopped it.",
        ),
        ("bot failed:\n", "Your agent stopped without saying why."),
        ("bot stopped:\nloading\nSegmentation fault", "Your agent stopped with an error: Segmentation fault"),
        ("bot couldn't start: [Errno 2] No such file", "Your agent couldn't start: [Errno 2] No such file"),
        # Not the agent's, so nothing is said of it.
        ("Claude Code: Usage limit reached", "Claude Code: Usage limit reached"),
        ("The grader's reply had no verdict.", "The grader's reply had no verdict."),
    ],
)
def test_other_ways_to_fail(error, reason):
    assert why(error, "bot").reason == reason


@pytest.mark.parametrize(
    ("logged", "text"),
    [
        (repr(run_module.DatasetError("Can't get it.")), "Can't get it."),
        ("AgentError('bot failed:\\nTraceback\\n  File \"x\"')", 'bot failed:\nTraceback\n  File "x"'),
        (repr(ValueError("odd")), "ValueError: odd"),
        (repr(FileNotFoundError(2, "No such file")), "FileNotFoundError: No such file"),
        (repr(TimeoutError()), "TimeoutError"),
        # As lines end on Windows.
        ("AgentError('bot failed:\\r\\nValueError: odd')", "bot failed:\nValueError: odd"),
        # Not one, or cut short.
        ("AgentError('bot failed", "AgentError('bot failed"),
        ("print(this)", "print(this)"),
        ("A(" + "(" * 5000 + ")", "A(" + "(" * 5000 + ")"),
        ("An error.", "An error."),
    ],
)
def test_an_error_is_never_shown_as_python_shows_it(logged, text):
    assert plain(logged) == text


def test_the_start_of_a_long_error_is_kept():
    printed = f"{FRAMES}ValueError: no luck {'x' * 5000}"
    kept = '  File "/repo/bot.py", line 3, in answer\nValueError: no luck xxx'
    assert end_of(printed, 2000).startswith(kept) and len(end_of(printed, 2000)) == 2000
    assert end_of(printed, 2000).endswith("x … [cut]")
    # Also past what is looked through for secrets.
    long = for_an_error(f"{'printed ' * 1000}\n{FRAMES}ValueError: no luck {'x' * 300_000}\n", None)
    assert long.startswith(kept) and long.endswith("x … [cut]")
    assert end_of("x" * 5000 + FRAMES + "ValueError: odd", 2000).endswith("ValueError: odd")


@pytest.mark.parametrize("more", [1500, 1800, 5000])
def test_the_reason_of_a_long_error_isnt_its_last_line(more):
    # Cut before the code of the last frame, inside it, and in the error.
    error = f"RuntimeError: MADE_UP_API_KEY isn't set.\n{'x' * more}\nSee the docs."
    failure = why(f"bot failed:\n{end_of(FRAMES + error, 1900)}", "bot")
    assert failure.setup and failure.reason == "Your agent stopped with an error: MADE_UP_API_KEY isn't set."


def test_failures_are_grouped_by_why():
    no_key, odd = f"bot failed:\n{FRAMES}KeyError: 'A_KEY'", f"bot failed:\n{FRAMES}ValueError: odd"
    first, second = grouped([no_key, odd, no_key], "bot")
    assert (first["tasks"], first["error"]) == (2, no_key) and second["tasks"] == 1
    assert len(grouped([f"error {n}" for n in range(100)], "bot")) == MOST_FAILURES


# Made up for these tests: the eval's own questions must not be in this repository.
def small_eval(_grader: str | None) -> Task:
    samples = [Sample(input=f"What is {n} plus {n}?", target=str(n + n), id=n) for n in range(1, 13)]
    return Task(dataset=MemoryDataset(samples), scorer=simpleqa_scorer())


@pytest.fixture
def repo(tmp_path, monkeypatch, clis):
    monkeypatch.setitem(
        run_module.TASKS, "simpleqa_verified", replace(run_module.TASKS["simpleqa_verified"], task=small_eval)
    )
    monkeypatch.delenv("MADE_UP_API_KEY", raising=False)
    # A file for each question that it is asked.
    (tmp_path / "bot.py").write_text("""
import glob, os, time
def ask(q):
    n = int(q.split()[2])
    open(f"asked-{n}", "x").close()
    return n
def keyless(q):
    ask(q)
    return os.environ["MADE_UP_API_KEY"]
def often_keyless(q):
    return "4" if ask(q) % 3 == 0 else os.environ["MADE_UP_API_KEY"]
def late(q):
    # The first to get here answers only once more than the first four have been asked.
    ask(q)
    try:
        open("late", "x").close()
    except FileExistsError:
        return os.environ["MADE_UP_API_KEY"]
    for _ in range(200):
        if len(glob.glob("asked-*")) > 5:
            break
        time.sleep(0.05)
    return "4"
def odd(q):
    ask(q)
    raise ValueError("odd")
""")
    agents = [
        f"  - {{name: {name}, type: python, entry: 'bot:{name}', python: '{sys.executable}'}}\n"
        for name in ("keyless", "often_keyless", "odd", "late")
    ]
    (tmp_path / "gg-eval.yaml").write_text("agents:\n" + "".join(agents))
    return tmp_path


def gg_eval(repo, *args):
    return CliRunner().invoke(app, [*args, "--repo", str(repo)])


def ran(repo, agent):
    return json.loads(gg_eval(repo, "run", "simpleqa_verified", "--agent", agent, "--full", "--json").stdout)


def asked(repo) -> int:
    return len([*repo.glob("asked-*")])


def test_a_run_stops_once_its_first_tasks_all_lack_the_same_key(repo, clis):
    run = ran(repo, "keyless")
    assert asked(repo) == len(run["errors"]) == len(run["tasks"]) == TASKS_AT_ONCE
    assert (run["graded"], run["not_run"]) == (0, 12 - TASKS_AT_ONCE)
    [failure] = run["failures"]
    assert failure["reason"] == "Your agent stopped with an error: MADE_UP_API_KEY isn't set."
    assert failure["tasks"] == TASKS_AT_ONCE
    assert "Traceback" in failure["error"] and "AgentError" not in failure["error"]
    assert clis.runs == []
    # Kept as it was, and the same when its log is read instead.
    assert json.loads(gg_eval(repo, "results", "--json").stdout) == [run]
    for kept in (repo / ".gg-eval/results").iterdir():
        kept.unlink()
    assert json.loads(gg_eval(repo, "results", "--json").stdout) == [run]


@pytest.mark.parametrize("agent", ["often_keyless", "odd"])
def test_no_other_run_is_stopped(repo, clis, agent):
    run = ran(repo, agent)
    assert asked(repo) == len(run["tasks"]) == 12 and run["not_run"] == 0


def test_a_run_that_failed_says_why_and_nothing_of_a_score(repo, clis):
    result = gg_eval(repo, "run", "simpleqa_verified", "--agent", "keyless", "--full")
    assert result.exit_code == 1
    assert result.stdout.startswith("No score, as no task was graded.\nTokens: ")
    assert result.stderr == (
        "4 tasks failed and were not graded. As they all failed the same way, gg-eval didn't start the other 8.\n\n"
        "Your agent stopped with an error: MADE_UP_API_KEY isn't set.\n"
        "Set MADE_UP_API_KEY in your environment or in the .env that your"
        " agent reads, then run again. Your agent's own code can't use a key added in the app.\n\n`gg-eval show` with"
        " the log above has each task's whole error.\n"
    )
    assert "no score, 4 failed" in gg_eval(repo, "results").stdout


def test_show_has_the_reason_and_the_whole_error(repo, clis):
    log = ran(repo, "odd")["log"]
    [task, *_] = json.loads(gg_eval(repo, "show", log, "--json").stdout)["tasks"]
    assert task["failure"] == {"reason": "Your agent stopped with an error: ValueError: odd", "help": IN_THE_AGENT}
    assert task["error"]["text"].startswith("odd failed:\nTraceback (most recent call last):\n")
    shown = gg_eval(repo, "show", log).stdout
    assert "  Your agent stopped with an error: ValueError: odd\n" in shown and "AgentError" not in shown


NO_KEY = f"bot failed:\n{FRAMES}KeyError: 'A_KEY'"


def test_the_next_task_waits_only_while_the_first_ones_may_all_fail(monkeypatch):
    async def go(*heard: str | None) -> bool:
        """Whether a fifth task is started, once the first four have ended so."""
        first = FirstTasks("bot")
        for n in range(TASKS_AT_ONCE):
            assert await first.schedule_sample(n, 1) is None
        first.tell((0, 1), heard[0])
        fifth = asyncio.create_task(first.schedule_sample(TASKS_AT_ONCE, 1))
        await asyncio.sleep(0.05)
        assert fifth.done() is (heard[0] is None)
        for n, error in enumerate(heard[1:], 1):
            first.tell((n, 1), error)
        return await asyncio.wait_for(fifth, 5) is None

    assert not asyncio.run(go(*[NO_KEY] * TASKS_AT_ONCE))
    assert asyncio.run(go(None, *[NO_KEY] * 3))
    assert asyncio.run(go(NO_KEY, None))
    assert asyncio.run(go(NO_KEY, NO_KEY.replace("A_KEY", "B_KEY")))
    # One that is never heard of doesn't hold the rest for good.
    monkeypatch.setattr(first_tasks, "HOLD_S", 0.2)
    assert asyncio.run(go(NO_KEY))


def test_only_the_first_tasks_decide_and_only_once(monkeypatch):
    monkeypatch.setattr(first_tasks, "HOLD_S", 0.05)

    async def after(heard: int) -> FirstTasks:
        """Once so many of the first four have ended without the key, and the fifth was let in or left out."""
        first = FirstTasks("bot")
        for n in range(TASKS_AT_ONCE):
            await first.schedule_sample(n, 1)
        for n in range(heard):
            first.tell((n, 1), NO_KEY)
        assert (await first.schedule_sample(4, 1) is None) is (heard < TASKS_AT_ONCE)
        return first

    async def go() -> None:
        # The wait ran out, so neither the fifth task nor the last of the first four can stop the run any more.
        first = await after(3)
        for n in (4, 3):
            first.tell((n, 1), NO_KEY)
            assert not first.stopped and await first.schedule_sample(5, 1) is None
        # One of the first ended unheard, before any other, so a fifth was let in. It doesn't stand in for that one.
        first = await after(0)
        for n in (1, 2, 3, 4):
            first.tell((n, 1), NO_KEY)
        assert not first.stopped
        # And once stopped, it stays so, whatever is said.
        first = await after(4)
        for n in (0, 4):
            first.tell((n, 1), None)
            first.tell((n, 1), "The customer's model gave no answer.")
            assert first.stopped and await first.schedule_sample(5, 1)

    asyncio.run(go())


def test_a_late_answer_is_graded_after_the_wait_ran_out(repo, clis, monkeypatch):
    monkeypatch.setattr(first_tasks, "HOLD_S", 0.05)
    run = ran(repo, "late")
    assert asked(repo) == len(run["tasks"]) == 12 and run["not_run"] == 0
    assert (run["graded"], len(run["errors"])) == (1, 11)
