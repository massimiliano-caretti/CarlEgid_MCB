"""Industrial robot programs: URScript, ABB RAPID, KUKA KRL (moves, speeds, warnings)."""

from __future__ import annotations

import math
import re
from pathlib import Path


from engine.domains.engineering.robotics import RoboticsError


# --------------------------------------------------------------------------- #
# Industrial robot programs
# --------------------------------------------------------------------------- #

# position of the speed among the positional arguments: movel(pose, a, v, t, r), movec(via, to, a, v, r, mode)
URSCRIPT_SPEED_POSITION = {"movej": 2, "movel": 2, "movep": 2, "movec": 3}


def _top_level_arguments(text: str) -> list[str]:
    """The arguments of a call split at the commas outside brackets (p[...], [...] and nested calls)."""
    parts, depth, current = [], 0, ""
    for char in text:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += char
    if current.strip():
        parts.append(current.strip())
    return parts


def _urscript_speed(kind: str, arguments: str) -> float | None:
    """The speed of a URScript move, written as v=... or as the positional argument (movel(p, 1.2, 0.5))."""
    named = re.search(r"\bv\s*=\s*([\d.]+)", arguments)
    if named:
        return float(named.group(1))
    position = URSCRIPT_SPEED_POSITION.get(kind)
    parts = [p for p in _top_level_arguments(arguments) if "=" not in p]
    if position is None or len(parts) <= position:
        return None
    try:
        return float(parts[position])
    except ValueError:
        return None


def read_robot_program(path: Path, speed_limit: float = 0.25) -> dict:
    """Moves and speeds of a URScript, RAPID or KRL program; speeds above speed_limit (m/s) are flagged."""
    text = path.read_text(encoding="utf-8", errors="replace")
    suffix = path.suffix.lower()
    warnings: list[str] = []
    if suffix in (".script", ".urscript"):
        language = "URScript"
        moves = re.findall(r"\b(movej|movel|movep|movec|servoj|speedl|speedj)\s*\(([^\n]*)\)", text)
        found = [(kind, _urscript_speed(kind, args)) for kind, args in moves]
        speeds = [v for _, v in found if v is not None]
        linear = [v for kind, v in found if v is not None and kind in ("movel", "movep", "movec")]
        fast = [v for v in linear if v > speed_limit]
        kinds = [m[0] for m in moves]
    elif suffix in (".mod", ".prg", ".sys"):
        language = "ABB RAPID"
        moves = re.findall(r"\b(MoveJ|MoveL|MoveC|MoveAbsJ)\b[^;]*?\bv(\d+|max)\b", text)
        speeds = [float(v) / 1000 if v != "max" else math.inf for _, v in moves]
        fast = [v for (kind, _), v in zip(moves, speeds) if kind != "MoveJ" and kind != "MoveAbsJ" and
                v > speed_limit]
        kinds = [m[0] for m in moves]
    elif suffix in (".src", ".dat"):
        language = "KUKA KRL"
        kinds = re.findall(r"^\s*(PTP|LIN|CIRC|SPLINE|SPL|SLIN|SPTP)\b", text, flags=re.M | re.I)
        speeds = [float(v) for v in re.findall(r"\$VEL\.CP\s*=\s*([\d.]+)", text, flags=re.I)]
        fast = [v for v in speeds if v > speed_limit]
    else:
        raise RoboticsError("robot programs: URScript (.script / .urscript), RAPID (.mod / .prg), KRL (.src)")
    if fast:
        warnings.append(f"Cartesian speeds above {speed_limit} m/s ({sorted(set(fast))[:5]}): run the first test in "
                        "reduced speed (T1 / manual reduced, 250 mm/s) and in simulation")
    counts: dict[str, int] = {}
    for kind in kinds:
        counts[kind] = counts.get(kind, 0) + 1
    return {"format": language, "moves": counts, "total_moves": len(kinds),
            "speeds_found": sorted(set(speeds))[:20], "max_speed": max(speeds) if speeds else None,
            "warnings": warnings}
