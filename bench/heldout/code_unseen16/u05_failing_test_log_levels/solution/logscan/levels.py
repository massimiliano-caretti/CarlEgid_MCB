"""Log levels, from the least to the most severe."""

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def normalise(name: str) -> str:
    level = name.strip().upper()
    if level == "WARN":
        level = "WARNING"
    if level not in LEVELS:
        raise ValueError(f"unknown level: {name!r}")
    return level


def at_least(level: str, minimum: str) -> bool:
    """True when `level` is as severe as `minimum` or more."""
    return LEVELS.index(normalise(level)) >= LEVELS.index(normalise(minimum))
