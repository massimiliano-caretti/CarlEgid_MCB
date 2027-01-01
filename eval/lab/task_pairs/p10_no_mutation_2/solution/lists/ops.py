"""List helpers: each returns a NEW list; the caller's list is never changed."""


def without(items: list, value) -> list:
    return [item for item in items if item != value]


def by_key(items: list, key: str) -> list:
    return sorted(items, key=lambda item: item[key])


def dedupe(items: list) -> list:
    seen, kept = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            kept.append(item)
    return kept
