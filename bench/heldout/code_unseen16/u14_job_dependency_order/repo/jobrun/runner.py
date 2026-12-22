from __future__ import annotations

import subprocess
from typing import Callable

from jobrun.config import Job

Executor = Callable[[Job], int]


def shell(job: Job) -> int:
    return subprocess.run(job.cmd, shell=True).returncode


def run(jobs: dict[str, Job], order: list[str], execute: Executor = shell) -> dict[str, str]:
    """Runs the jobs in order: {name: 'ok' | 'failed' | 'skipped'}."""
    results: dict[str, str] = {}
    failed = False
    for name in order:
        if failed:
            results[name] = "skipped"
            continue
        code = execute(jobs[name])
        results[name] = "ok" if code == 0 else "failed"
        failed = code != 0
    return results
