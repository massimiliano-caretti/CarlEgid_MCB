from __future__ import annotations

from dataclasses import dataclass

from geo_core import haversine

AVERAGE_SPEED_KMH = {"bike": 15.0, "van": 40.0}
STOP_MINUTES = 4


@dataclass(frozen=True)
class Stop:
    name: str
    position: tuple[float, float]


def leg_lengths_m(stops: list[Stop]) -> list[float]:
    return [haversine(a.position, b.position, unit="m") for a, b in zip(stops, stops[1:])]


def eta_minutes(stops: list[Stop], vehicle: str = "van") -> int:
    """Driving time at the average speed of the vehicle + a fixed time per intermediate stop."""
    metres = sum(leg_lengths_m(stops))
    driving = metres / 1000 / AVERAGE_SPEED_KMH[vehicle] * 60
    return round(driving + STOP_MINUTES * max(0, len(stops) - 2))
