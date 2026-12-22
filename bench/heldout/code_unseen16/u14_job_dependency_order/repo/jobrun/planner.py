from __future__ import annotations

from jobrun.config import ConfigError, Job


def plan(jobs: dict[str, Job], only: list[str] | None = None) -> list[str]:
    """The names of the jobs to run, in the order to run them."""
    names = list(jobs)
    if only:
        for name in only:
            if name not in jobs:
                raise ConfigError(f"unknown job {name!r}")
        names = [name for name in names if name in only]
    return names
