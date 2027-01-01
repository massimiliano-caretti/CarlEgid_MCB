"""
Hydrostatics of a hull given by offsets (engine/domains/engineering/naval/hull.py), computed by direct integration:

  - each section polygon is clipped by the water plane (a half-plane, so heel and trim are the same operation) and
    its area, centroid and wetted girth are exact for the polygon;
  - the section values are integrated along the length with Simpson's rule when the stations are evenly spaced and
    odd in number, the trapezoidal rule otherwise (and always when a compartment is flooded, so that its boundaries
    are integration limits);
  - the waterplane (area, centre of flotation, transverse and longitudinal second moments) comes from the
    half-breadths at the local draft of each station.

Upright hydrostatics at any draft and trim (displacement, LCB, KB, Awp, LCF, BMt, BML, KMt, KML, TPC, MCT 1 cm, the
form coefficients, wetted surface by girths), hydrostatic curves over drafts, Bonjean curves, and the equilibrium
draft and trim of a loading (displacement and LCG) by Newton iteration. Lengths in metres, x from the aft end of
the offsets, trim positive by the stern (T aft - T forward over the offsets length).
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from engine.domains.engineering.naval import NavalError
from engine.domains.engineering.naval.hull import Hull

G = 9.80665
WATER = {"sea": 1025.0, "salt": 1025.0, "fresh": 1000.0, "lake": 1000.0, "river": 1000.0}
EPS = 1e-12


def density(water: object = "sea") -> float:
    if isinstance(water, (int, float)):
        rho = float(water)
    else:
        text = str(water or "sea").strip().lower()
        if text in WATER:
            return WATER[text]
        from engine.domains.engineering.mechanics import units
        rho = units.q(text, "density", "water density")
    if not 900 <= rho <= 1100:
        raise NavalError(f"water density {rho:g} kg/m³ is not water (sea 1025, fresh 1000)")
    return rho


# --------------------------------------------------------------------------- #
# Polygons
# --------------------------------------------------------------------------- #

def clip(polygon: np.ndarray, a: float, b: float, c: float) -> tuple[np.ndarray, list[bool]]:
    """Sutherland-Hodgman clip of a closed polygon to the half-plane a*y + b*z <= c. Returns the clipped vertices
    and, for each of its edges, whether the edge lies on the cut line (the waterline, not wetted hull)."""
    out: list[tuple[float, float]] = []
    count = len(polygon)
    if count == 0:
        return np.zeros((0, 2)), []
    normal = np.array([a, b])
    values = polygon @ normal - c
    for k in range(count):
        p, q = polygon[k], polygon[(k + 1) % count]
        vp, vq = values[k], values[(k + 1) % count]
        if vp <= 0:
            out.append((p[0], p[1]))
        if (vp <= 0) != (vq <= 0):
            point = p + vp / (vp - vq) * (q - p)
            out.append((point[0], point[1]))
    clipped = np.asarray(out) if out else np.zeros((0, 2))
    level = clipped @ normal - c if len(clipped) else np.zeros(0)
    flags = [bool(abs(level[k]) < 1e-9 and abs(level[(k + 1) % len(clipped)]) < 1e-9) for k in range(len(clipped))]
    return clipped, flags


def polygon_properties(polygon: np.ndarray) -> tuple[float, float, float]:
    """(area, first moment about z (A*y_c), first moment about y (A*z_c)) of a closed polygon (signed area made
    positive)."""
    if len(polygon) < 3:
        return 0.0, 0.0, 0.0
    y, z = polygon[:, 0], polygon[:, 1]
    y1, z1 = np.roll(y, -1), np.roll(z, -1)
    cross = y * z1 - y1 * z
    area = cross.sum() / 2
    if abs(area) < EPS:
        return 0.0, 0.0, 0.0
    my = ((y + y1) * cross).sum() / 6
    mz = ((z + z1) * cross).sum() / 6
    sign = 1.0 if area > 0 else -1.0
    return area * sign, my * sign, mz * sign


def girth(polygon: np.ndarray, flags: list[bool]) -> float:
    if len(polygon) < 2:
        return 0.0
    edges = np.roll(polygon, -1, axis=0) - polygon
    lengths = np.hypot(edges[:, 0], edges[:, 1])
    return float(sum(length for length, cut in zip(lengths, flags) if not cut))


# --------------------------------------------------------------------------- #
# Integration along the length
# --------------------------------------------------------------------------- #

def weights(x: np.ndarray, segment_factor: np.ndarray | None = None) -> np.ndarray:
    """Station weights w such that w @ f integrates f(x): Simpson for even spacing and an odd count (no factors),
    trapezoid otherwise; segment_factor multiplies each interval (flooded compartments)."""
    n = x.size
    steps = np.diff(x)
    if segment_factor is None and n % 2 == 1 and np.allclose(steps, steps[0], rtol=1e-9, atol=1e-12):
        w = np.ones(n)
        w[1:-1:2], w[2:-1:2] = 4.0, 2.0
        return w * steps[0] / 3
    factor = np.ones(n - 1) if segment_factor is None else np.asarray(segment_factor, dtype=float)
    w = np.zeros(n)
    w[:-1] += factor * steps / 2
    w[1:] += factor * steps / 2
    return w


def local_drafts(hull: Hull, draft: float, trim: float) -> np.ndarray:
    return draft - trim * (hull.x - hull.midship) / hull.length


# --------------------------------------------------------------------------- #
# Upright (or inclined) section integration
# --------------------------------------------------------------------------- #

def _edges(hull: Hull) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """All section edges of the hull at once: start points, end points, station index and whether the edge runs
    along the demihull's centreline (half-breadth 0 at both ends: the keel rising forward, the stem; no hull
    surface there, so it is not wetted girth) (cached on the hull)."""
    cached = getattr(hull, "_edges_cache", None)
    if cached is not None and cached[0] == hull.centres:
        return cached[1]
    starts, ends, index, centreline = [], [], [], []
    for i in range(hull.x.size):
        for centre, polygon in zip(hull.centres, hull.section(i)):
            following = np.roll(polygon, -1, axis=0)
            starts.append(polygon)
            ends.append(following)
            index.append(np.full(len(polygon), i))
            centreline.append((np.abs(polygon[:, 0] - centre) < EPS) & (np.abs(following[:, 0] - centre) < EPS))
    edges = (np.vstack(starts), np.vstack(ends), np.concatenate(index), np.concatenate(centreline))
    hull._edges_cache = (hull.centres, edges)
    return edges


def sections(hull: Hull, a: float, b: float, cuts: np.ndarray) -> dict[str, np.ndarray]:
    """Per station: immersed area, A*y_c, A*z_c and wetted girth for the half-plane a*y + b*z <= cuts[i].

    Vectorised over every edge of every section: each edge is clipped to the half-plane, and the shoelace sums use
    coordinates relative to a point of the cut line, where the closing segments along the waterline contribute
    nothing, so only the clipped hull edges are summed (exact for any number of immersed pieces)."""
    n = hull.x.size
    starts, ends, index, centreline = _edges(hull)
    normal = np.array([a, b]) / math.hypot(a, b)
    level = np.asarray(cuts, dtype=float)[index] / math.hypot(a, b)
    origin = level[:, None] * normal
    p, q = starts - origin, ends - origin
    vp, vq = p @ normal, q @ normal
    inside_p, inside_q = vp <= 0, vq <= 0
    keep = inside_p | inside_q
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(inside_p != inside_q, vp / (vp - vq), 0.0)
    crossing = p + t[:, None] * (q - p)
    p = np.where((~inside_p)[:, None], crossing, p)
    q = np.where((~inside_q)[:, None], crossing, q)
    p, q, idx, on_centreline = p[keep], q[keep], index[keep], centreline[keep]
    cross = p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]
    area = np.bincount(idx, cross, n) / 2
    my = np.bincount(idx, (p[:, 0] + q[:, 0]) * cross, n) / 6 + area * origin_station(origin, index, n, 0)
    mz = np.bincount(idx, (p[:, 1] + q[:, 1]) * cross, n) / 6 + area * origin_station(origin, index, n, 1)
    wet = np.bincount(idx, np.where(on_centreline, 0.0, np.hypot(q[:, 0] - p[:, 0], q[:, 1] - p[:, 1])), n)
    return {"area": area, "my": my, "mz": mz, "girth": wet}


def origin_station(origin: np.ndarray, index: np.ndarray, n: int, axis: int) -> np.ndarray:
    values = np.zeros(n)
    values[index] = origin[:, axis]
    return values


def volume_and_centre(hull: Hull, draft: float, trim: float = 0.0,
                      segment_factor: np.ndarray | None = None) -> tuple[float, float, float]:
    parts = sections(hull, 0.0, 1.0, local_drafts(hull, draft, trim))
    w = weights(hull.x, segment_factor)
    volume = float(w @ parts["area"])
    if volume <= EPS:
        return 0.0, hull.midship, 0.0
    return volume, float(w @ (parts["area"] * hull.x)) / volume, float(w @ parts["mz"]) / volume


def hydrostatics(hull: Hull, draft: float, trim: float = 0.0, rho: float = 1025.0,
                 segment_factor: np.ndarray | None = None) -> dict:
    """Hydrostatic particulars at a draft (at the middle of the offsets length) and trim."""
    drafts = local_drafts(hull, draft, trim)
    parts = sections(hull, 0.0, 1.0, drafts)
    w = weights(hull.x, segment_factor)
    volume = float(w @ parts["area"])
    if volume <= EPS:
        raise NavalError(f"the hull is out of the water at draft {draft:g} m")
    lcb = float(w @ (parts["area"] * hull.x)) / volume
    kb = float(w @ parts["mz"]) / volume
    tcb = float(w @ parts["my"]) / volume
    half = np.array([hull.halfbreadth(i, float(drafts[i])) for i in range(hull.x.size)])
    count = len(hull.centres)
    breadth = 2 * half * count
    awp = float(w @ breadth)
    notes = []
    if np.any(drafts >= hull.depth):
        notes.append("the deck is immersed at some stations: the waterplane there is taken at the deck edge")
    if awp <= EPS:
        raise NavalError("no waterplane at this draft")
    lcf = float(w @ (breadth * hull.x)) / awp
    it = float(w @ sum(2 / 3 * half ** 3 + 2 * half * c ** 2 for c in hull.centres))
    il = float(w @ (breadth * hull.x ** 2)) - awp * lcf ** 2
    lwl = 0.0
    positive = np.nonzero(half > 0)[0]
    if positive.size:
        # the waterline ends at the next station without breadth (half-breadths are linear between stations)
        first, last = max(positive[0] - 1, 0), min(positive[-1] + 1, hull.x.size - 1)
        lwl = float(hull.x[last] - hull.x[first])
    bwl = 2 * float(half.max())
    amax = float(parts["area"].max()) / count
    mean_draft = float(draft)
    displacement = rho * volume
    bmt, bml = it / volume, il / volume
    out = {
        "draft_mid_m": mean_draft, "trim_m": float(trim),
        "draft_aft_m": float(draft + trim / 2), "draft_fwd_m": float(draft - trim / 2),
        "volume_m3": volume, "displacement_t": displacement / 1000, "water_density_kg_m3": rho,
        "LCB_m": lcb, "KB_m": kb, "TCB_m": tcb,
        "waterplane_area_m2": awp, "LCF_m": lcf,
        "BMt_m": bmt, "BMl_m": bml, "KMt_m": kb + bmt, "KMl_m": kb + bml,
        "TPC_t_per_cm": rho * awp / 100 / 1000,
        "MCT1cm_t_m": displacement / 1000 * bml / (100 * hull.length),
        "wetted_surface_m2": float(w @ parts["girth"]),
        "Lwl_m": lwl, "Bwl_m": bwl,
    }
    if lwl > 0 and bwl > 0 and draft > 0:
        demi = volume / count
        out.update({
            "Cb": demi / (lwl * bwl * draft), "Cm": amax / (bwl * draft),
            "Cp": demi / (amax * lwl) if amax > 0 else None, "Cwp": awp / count / (lwl * bwl),
            "slenderness_L_over_vol13": lwl / demi ** (1 / 3),
        })
    if count > 1:
        out["overall_beam_m"] = bwl + (max(hull.centres) - min(hull.centres))
        out["note_coefficients"] = "form coefficients of one demihull"
    out["note_MCT"] = "MCT 1 cm uses BMl for GMl (KG not given; the difference is small for ships)"
    if notes:
        out["warnings"] = notes
    out["_parts"] = parts
    out["_half"] = half
    return out


def draft_for_volume(hull: Hull, volume: float, trim: float = 0.0,
                     segment_factor: np.ndarray | None = None) -> float:
    """Draft (middle of the length) at which the hull displaces a volume, at a given trim (bisection)."""
    if volume <= 0:
        raise NavalError("the displacement must be positive")
    low, high = float(hull.z[0]) - abs(trim), float(hull.z[-1]) + abs(trim)
    top, _, _ = volume_and_centre(hull, high, trim, segment_factor)
    if top < volume:
        raise NavalError(f"the hull sinks: its volume up to the deck is {top:.4g} m³, less than the "
                         f"{volume:.4g} m³ needed")
    for _ in range(80):
        middle = (low + high) / 2
        if volume_and_centre(hull, middle, trim, segment_factor)[0] < volume:
            low = middle
        else:
            high = middle
        if high - low < 1e-9:
            break
    return (low + high) / 2


def equilibrium(hull: Hull, displacement_kg: float, lcg: float, rho: float = 1025.0,
                segment_factor: np.ndarray | None = None) -> dict:
    """Draft and trim at which buoyancy equals the weight and the LCB lies under the LCG (Newton iteration, both
    residuals to 1e-7 relative)."""
    volume = displacement_kg / rho
    draft = draft_for_volume(hull, volume, 0.0, segment_factor)
    trim = 0.0
    length = hull.length
    for _ in range(60):
        v, lcb, _ = volume_and_centre(hull, draft, trim, segment_factor)
        r1, r2 = (v - volume) / volume, (lcb - lcg) / length
        if abs(r1) < 1e-8 and abs(r2) < 1e-7:
            break
        h1, h2 = 1e-5 * max(draft, 0.01), 1e-5 * length
        v_d, lcb_d, _ = volume_and_centre(hull, draft + h1, trim, segment_factor)
        v_t, lcb_t, _ = volume_and_centre(hull, draft, trim + h2, segment_factor)
        jac = np.array([[(v_d - v) / volume / h1, (v_t - v) / volume / h2],
                        [(lcb_d - lcb) / length / h1, (lcb_t - lcb) / length / h2]])
        try:
            step = np.linalg.solve(jac, -np.array([r1, r2]))
        except np.linalg.LinAlgError:
            raise NavalError("no trim equilibrium found (singular system)") from None
        limit = 0.25 * hull.depth
        scale = min(1.0, limit / max(abs(step[0]), 1e-12), limit / max(abs(step[1]), 1e-12))
        draft += step[0] * scale
        trim += step[1] * scale
    else:
        raise NavalError("no trim equilibrium found: the LCG may be outside the hull's buoyancy range")
    v, lcb, kb = volume_and_centre(hull, draft, trim, segment_factor)
    if abs(v - volume) / volume > 1e-5 or abs(lcb - lcg) > 1e-4 * length:
        raise NavalError("no trim equilibrium found: the LCG may be outside the hull's buoyancy range")
    return {"draft_mid_m": draft, "trim_m": trim, "draft_aft_m": draft + trim / 2, "draft_fwd_m": draft - trim / 2,
            "LCB_m": lcb, "KB_m": kb, "volume_m3": v}


def curves(hull: Hull, drafts: Sequence[float], rho: float = 1025.0) -> list[dict]:
    rows = []
    for draft in drafts:
        data = hydrostatics(hull, float(draft), 0.0, rho)
        rows.append({k: v for k, v in data.items() if not k.startswith(("_", "note", "warnings", "draft_aft",
                                                                         "draft_fwd", "trim"))})
    return rows


def bonjean(hull: Hull, levels: Sequence[float] | None = None) -> dict:
    """Sectional area of every station up to each height (Bonjean curves)."""
    heights = np.asarray(levels if levels is not None else hull.z, dtype=float)
    table = []
    for i in range(hull.x.size):
        areas = []
        for height in heights:
            areas.append(sum(polygon_properties(clip(p, 0.0, 1.0, float(height))[0])[0] for p in hull.section(i)))
        table.append({"x_m": float(hull.x[i]), "areas_m2": areas})
    return {"heights_m": heights.tolist(), "stations": table}


def check_box(length: float, beam: float, draft: float, rho: float = 1025.0) -> dict:
    """Exact values of a box barge (the independent check of the integration)."""
    volume = length * beam * draft
    return {"volume_m3": volume, "KB_m": draft / 2, "BMt_m": beam ** 2 / (12 * draft),
            "BMl_m": length ** 2 / (12 * draft), "displacement_t": rho * volume / 1000}


def check_wigley(length: float, beam: float, draft: float) -> dict:
    """Exact values of the Wigley hull y = B/2 (1 - (2x/L)^2)(1 - (z/T)^2)."""
    volume = 4 / 9 * length * beam * draft
    return {"volume_m3": volume, "KB_m": 0.625 * draft, "BMt_m": (8 / 210) * beam ** 3 * length / volume,
            "waterplane_area_m2": 2 / 3 * length * beam}


def section_area_at(hull: Hull, i: int, height: float) -> float:
    return sum(polygon_properties(clip(p, 0.0, 1.0, height)[0])[0] for p in hull.section(i))


def rotated_bounds(hull: Hull, angle: float) -> tuple[float, float]:
    s, c = math.sin(angle), math.cos(angle)
    values = [p @ np.array([-s, c]) for i in range(hull.x.size) for p in hull.section(i)]
    allv = np.concatenate(values)
    return float(allv.min()), float(allv.max())
