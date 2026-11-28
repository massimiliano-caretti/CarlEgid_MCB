"""
Statics and structures by the direct stiffness method (numpy), linear elastic, small displacements:

  frame   plane frames: nodes, members (E, A, I), supports (fixed / pin / roller_x / roller_y / springs), nodal
          forces and moments, linearly varying loads perpendicular to a member; displacements, reactions, member end
          forces (N, V, M) and the internal-force diagrams of every member; statically indeterminate structures too
  beam    a straight beam on any supports (continuous beams, cantilevers, propped / fixed ends) with point loads,
          moments and distributed (uniform / trapezoidal) loads: the beam is cut at every support and load point
          and subdivided, so nodal values are exact for Euler-Bernoulli beams; shear / moment / deflection diagrams,
          maxima, bending stress when the section is given
  truss   pin-jointed plane trusses: member axial forces (tension +), reactions
  buckling Euler critical load with the effective length factor, the Johnson parabola for short columns and the
          Eurocode 3 reduction factor chi (buckling curves a0..d)

The "check" of every solution is the global equilibrium of the applied loads and the computed reactions (sum of
forces and of moments about the origin), independent of the stiffness solution, plus the joint equilibrium of the
truss. Sign conventions: global x right, y up, moments counter-clockwise positive; in the beam diagrams the moment is
positive when it sags the beam, the shear V = dM/dx, loads positive DOWNWARD. Shear deformation is neglected.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.sections import si_properties
from engine.domains.engineering.mechanics.units import q, q_opt

SUPPORTS = {"fixed": (0, 1, 2), "pin": (0, 1), "hinge": (0, 1), "roller": (1,), "roller_y": (1,),
            "roller_x": (0,), "slider": (0, 2), "free": ()}           # slider: rotation and x held, y free


class StructureError(ValueError):
    pass


def _local_stiffness(e: float, a: float, i: float, length: float) -> np.ndarray:
    k = np.zeros((6, 6))
    ea, ei = e * a / length, e * i
    l2, l3 = length ** 2, length ** 3
    k[0, 0] = k[3, 3] = ea
    k[0, 3] = k[3, 0] = -ea
    k[1, 1] = k[4, 4] = 12 * ei / l3
    k[1, 4] = k[4, 1] = -12 * ei / l3
    k[1, 2] = k[2, 1] = k[1, 5] = k[5, 1] = 6 * ei / l2
    k[2, 4] = k[4, 2] = k[4, 5] = k[5, 4] = -6 * ei / l2
    k[2, 2] = k[5, 5] = 4 * ei / length
    k[2, 5] = k[5, 2] = 2 * ei / length
    return k


def _rotation(c: float, s: float) -> np.ndarray:
    t = np.zeros((6, 6))
    for block in (0, 3):
        t[block, block] = t[block + 1, block + 1] = c
        t[block, block + 1] = s
        t[block + 1, block] = -s
        t[block + 2, block + 2] = 1
    return t


def _stable(k_ff: np.ndarray) -> bool:
    """False for a mechanism: a singular (or numerically singular) stiffness matrix of the free degrees of freedom."""
    diag = np.sqrt(np.abs(np.diag(k_ff)))
    if np.any(diag == 0):
        return False
    scaled = k_ff / np.outer(diag, diag)                  # Jacobi scaling: the condition reflects the topology
    condition = np.linalg.cond(scaled)
    return bool(np.isfinite(condition) and condition < 1e12)


def _fixed_end(q1: float, q2: float, length: float) -> np.ndarray:
    """Equivalent nodal loads (local) of a perpendicular load varying from q1 to q2 (N/m, along local +y)."""
    return np.array([0.0, length * (7 * q1 + 3 * q2) / 20, length ** 2 * (3 * q1 + 2 * q2) / 60,
                     0.0, length * (3 * q1 + 7 * q2) / 20, -length ** 2 * (2 * q1 + 3 * q2) / 60])


def solve_frame(nodes: Sequence[Sequence[float]], members: Sequence[dict], supports: dict, loads: Sequence[dict] = (),
                member_loads: Sequence[dict] = (), samples: int = 21) -> dict:
    """
    nodes [[x, y] in m]; members [{i, j, E (Pa), A (m²), I (m⁴)}] (0-based node indices); supports {node: kind |
    {kind, kx, ky, kr (spring stiffnesses)}}; loads [{node, Fx, Fy, M}] (N, N·m); member_loads [{member, q1, q2}]
    (N/m along the member's local +y, which is 90° counter-clockwise from i -> j).
    Values are SI floats here; the public wrappers read units.
    """
    xy = np.asarray(nodes, dtype=float)
    n = len(xy)
    if n < 2 or not members:
        raise StructureError("give at least two nodes and one member")
    ndof = 3 * n
    big_k = np.zeros((ndof, ndof))
    f = np.zeros(ndof)
    data = []
    for index, m in enumerate(members):
        i, j = int(m["i"]), int(m["j"])
        if not (0 <= i < n and 0 <= j < n) or i == j:
            raise StructureError(f"member {index}: bad node indices {i}, {j}")
        dx, dy = xy[j] - xy[i]
        length = math.hypot(dx, dy)
        if length <= 0:
            raise StructureError(f"member {index} has zero length")
        e, a, inertia = float(m["E"]), float(m["A"]), float(m["I"])
        if min(e, a) <= 0 or inertia < 0:
            raise StructureError(f"member {index}: E and A must be positive, I not negative")
        c, s = dx / length, dy / length
        t = _rotation(c, s)
        k_global = t.T @ _local_stiffness(e, a, inertia, length) @ t
        dofs = [3 * i, 3 * i + 1, 3 * i + 2, 3 * j, 3 * j + 1, 3 * j + 2]
        big_k[np.ix_(dofs, dofs)] += k_global
        data.append({"i": i, "j": j, "L": length, "c": c, "s": s, "T": t, "k": _local_stiffness(e, a, inertia, length),
                     "dofs": dofs, "q": [], "fe": np.zeros(6)})
    for load in member_loads:
        index = int(load["member"])
        if not 0 <= index < len(data):
            raise StructureError(f"member load on member {index}: no such member")
        q1 = float(load.get("q1", load.get("q", 0.0)))
        q2 = float(load.get("q2", q1))
        member = data[index]
        fe = _fixed_end(q1, q2, member["L"])
        member["fe"] = member["fe"] + fe
        member["q"].append((q1, q2))
        f[member["dofs"]] += member["T"].T @ fe
    for load in loads:
        node = int(load["node"])
        if not 0 <= node < n:
            raise StructureError(f"load on node {node}: no such node")
        f[3 * node: 3 * node + 3] += [float(load.get("Fx", 0)), float(load.get("Fy", 0)), float(load.get("M", 0))]
    fixed: set[int] = set()
    springs = np.zeros(ndof)
    for raw_node, spec in (supports or {}).items():
        node = int(raw_node)
        if not 0 <= node < n:
            raise StructureError(f"support on node {node}: no such node")
        kind = spec if isinstance(spec, str) else str(spec.get("kind") or spec.get("type") or "free")
        if kind not in SUPPORTS:
            raise StructureError(f"support {kind!r}: one of {', '.join(SUPPORTS)}")
        fixed.update(3 * node + d for d in SUPPORTS[kind])
        if isinstance(spec, dict):
            for d, key in enumerate(("kx", "ky", "kr")):
                if spec.get(key):
                    springs[3 * node + d] += float(spec[key])
    # rotations of nodes reached only by members without bending stiffness are restrained (truss-like joints)
    for node in range(n):
        attached = [m for m in data if node in (m["i"], m["j"])]
        if attached and all(m["k"][2, 2] == 0 for m in attached):
            fixed.add(3 * node + 2)
    big_k_s = big_k + np.diag(springs)
    free = [d for d in range(ndof) if d not in fixed]
    k_ff = big_k_s[np.ix_(free, free)]
    if not free:
        raise StructureError("every degree of freedom is restrained")
    if not _stable(k_ff):
        raise StructureError("the structure is a mechanism (it can move without deforming): add supports or members")
    d = np.zeros(ndof)
    d[free] = np.linalg.solve(k_ff, f[free])
    reactions_all = big_k @ d - f                         # = -k_spring·d at a spring, the reaction at a support
    reactions = {}
    for node in range(n):
        dofs = [3 * node + k for k in range(3)]
        if any(dof in fixed or springs[dof] for dof in dofs):
            reactions[node] = np.array([reactions_all[dof] if (dof in fixed or springs[dof]) else 0.0
                                        for dof in dofs])
    results = []
    for index, member in enumerate(data):
        local_d = member["T"] @ d[member["dofs"]]
        p = member["k"] @ local_d - member["fe"]          # end forces acting ON the member (local)
        results.append(_member_diagram(index, member, p, samples))
    # equilibrium check: applied loads + reactions
    total = np.zeros(3)
    for load in loads:
        node = int(load["node"])
        fx, fy, mz = float(load.get("Fx", 0)), float(load.get("Fy", 0)), float(load.get("M", 0))
        total += [fx, fy, mz + xy[node, 0] * fy - xy[node, 1] * fx]
    for member in data:
        nx, ny = -member["s"], member["c"]                     # local +y in global coordinates
        xi, yi = xy[member["i"]]
        for q1, q2 in member["q"]:
            length = member["L"]
            resultant = (q1 + q2) / 2 * length                 # ∫q ds
            first_moment = length ** 2 * (q1 / 6 + q2 / 3)     # ∫s·q ds (t × n = 1)
            total += [resultant * nx, resultant * ny, (xi * ny - yi * nx) * resultant + first_moment]
    for node, r in reactions.items():
        total += [r[0], r[1], r[2] + xy[node, 0] * r[1] - xy[node, 1] * r[0]]
    scale_f = max(1.0, float(np.max(np.abs(f))) if f.size else 1.0)
    restrained = len(fixed) + int(np.count_nonzero(springs))
    degree = 3 * len(data) + restrained - 3 * n
    return {
        "displacements": [{"node": k, "ux_mm": d[3 * k] * 1e3, "uy_mm": d[3 * k + 1] * 1e3,
                           "rotation_mrad": d[3 * k + 2] * 1e3} for k in range(n)],
        "reactions": [{"node": k, "Rx_kN": r[0] / 1e3, "Ry_kN": r[1] / 1e3, "M_kNm": r[2] / 1e3}
                      for k, r in reactions.items()],
        "members": results,
        "static_indeterminacy": degree,
        "check": {"method": "global equilibrium of loads and reactions (ΣFx, ΣFy, ΣM about the origin)",
                  "residual_N": [float(total[0]), float(total[1])], "residual_Nm": float(total[2]),
                  "agrees": bool(abs(total[0]) < 1e-6 * scale_f and abs(total[1]) < 1e-6 * scale_f
                                 and abs(total[2]) < 1e-6 * scale_f * max(1.0, float(np.max(np.abs(xy)))))},
        "_d": d,
    }


def _member_diagram(index: int, member: dict, p: np.ndarray, samples: int) -> dict:
    length = member["L"]
    xs = np.linspace(0, length, max(2, samples))
    q_terms = member["q"]

    def load_integrals(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        shear = np.zeros_like(x)
        moment = np.zeros_like(x)
        for q1, q2 in q_terms:
            shear += q1 * x + (q2 - q1) * x ** 2 / (2 * length)
            moment += q1 * x ** 2 / 2 + (q2 - q1) * x ** 3 / (6 * length)
        return shear, moment

    qs, qm = load_integrals(xs)
    normal = -p[0] * np.ones_like(xs)                   # tension positive
    shear = p[1] + qs
    moment = -p[2] + p[1] * xs + qm                     # sagging positive (for a member running left to right)
    k = int(np.argmax(np.abs(moment)))
    return {"member": index, "nodes": [member["i"], member["j"]], "length_m": length,
            "end_i": {"N_kN": normal[0] / 1e3, "V_kN": shear[0] / 1e3, "M_kNm": moment[0] / 1e3},
            "end_j": {"N_kN": normal[-1] / 1e3, "V_kN": shear[-1] / 1e3, "M_kNm": moment[-1] / 1e3},
            "M_max_kNm": moment[k] / 1e3, "at_m": float(xs[k]),
            "_x": xs, "_N": normal, "_V": shear, "_M": moment}


# --------------------------------------------------------------------------- #
# Public operations (units read here)
# --------------------------------------------------------------------------- #

def _material_section(args: dict) -> tuple[float, float, float, dict]:
    props = si_properties(args.get("section")) if args.get("section") else {}
    e = q(args.get("E", "210 GPa"), "stress", "E")
    a = q(args["A"], "area", "A") if args.get("A") is not None else props.get("A", 1.0)
    inertia = q(args["I"], "second_moment", "I") if args.get("I") is not None else props.get("I")
    if inertia is None:
        raise StructureError("give the section (section {shape...} or I)")
    return e, a, inertia, props


def frame(nodes: Sequence, members: Sequence[dict], supports: dict, loads: Sequence[dict] = (),
          member_loads: Sequence[dict] = (), E: Any = "210 GPa", A: Any = None, I: Any = None,
          section: dict | None = None) -> dict:
    """Plane frame with units: nodes in m (or '…mm' strings); member E / A / I / section override the defaults."""
    default = {"E": E, "A": A, "I": I, "section": section}
    pts = [[q(x, "length", "node x"), q(y, "length", "node y")] for x, y in nodes]
    mem = []
    for m in members:
        merged = {**default, **{k: v for k, v in m.items() if v is not None}}
        e, a, inertia, _ = _material_section(merged)
        mem.append({"i": m["i"], "j": m["j"], "E": e, "A": a, "I": inertia})
    nodal = [{"node": ld["node"], "Fx": q(ld.get("Fx", 0), "force", "Fx"), "Fy": q(ld.get("Fy", 0), "force", "Fy"),
              "M": q(ld.get("M", 0), "torque", "M")} for ld in loads]
    distributed = []
    for ld in member_loads:
        q1 = q(ld.get("q1", ld.get("q", 0)), "linear_load", "q1")
        distributed.append({"member": ld["member"], "q1": q1, "q2": q(ld["q2"], "linear_load", "q2")
                            if ld.get("q2") is not None else q1})
    result = solve_frame(pts, mem, supports, nodal, distributed)
    result.pop("_d")
    for m in result["members"]:
        for key in ("_x", "_N", "_V", "_M"):
            m.pop(key)
    result["notes"] = ["linear elastic, small displacements, Euler-Bernoulli members (no shear deformation), rigid "
                       "joints; member loads act perpendicular to the member (local +y = 90° counter-clockwise from "
                       "node i to node j)"]
    return result


def beam(length: Any, supports: Sequence[dict], loads: Sequence[dict] = (), E: Any = "210 GPa", I: Any = None,
         section: dict | None = None, elements: int = 200, yield_strength: Any = None) -> dict:
    """
    supports [{at, type: pin|roller|fixed|spring, k}]; loads [{type: point, at, F} | {type: moment, at, M}
    | {type: udl, from, to, w} | {type: linear, from, to, w1, w2}] — F and w positive DOWNWARD, M counter-clockwise.
    """
    span = q(length, "length", "length")
    if span <= 0:
        raise StructureError("the length must be positive")
    e, _a, inertia, props = _material_section({"E": E, "I": I, "section": section, "A": "1 m2"})
    cuts = {0.0, span}
    support_list = []
    for sup in supports:
        at = q(sup.get("at", 0), "length", "support at")
        if not -1e-12 <= at <= span * (1 + 1e-12):
            raise StructureError(f"support at {at} m is outside the beam")
        support_list.append((min(max(at, 0.0), span), str(sup.get("type") or "pin"), sup))
        cuts.add(min(max(at, 0.0), span))
    point_loads, moments, spans = [], [], []
    for ld in loads:
        kind = str(ld.get("type") or ("point" if "F" in ld else "udl")).lower()
        if kind in ("point", "force", "concentrated"):
            at = q(ld["at"], "length", "load at")
            point_loads.append((at, q(ld["F"], "force", "F")))
            cuts.add(at)
        elif kind in ("moment", "couple"):
            at = q(ld["at"], "length", "moment at")
            moments.append((at, q(ld["M"], "torque", "M")))
            cuts.add(at)
        elif kind in ("udl", "uniform", "distributed", "linear", "trapezoidal", "triangular"):
            start = q(ld.get("from", 0), "length", "load from")
            end = q(ld.get("to", length), "length", "load to")
            w1 = q(ld.get("w1", ld.get("w", 0)), "linear_load", "w1")
            w2 = q(ld["w2"], "linear_load", "w2") if ld.get("w2") is not None else w1
            if end <= start:
                raise StructureError("a distributed load needs from < to")
            spans.append((start, end, w1, w2))
            cuts.update((start, end))
        else:
            raise StructureError(f"load type {kind!r}: point, moment, udl, linear")
    for at in [c for c in cuts]:
        if not -1e-12 <= at <= span * (1 + 1e-12):
            raise StructureError(f"position {at} m is outside the beam (0..{span} m)")
    key_points = sorted(cuts)
    xs: list[float] = []
    per = max(1, int(elements) // max(1, len(key_points) - 1))
    for a, b in zip(key_points, key_points[1:]):
        if b - a < 1e-12:
            continue
        xs.extend(np.linspace(a, b, per + 1)[:-1].tolist())
    xs.append(span)
    xs_arr = np.array(xs)

    def node_at(x: float) -> int:
        return int(np.argmin(np.abs(xs_arr - x)))

    nodes = [[x, 0.0] for x in xs]
    # the beam carries no axial load: an axial stiffness of the order of the bending one keeps the matrix well
    # conditioned without changing the bending solution
    axial_area = 12 * inertia / (span / max(1, len(xs) - 1)) ** 2
    members = [{"i": k, "j": k + 1, "E": e, "A": axial_area, "I": inertia} for k in range(len(xs) - 1)]
    supports_map: dict[int, Any] = {}
    restraints = 0
    for at, kind, sup in support_list:
        node = node_at(at)
        if kind == "spring":
            supports_map[node] = {"kind": "free", "ky": q(sup.get("k"), "stiffness", "k"),
                                  "kr": q(sup["kr"], "rotational_stiffness", "kr") if sup.get("kr") else 0}
        elif kind in ("pin", "roller", "fixed", "hinge", "sliding_clamp"):
            supports_map[node] = {"fixed": "fixed", "sliding_clamp": "slider"}.get(kind, "roller")
        else:
            raise StructureError(f"support type {kind!r}: pin, roller, fixed, sliding_clamp, spring")
        restraints += {"fixed": 2, "spring": 1 + bool(sup.get("kr"))}.get(kind, 1)
    if not any(v in ("fixed", "slider") for v in supports_map.values()):
        first = min(supports_map) if supports_map else None
        if first is not None:                         # the beam has no axial load: one horizontal restraint
            spec = supports_map[first]
            supports_map[first] = "pin" if spec == "roller" else spec
            if isinstance(spec, dict):
                spec["kx"] = 1e3 * e * 1.0
    nodal = [{"node": node_at(at), "Fy": -f} for at, f in point_loads]
    nodal += [{"node": node_at(at), "M": m} for at, m in moments]
    member_loads = []
    for start, end, w1, w2 in spans:
        for index, (a, b) in enumerate(zip(xs, xs[1:])):
            if a >= start - 1e-12 and b <= end + 1e-12:
                wa = w1 + (w2 - w1) * (a - start) / (end - start)
                wb = w1 + (w2 - w1) * (b - start) / (end - start)
                member_loads.append({"member": index, "q1": -wa, "q2": -wb})
    solved = solve_frame(nodes, members, supports_map, nodal, member_loads, samples=2)
    d = solved["_d"]
    deflection = d[1::3]
    shear = np.array([m["_V"][0] for m in solved["members"]] + [solved["members"][-1]["_V"][-1]])
    shear_right = np.array([solved["members"][0]["_V"][0]] + [m["_V"][-1] for m in solved["members"]])
    moment = np.array([m["_M"][0] for m in solved["members"]] + [solved["members"][-1]["_M"][-1]])
    k_m, k_v, k_d = int(np.argmax(np.abs(moment))), int(np.argmax(np.maximum(np.abs(shear), np.abs(shear_right)))), \
        int(np.argmax(np.abs(deflection)))
    reactions = []
    for at, kind, _sup in support_list:
        node = node_at(at)
        r = next((x for x in solved["reactions"] if x["node"] == node), None)
        reactions.append({"at_m": at, "type": kind, "R_kN (up +)": r["Ry_kN"] if r else 0.0,
                          "M_kNm": r["M_kNm"] if r and kind == "fixed" else 0.0})
    result = {
        "span_m": span, "EI_kNm2": e * inertia / 1e3, "reactions": reactions,
        "M_max_kNm": moment[k_m] / 1e3, "M_max_at_m": xs[k_m],
        "V_max_kN": max(abs(shear[k_v]), abs(shear_right[k_v])) / 1e3, "V_max_at_m": xs[k_v],
        "deflection_max_mm": deflection[k_d] * 1e3, "deflection_max_at_m": xs[k_d],
        "span_over_deflection": (span / abs(deflection[k_d])) if deflection[k_d] else None,
        "static_indeterminacy": max(0, restraints - 2),
        "check": solved["check"],
        "diagram": _decimate(xs_arr, moment, shear, deflection, 41),
        "_x": xs_arr, "_V": shear, "_M": moment, "_v": deflection,
    }
    if props:
        result["section"] = props["name"]
    w = props.get("W") if props else None
    if w:
        sigma = abs(moment[k_m]) / w
        result["sigma_max_MPa"] = sigma / 1e6
        fy = q_opt(yield_strength, "stress", "yield_strength")
        if fy:
            result["safety_factor_yield"] = fy / sigma if sigma else None
    warnings = []
    if deflection[k_d] and span / abs(deflection[k_d]) < 50:
        warnings.append("deflection larger than span/50: outside the small-displacement theory, check the input")
    if result.get("sigma_max_MPa", 0) > 3000:
        warnings.append("bending stress above 3000 MPa: physically absurd for real materials, check units / section")
    if result.get("safety_factor_yield") is not None and result["safety_factor_yield"] < 1:
        warnings.append("the section YIELDS (safety factor below 1)")
    if warnings:
        result["warnings"] = warnings
    return result


def _decimate(x: np.ndarray, moment: np.ndarray, shear: np.ndarray, deflection: np.ndarray, count: int) -> list:
    picks = sorted(set(np.linspace(0, len(x) - 1, count).astype(int).tolist()
                       + [int(np.argmax(np.abs(moment))), int(np.argmax(np.abs(deflection)))]))
    return [{"x_m": round(float(x[k]), 6), "V_kN": float(shear[k]) / 1e3, "M_kNm": float(moment[k]) / 1e3,
             "v_mm": float(deflection[k]) * 1e3} for k in picks]


def truss(nodes: Sequence, members: Sequence[Sequence[int]], supports: dict, loads: Sequence[dict],
          E: Any = "210 GPa", A: Any = "1000 mm2") -> dict:
    """Pin-jointed plane truss: members [[i, j]] or [{i, j, A}]; supports {node: pin | roller_x | roller_y}."""
    pts = np.array([[q(x, "length", "node x"), q(y, "length", "node y")] for x, y in nodes])
    n = len(pts)
    e = q(E, "stress", "E")
    default_a = q(A, "area", "A")
    mem = []
    for m in members:
        i, j = (m["i"], m["j"]) if isinstance(m, dict) else (m[0], m[1])
        area = q(m["A"], "area", "A") if isinstance(m, dict) and m.get("A") is not None else default_a
        mem.append((int(i), int(j), area))
    k = np.zeros((2 * n, 2 * n))
    f = np.zeros(2 * n)
    geometry = []
    for i, j, area in mem:
        if not (0 <= i < n and 0 <= j < n) or i == j:
            raise StructureError(f"member {i}-{j}: bad node indices")
        dx, dy = pts[j] - pts[i]
        length = math.hypot(dx, dy)
        if length <= 0:
            raise StructureError(f"member {i}-{j} has zero length")
        c, s = dx / length, dy / length
        block = e * area / length * np.array([[c * c, c * s], [c * s, s * s]])
        dofs = [2 * i, 2 * i + 1, 2 * j, 2 * j + 1]
        local = np.block([[block, -block], [-block, block]])
        k[np.ix_(dofs, dofs)] += local
        geometry.append((i, j, length, c, s, area))
    for ld in loads:
        node = int(ld["node"])
        f[2 * node] += q(ld.get("Fx", 0), "force", "Fx")
        f[2 * node + 1] += q(ld.get("Fy", 0), "force", "Fy")
    fixed = set()
    for raw, kind in supports.items():
        node = int(raw)
        kind = str(kind)
        dofs = {"pin": (0, 1), "fixed": (0, 1), "hinge": (0, 1), "roller_x": (0,), "roller_y": (1,),
                "roller": (1,)}.get(kind)
        if dofs is None:
            raise StructureError(f"truss support {kind!r}: pin, roller (vertical reaction), roller_x, roller_y")
        fixed.update(2 * node + d for d in dofs)
    free = [d for d in range(2 * n) if d not in fixed]
    k_ff = k[np.ix_(free, free)]
    if not _stable(k_ff):
        raise StructureError("the truss is a mechanism (unstable): add members or supports")
    d = np.zeros(2 * n)
    d[free] = np.linalg.solve(k_ff, f[free])
    reactions_all = k @ d - f
    forces = []
    joint = np.zeros(2 * n)
    for (i, j, length, c, s, area) in geometry:
        elongation = (d[2 * j] - d[2 * i]) * c + (d[2 * j + 1] - d[2 * i + 1]) * s
        axial = e * area / length * elongation
        forces.append({"member": [i, j], "N_kN": axial / 1e3, "state": "tension" if axial > 0 else "compression",
                       "stress_MPa": axial / area / 1e6, "length_m": length})
        joint[2 * i: 2 * i + 2] += axial * np.array([c, s])
        joint[2 * j: 2 * j + 2] -= axial * np.array([c, s])
    residual = joint + f + np.array([reactions_all[k_] if k_ in fixed else 0.0 for k_ in range(2 * n)])
    scale_f = max(1.0, float(np.max(np.abs(f))))
    degree = len(mem) + len(fixed) - 2 * n
    return {"members": forces,
            "reactions": [{"node": node, "Rx_kN": reactions_all[2 * node] / 1e3 if 2 * node in fixed else 0.0,
                           "Ry_kN": reactions_all[2 * node + 1] / 1e3 if 2 * node + 1 in fixed else 0.0}
                          for node in sorted({dof // 2 for dof in fixed})],
            "displacements_mm": [[d[2 * k_] * 1e3, d[2 * k_ + 1] * 1e3] for k_ in range(n)],
            "static_indeterminacy": degree,
            "check": {"method": "equilibrium of every joint with the member forces (method of joints)",
                      "max_residual_N": float(np.max(np.abs(residual))),
                      "agrees": bool(np.max(np.abs(residual)) < 1e-6 * scale_f)},
            "notes": ["members are pin-ended and carry axial force only; compression members must also be checked "
                      "for buckling (operation buckling)"]}


K_FACTORS = {"pinned-pinned": 1.0, "fixed-free": 2.0, "fixed-pinned": 0.699, "fixed-fixed": 0.5,
             "fixed-guided": 1.0}
EC3_ALPHA = {"a0": 0.13, "a": 0.21, "b": 0.34, "c": 0.49, "d": 0.76}


def buckling(length: Any, E: Any = "210 GPa", I: Any = None, A: Any = None, section: dict | None = None,
             ends: str = "pinned-pinned", K: float | None = None, yield_strength: Any = None, load: Any = None,
             curve: str = "", gamma_m1: float = 1.0) -> dict:
    """Euler critical load (effective length K·L), slenderness, Johnson for short columns, EC3 chi with a curve."""
    span = q(length, "length", "length")
    e = q(E, "stress", "E")
    props = si_properties(section) if section else {}
    inertia = q(I, "second_moment", "I") if I is not None else props.get("I")
    area = q(A, "area", "A") if A is not None else props.get("A")
    if section and section.get("axis") == "weak":
        weak = section.copy()
        weak.pop("axis")
        from engine.domains.engineering.mechanics.sections import section as section_props

        p = section_props(str(weak.pop("shape", weak.pop("profile", ""))), **weak)
        inertia = p["Iy_cm4"] * 1e-8
    if not inertia or not area:
        raise StructureError("give I and A (or a section)")
    factor = float(K) if K is not None else K_FACTORS.get(ends)
    if factor is None:
        raise StructureError(f"ends {ends!r}: {', '.join(K_FACTORS)} (or give K)")
    le = factor * span
    p_cr = math.pi ** 2 * e * inertia / le ** 2
    r = math.sqrt(inertia / area)
    slender = le / r
    out = {"effective_length_m": le, "K": factor, "P_cr_euler_kN": p_cr / 1e3, "radius_of_gyration_mm": r * 1e3,
           "slenderness": slender, "sigma_cr_euler_MPa": p_cr / area / 1e6}
    fy = q_opt(yield_strength, "stress", "yield_strength")
    if fy:
        limit = math.sqrt(2 * math.pi ** 2 * e / fy)
        out["transition_slenderness"] = limit
        if slender < limit:
            sigma = fy - (fy * slender / (2 * math.pi)) ** 2 / e
            out["regime"] = "short / intermediate column: Johnson parabola governs"
            out["P_cr_johnson_kN"] = sigma * area / 1e3
            out["P_cr_kN"] = out["P_cr_johnson_kN"]
        else:
            out["regime"] = "slender column: Euler governs"
            out["P_cr_kN"] = out["P_cr_euler_kN"]
        if curve:
            alpha = EC3_ALPHA.get(curve.lower())
            if alpha is None:
                raise StructureError(f"buckling curve {curve!r}: a0, a, b, c, d")
            lam = math.sqrt(area * fy / p_cr)
            phi = 0.5 * (1 + alpha * (lam - 0.2) + lam ** 2)
            chi = min(1.0, 1 / (phi + math.sqrt(max(phi ** 2 - lam ** 2, 0.0))))
            out["EN1993"] = {"curve": curve, "lambda_bar": lam, "phi": phi, "chi": chi,
                             "Nb_Rd_kN": chi * area * fy / gamma_m1 / 1e3, "gamma_M1": gamma_m1}
    else:
        out["P_cr_kN"] = out["P_cr_euler_kN"]
    applied = q_opt(load, "force", "load")
    if applied:
        out["safety_factor"] = out["P_cr_kN"] * 1e3 / applied
        if "EN1993" in out:
            out["EN1993"]["utilisation"] = applied / (out["EN1993"]["Nb_Rd_kN"] * 1e3)
    # No independent check: (π²E/λ²)·A is the Euler formula itself rearranged
    out["check"] = unverified_check("Euler closed form (and the EN 1993 curve when given); no second method")
    return out
