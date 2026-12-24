"""Claude Code for Harbor, with the repository's own instructions, the containers it runs in, and what starts Harbor for
gg-eval.

Harbor runs in an environment of its own that uv makes for it, so this file may only use the standard library and
Harbor, and must not import gg_eval. gg-eval runs it in that environment as a script:

    uv tool run --from harbor==VERSION python harbor_agent.py run ARGS...

which is `harbor run ARGS...`, and Harbor imports the agent and the environment below from it by name. When gg-eval
writes `stop` to its standard input, or goes away, Harbor stops as it does on Ctrl-C: it ends its tasks and removes
their containers. When Harbor is done, the API key is taken out of the job's files.
"""

import os
import shlex
import sys
from pathlib import Path

# Installed where this runs, and not where gg-eval does.
from harbor.agents.installed.claude_code import ClaudeCode  # ty: ignore[import-not-found]
from harbor.environments.docker.docker import DockerEnvironment  # ty: ignore[import-not-found]
from harbor.models.trial.paths import EnvironmentPaths  # ty: ignore[import-not-found]

FILES = "GG_EVAL_CLAUDE_FILES"
"""The variable that names the folder of files for Claude Code's config folder, laid out as that folder is."""
UPLOADED = "/tmp/gg-eval-claude-files"
"""Where they are in the container before they are copied there."""


class RepoFilesError(Exception):
    """The repository's files couldn't be put in a task's container.

    None of Harbor's own errors, some of which it goes on from to the task's tests, as if the agent had had its try.
    """


class ClaudeCodeWithRepoFiles(ClaudeCode):
    """Harbor's Claude Code, with the repository's CLAUDE.md and .claude files as its user-level memory.

    They go in Claude Code's config folder, not in the task's working folder, which the task's tests look at.
    """

    async def run(self, instruction, environment, context) -> None:
        if folder := os.environ.get(FILES):
            await upload_files(self, environment, folder)
        await super().run(instruction, environment, context)


class DockerWithPrivateGrading(DockerEnvironment):
    """Harbor's Docker, but for the container of a task's tests, which has no folder of this computer's in it.

    Many tasks' tests keep their folder for the grade to themselves, and don't run where others can read it. Docker
    Desktop for Mac doesn't keep a folder of the computer's private. Harbor copies the grade out itself when told that
    there is none, as it does from cloud sandboxes.

    The agent's container keeps its folders: what Claude Code prints is then here as it is written, and still is when
    Harbor is killed.
    """

    def __init__(self, *args, mounts=None, **kwargs) -> None:
        folders = [mount["target"] for mount in mounts or []]
        # Only the agent's has the folder for what the agent prints.
        self._for_tests = str(EnvironmentPaths.agent_dir) not in folders
        super().__init__(*args, mounts=None if self._for_tests else mounts, **kwargs)

    @property
    def capabilities(self):
        return super().capabilities.model_copy(update={"mounted": not self._for_tests})


async def upload_files(agent: ClaudeCode, environment, folder: str) -> None:
    # ClaudeCode.run sets CLAUDE_CONFIG_DIR to this folder.
    target = shlex.quote(agent.remote_session_logs_dir.as_posix())
    # An upload is root's, and an image can have a user of its own, which Harbor doesn't know of. That user makes the
    # folder and the copies, so that Claude Code, which runs as the same user, can write there.
    try:
        await agent.exec_as_root(environment, command=f"mkdir -p {UPLOADED}")
        await environment.upload_dir(folder, UPLOADED)
        await agent.exec_as_root(environment, command=f"chmod -R a+rX {UPLOADED}")
        await agent.exec_as_agent(environment, command=f"mkdir -p {target} && cp -R {UPLOADED}/. {target}/")
        await agent.exec_as_root(environment, command=f"rm -rf {UPLOADED}")
    except Exception as err:
        raise RepoFilesError(f"The repository's Claude Code files couldn't be put in the container: {err}") from err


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
