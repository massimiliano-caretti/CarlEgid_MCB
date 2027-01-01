"""Routes between sites for the nightly backups."""

from collections import deque


def backup_route(links: list[tuple[str, str, int]], source: str, target: str) -> tuple[list[str] | None, int]:
    """links: (site, site, Mbit/s), usable in both directions. Returns (route from source to target, the speed of
    its slowest link)."""
    if source == target:
        return [source], 0
    neighbours: dict[str, list[tuple[str, int]]] = {}
    for a, b, speed in links:
        neighbours.setdefault(a, []).append((b, speed))
        neighbours.setdefault(b, []).append((a, speed))
    previous: dict[str, tuple[str, int]] = {}
    queue, seen = deque([source]), {source}
    while queue:
        site = queue.popleft()
        for other, speed in neighbours.get(site, []):
            if other not in seen:
                seen.add(other)
                previous[other] = (site, speed)
                queue.append(other)
    if target not in seen:
        return None, 0
    route, slowest, site = [target], None, target
    while site != source:
        site, speed = previous[site]
        route.append(site)
        slowest = speed if slowest is None else min(slowest, speed)
    return route[::-1], slowest
