from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Job:
    name: str
    cmd: str
    needs: tuple[str, ...] = field(default_factory=tuple)


def parse(data: dict) -> dict[str, Job]:
    """Jobs by name, in file order."""
    jobs: dict[str, Job] = {}
    for name, spec in (data.get("jobs") or {}).items():
        if not isinstance(spec, dict) or not isinstance(spec.get("cmd"), str):
            raise ConfigError(f"job {name!r}: 'cmd' (a string) is required")
        needs = spec.get("needs", [])
        if not isinstance(needs, list) or not all(isinstance(item, str) for item in needs):
            raise ConfigError(f"job {name!r}: 'needs' must be a list of job names")
        jobs[name] = Job(name, spec["cmd"], tuple(needs))
    for job in jobs.values():
        for need in job.needs:
            if need not in jobs:
                raise ConfigError(f"job {job.name!r} needs unknown job {need!r}")
    return jobs


def load(path: str | Path) -> dict[str, Job]:
    with open(path, "rb") as handle:
        return parse(tomllib.load(handle))
