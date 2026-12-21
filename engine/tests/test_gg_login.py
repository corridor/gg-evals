"""Claude Code's and Codex's answers, as gg-login passes them on."""

import math
import os
from pathlib import Path

import anyio
import pytest

from gg_eval.gg_login import GgLoginError, _claude_answer, _codex_answer, ask


def claude(usage: object) -> list[dict]:
    return [{"type": "result", "result": "A", "usage": usage}]


def codex(usage: object) -> list[dict]:
    return [
        {"type": "item.completed", "item": {"type": "agent_message", "text": "A"}},
        {"type": "turn.completed", "usage": usage},
    ]


@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": -5, "output_tokens": 2},
        {"input_tokens": 10**401, "output_tokens": 2},
        {"input_tokens": math.inf, "output_tokens": 2},
        {"input_tokens": "3", "output_tokens": 2},
        {"input_tokens": True, "output_tokens": 2},
        "lots",
    ],
)
def test_counts_that_cant_be_counts_leave_the_usage_out(usage):
    claude_answer, codex_answer = _claude_answer(claude(usage)), _codex_answer(codex(usage))
    assert claude_answer is not None and codex_answer is not None
    assert (claude_answer.text, claude_answer.usage, codex_answer.usage) == ("A", None, None)


def test_more_cached_tokens_than_were_sent_leave_codexs_usage_out():
    answer = _codex_answer(codex({"input_tokens": 3, "cached_input_tokens": 10, "output_tokens": 2}))
    assert answer is not None and answer.usage is None


def test_counts_that_could_be_counts_are_added_up():
    answer = _claude_answer(claude({"input_tokens": 3, "output_tokens": 2, "cache_read_input_tokens": 10}))
    assert answer is not None and answer.usage is not None
    assert (answer.usage.total_tokens, answer.usage.input_tokens_cache_read) == (15, 10)
    answer = _claude_answer(claude(None))
    assert answer is not None and answer.usage is not None and answer.usage.total_tokens == 0


def test_an_exit_error_has_its_folders_written_short(gg_login, monkeypatch):
    # The home folder as this system writes it: C:\\Users\\jane-style on Windows, /Users/jane elsewhere.
    home = Path("/Users/jane")
    monkeypatch.setattr(Path, "home", lambda: home)
    gg_login.answer = lambda spec: {
        "error": "failed",
        "message": f"Can't read /tmp/gg-login/{spec['workspace']}/a.md or {home / 'b.md'}",
    }

    async def asked() -> None:
        await ask("Q", cli="claude", model="claude-sonnet-5-5")

    with pytest.raises(GgLoginError) as failed:
        anyio.run(asked)
    assert str(failed.value) == f"Claude Code: Can't read ./a.md or ~{os.sep}b.md"
