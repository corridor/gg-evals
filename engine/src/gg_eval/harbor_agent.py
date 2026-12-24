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
import shutil
import stat
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

# Installed where this runs, and not where gg-eval does.
from harbor.agents.installed.claude_code import ClaudeCode  # ty: ignore[import-not-found]
from harbor.environments.docker.docker import DockerEnvironment  # ty: ignore[import-not-found]
from harbor.models.trial.paths import EnvironmentPaths  # ty: ignore[import-not-found]

FILES = "GG_EVAL_CLAUDE_FILES"
"""The variable that names the folder of files for Claude Code's config folder, laid out as that folder is."""
PRINTED = "claude-code.txt"
"""What Claude Code prints, in the trial's folder. Harbor has a copy by that name in the agent's."""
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
        # Beside the folder that is in the container, where the agent can't rewrite what it printed.
        with (self.logs_dir.parent / PRINTED).open("ab", buffering=0) as printed:

            async def keep(text: str, _stream) -> None:
                with suppress(OSError):
                    printed.write(text.encode("utf-8", errors="replace"))

            with environment.scoped_output_callback(keep):
                await super().run(instruction, environment, context)

    def populate_context_post_run(self, context) -> None:
        """As Harbor does it, from copies. The agent can leave links in its folder, which Harbor would read through, and
        write its trajectory.json through, to anywhere on this computer."""
        logs = self.logs_dir
        with tempfile.TemporaryDirectory(prefix="gg-eval-logs-") as copies:
            self.logs_dir = Path(copies)
            try:
                copy_sessions(logs, self.logs_dir)
                with suppress(FileNotFoundError):
                    shutil.copyfile(logs.parent / PRINTED, self.logs_dir / PRINTED)
                super().populate_context_post_run(context)
                put_in_place(self.logs_dir / "trajectory.json", logs / "trajectory.json")
            except OSError as err:
                self.logger.warning(f"Claude Code's own logs couldn't be read: {err}")
            finally:
                self.logs_dir = logs


def copy_sessions(logs: Path, to: Path) -> None:
    """Copies the session files that Harbor reads out of the agent's folder, and follows no link there, even one that is
    put in a folder's place meanwhile."""
    # Windows can't open a file by its folder, and there the links are looked for first.
    walk = os.fwalk(logs) if hasattr(os, "fwalk") else ((*found, None) for found in os.walk(logs))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    for root, _, files, folder in walk:
        inside = Path(root).relative_to(logs)
        if inside.parts[:2] != ("sessions", "projects"):
            continue
        for name in files:
            path = Path(root, name)
            if not name.endswith(".jsonl") or path.is_symlink():
                continue
            with (
                suppress(OSError),
                os.fdopen(os.open(path if folder is None else name, flags, dir_fd=folder), "rb") as f,
            ):
                if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    (to / inside).mkdir(parents=True, exist_ok=True)
                    with (to / inside / name).open("wb") as copy:
                        shutil.copyfileobj(f, copy)


def put_in_place(made: Path, target: Path) -> None:
    """Moves a file into the agent's folder, in the place of whatever the agent left by that name."""
    with suppress(FileNotFoundError):
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
    if made.exists():
        handle, beside = tempfile.mkstemp(dir=target.parent, prefix=".gg-eval-")
        with os.fdopen(handle, "wb") as f:
            f.write(made.read_bytes())
        os.replace(beside, target)


class DockerWithPrivateGrading(DockerEnvironment):
    """Harbor's Docker, for tasks whose tests have a container of their own. Neither container has the folder of the
    grade in it, which is this computer's.

    Many tasks' tests keep that folder to themselves, and don't run where others can read it. Docker Desktop for Mac
    doesn't keep a folder of the computer's private. So Harbor copies the grade out itself, as it does from cloud
    sandboxes. From the agent's container the folder is left out because an agent could write its own grade there.

    The agent's container keeps the folders of its logs and artifacts, which are then here even when Harbor is killed.
    """

    def __init__(self, *args, mounts=None, **kwargs) -> None:
        # Only the agent's has the folder for what the agent prints.
        self._for_tests = str(EnvironmentPaths.agent_dir) not in [mount["target"] for mount in mounts or []]
        kept = [mount for mount in mounts or [] if mount["target"] != str(EnvironmentPaths.verifier_dir)]
        super().__init__(*args, mounts=kept, **kwargs)

    @property
    def capabilities(self):
        return super().capabilities.model_copy(update={"mounted": not self._for_tests})

    async def start(self, force_build: bool) -> None:
        await super().start(force_build)
        if not self._for_tests:
            # Empty and the container's own, for a task that expects it to be there.
            await self.ensure_dirs([EnvironmentPaths.verifier_dir])

    async def download_dir(self, source_dir, target_dir) -> None:
        self._empty_for_the_grade(target_dir)
        await super().download_dir(source_dir, target_dir)

    async def download_dir_filtered(self, *, target_dir, **kwargs) -> None:
        self._empty_for_the_grade(target_dir)
        await super().download_dir_filtered(target_dir=target_dir, **kwargs)

    def _empty_for_the_grade(self, target_dir) -> None:
        """So that all that is there is from the tests. When this fails, Harbor ends the task without a grade."""
        folder = self.trial_paths.verifier_dir
        if Path(target_dir) != folder:
            return
        if folder.is_symlink():
            raise RuntimeError(f"{folder} is a link.")
        for path in folder.iterdir():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()

    async def upload_dir(self, source_dir, target_dir) -> None:
        # What an agent hands in can be a link. It leads nowhere in its container, or Harbor would have copied what is
        # there, but could lead to a folder of this computer's.
        if self._for_tests and Path(source_dir).is_symlink():
            self.logger.warning(f"{source_dir} is a link, which isn't followed.")
            return
        await super().upload_dir(source_dir, target_dir)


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
