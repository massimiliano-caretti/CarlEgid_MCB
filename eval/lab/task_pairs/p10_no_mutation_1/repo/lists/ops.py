"""List helpers: each returns a NEW list; the caller's list is never changed."""


def without(items: list, value) -> list:
    return [item for item in items if item != value]
