"""Claude Code for Harbor, with the repository's own instructions, and what starts Harbor for gg-eval.

Harbor runs in an environment of its own that uv makes for it, so this file may only use the standard library and
Harbor, and must not import gg_eval. gg-eval runs it in that environment as a script:

    uv tool run --from harbor==VERSION python harbor_agent.py run ARGS...

which is `harbor run ARGS...`, and Harbor imports the agent below from it by name. When gg-eval writes `stop` to its
standard input, or goes away, Harbor stops as it does on Ctrl-C: it ends its tasks and removes their containers. When
Harbor is done, the API key is taken out of the job's files.
"""

import os
import shlex
import sys
from pathlib import Path

# Installed where this runs, and not where gg-eval does.
from harbor.agents.installed.claude_code import ClaudeCode  # ty: ignore[import-not-found]

FILES = "GG_EVAL_CLAUDE_FILES"
"""The variable that names the folder of files for Claude Code's config folder, laid out as that folder is."""


class ClaudeCodeWithRepoFiles(ClaudeCode):
    """Harbor's Claude Code, with the repository's CLAUDE.md and .claude files as its user-level memory.

    They go in Claude Code's config folder, not in the task's working folder, which the task's tests look at.
    """

    async def run(self, instruction, environment, context) -> None:
        if folder := os.environ.get(FILES):
            await upload_files(self, environment, folder)
        await super().run(instruction, environment, context)


async def upload_files(agent: ClaudeCode, environment, folder: str) -> None:
    # ClaudeCode.run sets CLAUDE_CONFIG_DIR to this folder.
    target = shlex.quote(agent.remote_session_logs_dir.as_posix())
    await agent.exec_as_root(environment, command=f"mkdir -p {target}")
    await environment.upload_dir(folder, agent.remote_session_logs_dir.as_posix())
    # Copied in as root. Claude Code runs as the task's own user, and writes to this folder too.
    if environment.default_user is not None:
        await agent.exec_as_root(environment, command=f"chown -R {shlex.quote(str(environment.default_user))} {target}")


def _job(args: list[str]) -> Path | None:
    try:
        return Path(args[args.index("--jobs-dir") + 1], args[args.index("--job-name") + 1])
    except (ValueError, IndexError):
        return None


def main() -> None:
    from harbor.cli.main import app  # ty: ignore[import-not-found]

    # Beside this file, where gg-eval puts them.
    from hide_key import hide_key  # ty: ignore[import-not-found]
    from stop_on_stdin import stop_on_stdin  # ty: ignore[import-not-found]

    stop_on_stdin()
    try:
        app(args=sys.argv[1:], prog_name="harbor")
    finally:
        # Here too, for when gg-eval is gone before Harbor is done.
        if (job := _job(sys.argv[1:])) and (key := os.environ.get("ANTHROPIC_API_KEY")):
            hide_key(job, key)


if __name__ == "__main__":
    main()
