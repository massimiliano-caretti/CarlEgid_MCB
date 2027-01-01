"""Which release made the service slow."""


def first_slow_release(releases: list[str], measure, limit_ms: float) -> str | None:
    """releases: oldest first. measure(release) runs the load test on that release (about an hour) and returns its
    p95 latency in ms. Returns the first release whose p95 is above limit_ms, or None.

    Latency is not monotone across releases (a regression can be fixed and come back), so bisecting can skip the
    first slow release: the releases are measured in order, each once, up to the first slow one."""
    for release in releases:
        if measure(release) > limit_ms:
            return release
    return None
