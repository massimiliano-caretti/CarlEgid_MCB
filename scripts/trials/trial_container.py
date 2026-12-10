"""
Trial PC-3.1, the live session-container check (scripts/trials/run_all.py), CPU only. Approved by the owner
(2026-12-10): the image docker.io/library/python:3.12-slim (about 43 MB) and pytest in it, built exactly as the
header of eval/plans/pc3-session-container.yaml says. Each is fetched or built only when it is not already here.

  1 the image: `podman pull docker.io/library/python:3.12-slim` when missing
  2 pytest in it: localhost/carlegid-bench-python:3.12 built from it when missing (pytest from PyPI)
  3 pytest answers inside a container with no network
  4 the repository's real-container test (tests/unit/sandbox/core/test_container_backend.py, the one it skips when
    the image is not here) passes: a command in the sandbox container writes only its workspace
  5 no CarlEgid sandbox container is left behind (label carlegid.sandbox=1)
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

IMAGE = "docker.io/library/python:3.12-slim"
BENCH_IMAGE = "localhost/carlegid-bench-python:3.12"
CONTAINERFILE = f"FROM {IMAGE}\nRUN pip install --no-cache-dir pytest==8.3.4\n"
REAL_TEST = "tests/unit/sandbox/core/test_container_backend.py"


def podman(*args: str, stdin: str = "", timeout: float = 900) -> subprocess.CompletedProcess:
    return subprocess.run(["podman", *args], input=stdin, capture_output=True, text=True, timeout=timeout)


def image_mb(name: str) -> float | None:
    done = podman("image", "inspect", "--format", "{{.Size}}", name, timeout=30)
    return round(int(done.stdout.strip()) / 1e6, 1) if done.returncode == 0 and done.stdout.strip().isdigit() else None


def main(argv: list[str] | None = None) -> int:
    args = common.parser(__doc__.split("\n\n")[0], engine=False).parse_args(argv)
    common.finish_on_sigterm()
    numbers: dict = {}
    status, text = "failed", ""
    try:
        numbers["pulled"] = podman("image", "exists", IMAGE, timeout=30).returncode != 0
        if numbers["pulled"] and podman("pull", IMAGE).returncode != 0:
            raise RuntimeError(f"podman pull {IMAGE} failed")
        numbers["built"] = podman("image", "exists", BENCH_IMAGE, timeout=30).returncode != 0
        if numbers["built"]:
            with tempfile.TemporaryDirectory(prefix="carlegid-trial-build-") as context:
                built = podman("build", "-t", BENCH_IMAGE, "-f", "-", context, stdin=CONTAINERFILE)
            if built.returncode != 0:
                raise RuntimeError(f"podman build {BENCH_IMAGE}: {built.stderr.strip()[-300:]}")
        numbers["image_mb"], numbers["bench_image_mb"] = image_mb(IMAGE), image_mb(BENCH_IMAGE)
        inside = podman("run", "--rm", "--network=none", BENCH_IMAGE, "python", "-m", "pytest", "--version",
                        timeout=120)
        numbers["pytest_in_container"] = inside.returncode == 0
        real = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", REAL_TEST, "-k",
                               "real_container", "-rs"], cwd=str(common.ROOT), capture_output=True, text=True,
                              timeout=600)
        print(real.stdout[-3000:], flush=True)
        numbers["real_container_test"] = real.returncode == 0 and " passed" in real.stdout and "skipped" not in \
            real.stdout
        left = podman("ps", "-a", "--filter", "label=carlegid.sandbox=1", "--format", "{{.ID}}", timeout=30)
        numbers["containers_left"] = len(left.stdout.split())
        good = numbers["pytest_in_container"] and numbers["real_container_test"] and not numbers["containers_left"]
        status = "passed" if good else "failed"
        text = (f"image {numbers['image_mb']} MB (pulled now: {numbers['pulled']}), with pytest "
                f"{numbers['bench_image_mb']} MB (built now: {numbers['built']}); pytest in a container "
                f"{numbers['pytest_in_container']}; real-container test {numbers['real_container_test']}; "
                f"containers left {numbers['containers_left']}")
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
