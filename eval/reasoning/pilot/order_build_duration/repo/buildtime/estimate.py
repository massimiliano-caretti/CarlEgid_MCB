"""How long the CI build takes."""


def total_minutes(steps: dict[str, tuple[int, list[str]]]) -> int:
    """steps: {name: (minutes, [names of the steps it needs first])}. The build's duration in minutes."""
    return sum(minutes for minutes, _needs in steps.values())
