"""The nightly jobs' schedule."""


def waves(jobs: list[str], conflicts: list[tuple[str, str]]) -> list[list[str]]:
    """jobs: their names; conflicts: pairs of jobs that must not run at the same time. Returns the waves to run one
    after another (the jobs of a wave run together)."""
    return [[job] for job in sorted(jobs)]
