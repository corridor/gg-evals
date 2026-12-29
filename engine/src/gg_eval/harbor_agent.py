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
import sys
from contextlib import suppress
from functools import partial
from pathlib import Path

# Beside this file, where gg-eval puts it.
import no_links  # ty: ignore[import-not-found]

# Installed where this runs, and not where gg-eval does.
from harbor.agents.installed.claude_code import ClaudeCode  # ty: ignore[import-not-found]
from harbor.environments.docker.docker import DockerEnvironment  # ty: ignore[import-not-found]
from harbor.models.trial.paths import EnvironmentPaths  # ty: ignore[import-not-found]

FILES = "GG_EVAL_CLAUDE_FILES"
"""The variable that names the folder of files for Claude Code's config folder, laid out as that folder is."""
PRINTED = "claude-code.txt"
"""What Claude Code prints, in the trial's folder. Harbor has a copy by that name in the agent's."""
TRAJECTORY = "trajectory.json"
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
        # In the trial's folder, where the key is taken out of what is left when this is cut short.
        with no_links.fresh(logs.parent) as folder:
            read, made = Path(folder, "read"), Path(folder, "made")
            read.mkdir()
            made.mkdir()
            self.logs_dir = read
            try:
                no_links.copy_sessions(logs, read)
                with suppress(FileNotFoundError):
                    shutil.copyfile(logs.parent / PRINTED, read / PRINTED)
                super().populate_context_post_run(context)
                with suppress(FileNotFoundError):
                    (read / TRAJECTORY).rename(made / TRAJECTORY)
                no_links.put_in(logs.parent, logs, made, gone=[TRAJECTORY])
            except OSError as err:
                self.logger.warning(f"Claude Code's own logs couldn't be read: {err}")
            finally:
                self.logs_dir = logs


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

    # What is copied out of a container goes to a folder that no container has, and from there to its place, which can
    # have a link of the agent's by now, that Docker would write through. Harbor copies some of it again when it stops.

    async def download_file(self, source_path, target_path) -> None:
        await self._a_file(target_path, partial(super().download_file, source_path))

    async def download_dir(self, source_dir, target_dir) -> None:
        await self._a_folder(target_dir, partial(super().download_dir, source_dir))

    async def download_dir_filtered(self, *, target_dir, **asked) -> None:
        copy = super().download_dir_filtered
        await self._a_folder(target_dir, lambda to: copy(target_dir=to, **asked))

    async def download_dir_with_exclusions(self, *, target_dir, **asked) -> None:
        copy = super().download_dir_with_exclusions
        await self._a_folder(target_dir, lambda to: copy(target_dir=to, **asked))

    # The same from the services beside the agent's container. Harbor sends what is asked of the agent's own to the ones
    # above.

    async def service_download_file(self, source_path, target_path, *, service=None) -> None:
        copy = partial(super().service_download_file, source_path, service=service)
        await (copy(target_path) if self.is_main_service(service) else self._a_file(target_path, copy))

    async def service_download_dir(self, source_dir, target_dir, *, service=None) -> None:
        copy = partial(super().service_download_dir, source_dir, service=service)
        await (copy(target_dir) if self.is_main_service(service) else self._a_folder(target_dir, copy))

    async def service_download_dir_with_exclusions(self, *, target_dir, service=None, **asked) -> None:
        copy = super().service_download_dir_with_exclusions
        await self._a_folder(target_dir, lambda to: copy(target_dir=to, service=service, **asked))

    async def _a_file(self, target, copy) -> None:
        trial, target = self.trial_paths.trial_dir, Path(target)
        if not target.is_relative_to(trial):
            # A folder of Harbor's own, made for this.
            return await copy(target)
        with no_links.fresh(trial) as folder:
            made = Path(folder, "made")
            made.mkdir()
            await copy(made / target.name)
            no_links.put_in(trial, target.parent, made)

    async def _a_folder(self, target, copy) -> None:
        trial, target = self.trial_paths.trial_dir, Path(target)
        if not target.is_relative_to(trial):
            return await copy(target)
        self._empty_for_the_grade(target)
        with no_links.fresh(trial) as folder:
            made = Path(folder, "made")
            made.mkdir()
            await copy(made)
            no_links.put_in(trial, target, made, as_made=True)

    def _empty_for_the_grade(self, target_dir) -> None:
        """So that all that is there is from the tests. When this fails, Harbor ends the task without a grade."""
        folder = self.trial_paths.verifier_dir
        if target_dir != folder:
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
