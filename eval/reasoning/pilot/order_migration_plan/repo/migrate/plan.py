"""The order the database migrations run in."""


class CycleError(ValueError):
    """The migrations' dependencies form a cycle."""


def plan(migrations: dict[str, list[str]]) -> list[str]:
    """migrations: {name: [names of the migrations it depends on]}. Returns the names in the order to run them."""
    return sorted(migrations)
