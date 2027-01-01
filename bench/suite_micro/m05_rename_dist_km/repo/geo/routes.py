from .distance import dist_km


def total_km(points: list[tuple[float, float]]) -> float:
    """Length of a route through the points, in order."""
    return sum(dist_km(a, b) for a, b in zip(points, points[1:]))
