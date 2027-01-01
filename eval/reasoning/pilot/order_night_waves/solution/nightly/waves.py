"""The nightly jobs' schedule."""


def _colouring(jobs: list[str], edges: dict[str, set[str]], k: int) -> dict[str, int] | None:
    """A colouring of the conflict graph with k colours (backtracking, most constrained job first), or None."""
    colour: dict[str, int] = {}

    def place() -> bool:
        free = [job for job in jobs if job not in colour]
        if not free:
            return True
        job = max(free, key=lambda j: (len({colour[o] for o in edges[j] if o in colour}), len(edges[j]), j))
        used = {colour[other] for other in edges[job] if other in colour}
        for c in range(min(k, max(colour.values(), default=-1) + 2)):       # a new colour only once: symmetry
            if c not in used:
                colour[job] = c
                if place():
                    return True
                del colour[job]
        return False
    return dict(colour) if place() else None


def waves(jobs: list[str], conflicts: list[tuple[str, str]]) -> list[list[str]]:
    """jobs: their names; conflicts: pairs of jobs that must not run at the same time. Returns the fewest waves (the
    conflict graph's chromatic number, exact for the 12 jobs a night), each sorted, ordered by their first job."""
    names = sorted(set(jobs))
    edges: dict[str, set[str]] = {job: set() for job in names}
    for a, b in conflicts:
        edges[a].add(b)
        edges[b].add(a)
    for k in range(1, len(names) + 1):
        colour = _colouring(names, edges, k)
        if colour is not None:
            groups: dict[int, list[str]] = {}
            for job in names:
                groups.setdefault(colour[job], []).append(job)
            return sorted(groups.values(), key=lambda wave: wave[0])
    return []
