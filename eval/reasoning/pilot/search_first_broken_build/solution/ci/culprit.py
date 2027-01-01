"""Which build broke the nightly suite."""


def first_broken(builds: list[str], is_broken) -> str | None:
    """builds: the release's build ids, oldest first; once a build is broken every later one is too. is_broken(build)
    runs the whole suite on that build (about 20 minutes): binary search, about log2(n) runs. Returns the first broken
    build, or None when no build is broken."""
    low, high = 0, len(builds)                 # the answer's index is in [low, high]; high = none broken
    while low < high:
        middle = (low + high) // 2
        if is_broken(builds[middle]):
            high = middle
        else:
            low = middle + 1
    return builds[low] if low < len(builds) else None
