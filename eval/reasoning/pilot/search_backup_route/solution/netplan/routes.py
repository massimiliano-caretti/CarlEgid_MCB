"""Routes between sites for the nightly backups."""

import heapq


def backup_route(links: list[tuple[str, str, int]], source: str, target: str) -> tuple[list[str] | None, int]:
    """links: (site, site, Mbit/s), usable in both directions. Returns (a route from source to target whose slowest
    link is as fast as possible, that speed); (None, 0) when unreachable, ([source], 0) for the same site.
    Dijkstra with min in place of +: settle the site whose best slowest link is the fastest."""
    if source == target:
        return [source], 0
    neighbours: dict[str, list[tuple[str, int]]] = {}
    for a, b, speed in links:
        neighbours.setdefault(a, []).append((b, speed))
        neighbours.setdefault(b, []).append((a, speed))
    best = {source: float("inf")}
    previous: dict[str, str] = {}
    heap, done = [(-best[source], source)], set()
    while heap:
        width, site = heapq.heappop(heap)
        if site in done:
            continue
        done.add(site)
        if site == target:
            break
        for other, speed in neighbours.get(site, []):
            candidate = min(-width, speed)
            if other not in done and candidate > best.get(other, 0):
                best[other], previous[other] = candidate, site
                heapq.heappush(heap, (-candidate, other))
    if target not in done:
        return None, 0
    route = [target]
    while route[-1] != source:
        route.append(previous[route[-1]])
    return route[::-1], int(best[target])
