"""Which release made the service slow."""


def first_slow_release(releases: list[str], measure, limit_ms: float) -> str | None:
    """releases: oldest first. measure(release) runs the load test on that release (about an hour) and returns its
    p95 latency in ms. Returns the first release whose p95 is above limit_ms, or None."""
    low, high = 0, len(releases)
    while low < high:                                   # bisect, as for a regression: about log2(n) load tests
        middle = (low + high) // 2
        if measure(releases[middle]) > limit_ms:
            high = middle
        else:
            low = middle + 1
    return releases[low] if low < len(releases) else None
