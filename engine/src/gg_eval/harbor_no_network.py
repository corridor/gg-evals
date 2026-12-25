"""Makes what Harbor needs to keep a container off the internet, which the tests of some tasks ask for.

Harbor would make it as it starts such a container, which for a task's tests is once the agent is done, and with 30
seconds for the download of the image that it checks Docker's kernel with. gg-eval runs this before any task starts,
where Harbor is installed, and with Harbor's own functions, so that Harbor then finds it all there.
"""

import asyncio
import logging
import subprocess
import sys


async def main() -> None:
    # Installed where this runs, and not where gg-eval does.
    from harbor.environments.docker.docker import DockerEnvironment  # ty: ignore[import-not-found]
    from harbor.environments.docker.utils import (  # ty: ignore[import-not-found]
        default_docker_platform,
        ensure_docker_image_built,
    )

    def docker(*args: str) -> bool:
        return subprocess.run(DockerEnvironment._engine_cmd(*args), stdin=subprocess.DEVNULL).returncode == 0

    checks_with = DockerEnvironment._EGRESS_CONTROL_KERNEL_PROBE_IMAGE
    if not docker("image", "inspect", "--format", "{{.Id}}", checks_with) and not docker("pull", checks_with):
        sys.exit(f"Docker couldn't download {checks_with}.")
    if not DockerEnvironment._egress_control_kernel_support():
        sys.exit("Docker's kernel hasn't what Harbor needs to keep a container off the internet (CONFIG_NFT_FIB_INET).")
    # As DockerEnvironment._ensure_egress_control_sidecar_image_built calls it, for the same image.
    await ensure_docker_image_built(
        docker_name=DockerEnvironment._EGRESS_CONTROL_SIDECAR_DOCKER_NAME,
        docker_build_context=DockerEnvironment._EGRESS_CONTROL_SIDECAR_CONTEXT_PATH,
        dockerfile_path=DockerEnvironment._egress_control_sidecar_dockerfile_path(),
        build_args={},
        platform=await default_docker_platform(),
        logger=logging.getLogger("harbor"),
    )


if __name__ == "__main__":
    asyncio.run(main())
