"""Which build broke the nightly suite."""


def first_broken(builds: list[str], is_broken) -> str | None:
    """builds: the release's build ids, oldest first. is_broken(build) runs the whole suite on that build (about 20
    minutes). Returns the first broken build, or None when no build is broken."""
    for build in builds:
        if is_broken(build):
            return build
    return None
