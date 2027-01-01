"""Toolpaths: profile, pocket, drill, engrave and laser operations of a job, and their segments."""

from __future__ import annotations

import math
from dataclasses import dataclass

from engine.domains.engineering.fabrication import FabricationError

from engine.domains.engineering.fabrication.cam.geometry import Geometry, MAX_POCKET_LOOPS
from engine.domains.engineering.fabrication.cam.polygons import (
    Point, _max_inscribed_estimate, _open, area, contains, offset_rings,
)


# --------------------------------------------------------------------------- #
# Toolpaths
# --------------------------------------------------------------------------- #

@dataclass
class Job:
    operation: str                      # profile | pocket | drill | engrave | laser
    tool_diameter: float = 3.175
    depth: float = 3.0                  # mm below the stock top (positive number)
    stepdown: float = 1.0
    stepover: float = 0.4               # pocket: fraction of the tool diameter
    feed: float = 800.0                 # mm/min
    plunge: float = 300.0
    rpm: float = 12000.0
    side: str = "auto"                  # profile: auto | outside | inside | on
    safe_z: float = 5.0
    tabs: int = 0                       # holding tabs per outline (through profiles)
    tab_width: float = 6.0
    tab_height: float = 1.0
    drill_max_diameter: float = 0.0     # drill: circles up to this diameter (0 = every circle)
    peck: float = 0.0                   # drill: peck depth (0 = one plunge)
    laser_power: float = 0.8            # laser: fraction of full power
    passes: int = 1                     # laser passes
    tool_number: int = 1
    tool_name: str = ""


def _levels(depth: float, stepdown: float) -> list[float]:
    if depth <= 0 or stepdown <= 0:
        raise FabricationError("depth and stepdown must be positive")
    count = max(1, math.ceil(depth / stepdown - 1e-9))
    if count > 500:
        raise FabricationError("more than 500 passes: check depth and stepdown")
    return [-min(depth, stepdown * (k + 1)) for k in range(count)]


def _nesting(rings: list[list[Point]]) -> list[int]:
    """Depth of each ring inside the others (0 = outer)."""
    depth = []
    for i, ring in enumerate(rings):
        probe = ring[0]
        depth.append(sum(1 for j, other in enumerate(rings) if j != i and abs(area(other)) > abs(area(ring))
                         and contains(other, probe)))
    return depth


def _cut_ring(ops: list, ring: list[Point], z: float, job: Job, tabs: list[tuple[float, float]] | None = None) -> None:
    """One closed loop at depth z: rapid above the start, plunge, around, back to the start (tabs lift the cutter)."""
    start = ring[0]
    ops.append(("rapid", None, None, job.safe_z))
    ops.append(("rapid", start[0], start[1], None))
    ops.append(("rapid", None, None, 0.5))
    ops.append(("feed", None, None, z, job.plunge))
    loop = ring[1:] + [ring[0]]
    if not tabs:
        for x, y in loop:
            ops.append(("feed", x, y, None, job.feed))
        return
    # walk the loop measuring the length: lift to the tab top inside each tab interval
    tab_top = max(z, -job.depth + job.tab_height)      # the tab is tab_height tall over the final depth
    travelled, previous, raised = 0.0, start, False
    for x, y in loop:
        segment = math.dist(previous, (x, y))
        cuts = sorted({t for a, b in tabs for t in (a, b) if travelled < t < travelled + segment})
        for t in cuts:
            fraction = (t - travelled) / segment
            px, py = previous[0] + (x - previous[0]) * fraction, previous[1] + (y - previous[1]) * fraction
            ops.append(("feed", px, py, None, job.feed))
            entering = any(abs(t - a) < 1e-9 for a, _ in tabs)
            raised = entering
            ops.append(("feed", None, None, tab_top if raised else z, job.plunge))
        ops.append(("feed", x, y, None, job.feed))
        travelled += segment
        previous = (x, y)
    if raised:
        ops.append(("feed", None, None, z, job.plunge))


def _tab_intervals(ring: list[Point], count: int, width: float) -> list[tuple[float, float]]:
    perimeter = sum(math.dist(a, b) for a, b in zip(ring, ring[1:] + ring[:1]))
    if count <= 0 or perimeter <= count * width * 2:
        return []
    return [(perimeter * (k + 0.5) / count - width / 2, perimeter * (k + 0.5) / count + width / 2)
            for k in range(count)]


def toolpath(geometry: Geometry, job: Job) -> tuple[list[tuple], dict]:
    """The operations of the job (posts.write turns them into G-code) and a summary of what was planned."""
    from engine.domains.engineering.fabrication import cam   # have_shapely read on the package (tests replace it)

    if job.tool_diameter <= 0:
        raise FabricationError("tool diameter must be positive")
    radius = job.tool_diameter / 2
    ops: list[tuple] = [("comment", f"{job.operation} from {geometry.source}; {geometry.unit_note}")]
    summary: dict = {"operation": job.operation, "units": geometry.unit_note, "offsetter":
                     "shapely" if cam.have_shapely() else "built-in (checked)", "outlines": 0, "skipped": []}
    laser = job.operation == "laser"
    if not laser:
        ops.append(("tool", job.tool_number, job.tool_name or f"{job.tool_diameter:g} mm end mill"))
        ops.append(("rapid", None, None, job.safe_z))
        ops.append(("spindle", job.rpm))
    closed = [o for o in geometry.outlines if o.closed and len(_open(o.points)) >= 3]
    opened = [o for o in geometry.outlines if not o.closed]

    if job.operation == "drill":
        holes = [o.circle for o in geometry.outlines if o.circle and
                 (not job.drill_max_diameter or o.circle[1] <= job.drill_max_diameter + 1e-9)]
        if not holes:
            raise FabricationError("no circles to drill (only full circles become drill points)")
        holes.sort(key=lambda c: (round(c[0][1], 3), c[0][0]))
        for (cx, cy), diameter in holes:
            ops.append(("rapid", None, None, job.safe_z))
            ops.append(("rapid", cx, cy, None))
            ops.append(("rapid", None, None, 0.5))
            step = job.peck if job.peck > 0 else job.depth
            z = 0.0
            while z > -job.depth + 1e-9:
                z = max(-job.depth, z - step)
                ops.append(("feed", None, None, z, job.plunge))
                if z > -job.depth + 1e-9:
                    ops.append(("rapid", None, None, 0.5))
                    ops.append(("rapid", None, None, z + 0.3))
            ops.append(("rapid", None, None, job.safe_z))
            if diameter > job.tool_diameter * 1.05:
                summary["skipped"].append(f"hole {diameter:.2f} mm at ({cx:.2f}, {cy:.2f}) is larger than the "
                                          f"{job.tool_diameter:g} mm tool: drilled at its centre only (use a pocket)")
        summary["holes"] = len(holes)
        return ops, summary

    if job.operation in ("engrave", "laser"):
        levels = [0.0] * max(1, job.passes) if laser else _levels(job.depth, job.stepdown)
        paths = [(_open(o.points) + [_open(o.points)[0]]) if o.closed else o.points for o in geometry.outlines]
        if not paths:
            raise FabricationError("no outlines to follow")
        for z in levels:
            for points in paths:
                if laser:
                    ops.append(("laser_off",))
                    ops.append(("rapid", points[0][0], points[0][1], None))
                    ops.append(("laser", job.laser_power))
                    for x, y in points[1:]:
                        ops.append(("feed", x, y, None, job.feed))
                else:
                    ops.append(("rapid", None, None, job.safe_z))
                    ops.append(("rapid", points[0][0], points[0][1], None))
                    ops.append(("rapid", None, None, 0.5))
                    ops.append(("feed", None, None, z, job.plunge))
                    for x, y in points[1:]:
                        ops.append(("feed", x, y, None, job.feed))
        if laser:
            ops.append(("laser_off",))
        summary["outlines"] = len(paths)
        summary["passes"] = len(levels)
        return ops, summary

    if not closed:
        raise FabricationError(f"no closed outlines for a {job.operation} ({len(opened)} open chains: close the "
                               "drawing; inspect_file on the DXF lists the gaps)")
    rings = [_open(o.points) for o in closed]
    rings = [r if area(r) > 0 else r[::-1] for r in rings]
    depth_of = _nesting(rings)
    levels = _levels(job.depth, job.stepdown)

    if job.operation == "profile":
        plans = []
        for ring, nest in zip(rings, depth_of):
            side = job.side
            if side == "auto":
                side = "outside" if nest % 2 == 0 else "inside"
            distance = {"outside": radius, "inside": -radius, "on": 0.0}.get(side)
            if distance is None:
                raise FabricationError("side must be auto, outside, inside or on")
            path = offset_rings(ring, [], distance) if distance else [ring]
            if path is None:
                raise FabricationError("this outline cannot be offset safely by the built-in offsetter: "
                                       "SHAPELY_NEEDED")
            if not path:
                summary["skipped"].append(f"an outline smaller than the tool (inside, {abs(area(ring)):.1f} mm2)")
                continue
            plans.append((nest, path[0]))
        plans.sort(key=lambda item: -item[0])            # holes (deeper nesting) first, outer outlines last
        for _nest, ring in plans:
            tabs = _tab_intervals(ring, job.tabs, job.tab_width + job.tool_diameter)
            for index, z in enumerate(levels):
                use_tabs = tabs if (tabs and z < -(job.depth - job.tab_height) + 1e-9) else None
                _cut_ring(ops, ring, z, job, use_tabs)
        summary["outlines"] = len(plans)
        summary["passes"] = len(levels)
        summary["tabs_per_outline"] = job.tabs
        return ops, summary

    if job.operation == "pocket":
        step = job.stepover * job.tool_diameter
        if not 0 < job.stepover <= 0.9:
            raise FabricationError("stepover is a fraction of the tool diameter between 0 and 0.9")
        loops_total = 0
        for index, ring in enumerate(rings):
            if depth_of[index] % 2 == 1:
                continue                                  # holes of an outer outline are its islands
            islands = [r for j, r in enumerate(rings) if depth_of[j] == depth_of[index] + 1 and contains(ring, r[0])]
            loops: list[list[Point]] = []
            distance = -radius
            while len(loops) < MAX_POCKET_LOOPS:
                result = offset_rings(ring, islands, distance)
                if result is None:
                    reach = abs(distance) - step + radius       # how far from the outline the last loop cut
                    if loops and not islands and reach >= _max_inscribed_estimate(ring, margin=False):
                        break                                     # the last loop already reached the centre
                    if not loops:
                        raise FabricationError("this pocket cannot be offset safely by the built-in offsetter"
                                               + (" (it has islands)" if islands else "") + ": SHAPELY_NEEDED")
                    summary["skipped"].append("the built-in offsetter stopped before the centre of a pocket: "
                                              "a small core may stay uncut (shapely clears it)")
                    break
                if not result:
                    break
                loops.extend(result)
                distance -= step
            loops.reverse()                               # from the inside out
            for z in levels:
                for loop in loops:
                    _cut_ring(ops, _open(loop), z, job)
            loops_total += len(loops)
            summary["outlines"] += 1
        summary["loops"] = loops_total
        summary["passes"] = len(levels)
        return ops, summary
    raise FabricationError("operation must be profile, pocket, drill, engrave or laser")


def segments_of(ops: list[tuple], safe_z: float) -> list[tuple[tuple, tuple]]:
    """The cutting segments of the operations (for the toolpath picture)."""
    pos = [0.0, 0.0, safe_z]
    out = []
    for op in ops:
        if op[0] in ("rapid", "feed"):
            target = [op[1 + i] if op[1 + i] is not None else pos[i] for i in range(3)]
            if op[0] == "feed":
                out.append((tuple(pos), tuple(target)))
            pos = target
    return out
