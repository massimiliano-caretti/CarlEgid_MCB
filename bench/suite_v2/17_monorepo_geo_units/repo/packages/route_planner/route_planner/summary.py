from __future__ import annotations

from route_planner.route import Stop, eta_minutes, leg_lengths_m


def summary(stops: list[Stop], vehicle: str = "van") -> str:
    legs = leg_lengths_m(stops)
    longest = max(legs, default=0.0)
    return (f"{len(stops)} stops, {sum(legs) / 1000:.1f} km, longest leg {longest:.0f} m, "
            f"ETA {eta_minutes(stops, vehicle)} min by {vehicle}")
