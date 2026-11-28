"""The bodies, notes and output helpers of the orbit operations."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics.bodies import (Body, body)
from engine.domains.engineering.astronautics.quantities import qty


TWO_PI = 2 * math.pi
WGS84_F = 1 / 298.257223563
LIGHT_SPEED = 299_792_458.0
DRAG_NOTE = ("drag with Vallado's static exponential atmosphere (table 8-4, mean conditions): real density changes "
             "by a factor of 2-10 with solar activity, so lifetimes and decay rates are ORDER-OF-MAGNITUDE "
             "estimates; for a real mission use NRLMSISE / JB2008 with solar forecasts (ESA DRAMA, CNES STELA, "
             "Orekit)")
TWO_BODY_NOTE = "two-body Keplerian motion (no perturbations)"


# --------------------------------------------------------------------------- #
# Input helpers
# --------------------------------------------------------------------------- #

def _body(name: Any) -> Body:
    return body(str(name or "earth"))


def _radius(b: Body, altitude: Any = None, radius: Any = None, name: str = "altitude") -> float:
    if radius is not None:
        return qty(radius, "length", name.replace("altitude", "radius"))
    if altitude is None:
        raise AstronauticsError(f"give {name} (above the surface of {b.name}) or the orbit radius")
    value = b.radius + qty(altitude, "length", name)
    if value <= b.radius * 0.999:
        raise AstronauticsError(f"{name}: the orbit is below the surface of {b.name}")
    return value


def _warnings(b: Body, rp: float) -> list[str]:
    out = []
    if rp < b.radius:
        out.append(f"the periapsis is BELOW the surface of {b.name}: the orbit intersects the body")
    elif b.key == "earth" and rp - b.radius < 150e3:
        out.append("the periapsis is below ~150 km: the orbit decays within hours to days (atmosphere)")
    return out


def _deg_out(radians: float) -> float:
    return math.degrees(radians)


def _state_out(r: np.ndarray, v: np.ndarray) -> dict:
    return {"r_km": (np.asarray(r) / 1e3).tolist(), "v_km_s": (np.asarray(v) / 1e3).tolist(),
            "r_norm_km": float(np.linalg.norm(r) / 1e3), "v_norm_km_s": float(np.linalg.norm(v) / 1e3)}
