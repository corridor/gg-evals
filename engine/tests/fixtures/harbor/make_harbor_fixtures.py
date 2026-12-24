"""Writes the result.json of one trial and of a job, from Harbor's own models, for the tests' made-up Harbor to copy,
and the patterns that Harbor names an agent's error by.

Run it again after changing the Harbor version in containers.py, in an environment that has that version:

    uv run --with harbor==VERSION python tests/fixtures/harbor/make_harbor_fixtures.py tests/fixtures/harbor
"""

import json
import sys
from datetime import datetime
from pathlib import Path
from uuid import UUID

from harbor.agents.installed.claude_code import ClaudeCode
from harbor.models.agent.context import AgentContext
from harbor.models.job.result import JobResult, JobStats
from harbor.models.task.id import LocalTaskId
from harbor.models.trial.config import AgentConfig, TaskConfig, TrialConfig
from harbor.models.trial.result import AgentInfo, ExceptionInfo, ModelInfo, TimingInfo, TrialResult
from harbor.models.verifier.result import VerifierResult

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
task = Path("/data/terminal-bench/fix-git")
config = TrialConfig(
    task=TaskConfig(path=task, source="terminal-bench"),
    trial_name="fix-git__AbCdEfG",
    trials_dir=Path("/repo/.gg-eval/harbor/job"),
    agent=AgentConfig(
        import_path="harbor_agent:ClaudeCodeWithRepoFiles",
        model_name="anthropic/claude-sonnet-5-5",
        kwargs={"disallowed_tools": "WebSearch,WebFetch"},
    ),
)
when = datetime(2026, 12, 20, 9, 30, 0)
try:
    raise RuntimeError("Agent timed out after 900.0 seconds")
except RuntimeError as e:
    exc = ExceptionInfo.from_exception(e)
exc.exception_type = "AgentTimeoutError"
exc.occurred_at = when
exc.exception_traceback = (
    "Traceback (most recent call last):\n  ...\nAgentTimeoutError: Agent timed out after 900.0 seconds\n"
)
result = TrialResult(
    id=UUID(int=1),
    task_name="terminal-bench/fix-git",
    trial_name="fix-git__AbCdEfG",
    trial_uri="file:///repo/.gg-eval/harbor/job/fix-git__AbCdEfG",
    task_id=LocalTaskId(path=task),
    source="terminal-bench",
    task_checksum="0" * 64,
    config=config,
    agent_info=AgentInfo(
        name="claude-code", version="2.1.140", model_info=ModelInfo(name="claude-sonnet-5-5", provider="anthropic")
    ),
    agent_result=AgentContext(n_input_tokens=1200, n_cache_tokens=1000, n_output_tokens=300, cost_usd=0.01),
    verifier_result=VerifierResult(rewards={"reward": 1.0}),
    exception_info=exc,
    started_at=when,
    finished_at=when,
    agent_execution=TimingInfo(started_at=when, finished_at=when),
)
(out / "trial-result.json").write_text(result.model_dump_json(indent=4))
job = JobResult(id=UUID(int=2), started_at=when, updated_at=when, finished_at=when, n_total_trials=1, stats=JobStats())
(out / "job-result.json").write_text(job.model_dump_json(indent=4, exclude={"trial_results"}))
patterns = [[known.pattern, known.exception.__name__] for known in ClaudeCode.ERROR_PATTERNS]
(out / "error-patterns.json").write_text(json.dumps(patterns, indent=4) + "\n")
