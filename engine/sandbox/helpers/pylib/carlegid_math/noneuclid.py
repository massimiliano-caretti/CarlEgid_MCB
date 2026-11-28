"""
Non-Euclidean geometry, with explicit anti-confusion rules: every operation DECLARES the space, the model and the
curvature (Result.space) and uses only the formulas of THAT model; Euclidean formulas are never the default.

  hyperbolic plane (K = -1/R^2) in four models, converted through the hyperboloid:
      disk        Poincare disk |z| < 1 (conformal: true angles; geodesics = arcs orthogonal to the unit circle)
      halfplane   upper half-plane Im w > 0 (conformal; geodesics = vertical lines and semicircles on the real axis)
      klein       Beltrami-Klein disk (geodesics = straight chords; angles NOT true)
      hyperboloid upper sheet of -t^2 + x^2 + y^2 = -1 in Minkowski space (t > 0)
  sphere of radius R (K = +1/R^2): points as (lat, lon) in degrees or unit vectors; elliptic plane = the sphere with
      antipodal points identified (distances at most pi R / 2)
  Riemannian geometry: any metric tensor g in coordinates -> Christoffel symbols, Riemann, Ricci, scalar curvature,
      geodesic equations; presets (sphere, hyperbolic half-plane / disk, Schwarzschild, FLRW, Minkowski); numeric
      geodesics and parallel transport.

Checks (consistency rules of the item): distances computed in the declared model AND in a second model; triangle
angles by the law of cosines of THAT geometry AND by the conformal model (tangent directions after moving the vertex
to the centre); angle sum < 180 deg (hyperbolic), = 180 (Euclidean), > 180 (spherical); area from Gauss-Bonnet
(R^2 * |pi - angle sum|) AND by a second formula (L'Huilier on the sphere); curvature tensors checked by their
symmetries, the first Bianchi identity, Brioschi in 2D and the known value of each preset; numeric geodesics and
parallel transport checked by the conservation of g(v, v).
"""

from __future__ import annotations

import cmath
import math
import re

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, close, numbers, same_function, sympy, tidy

MODELS = ("disk", "halfplane", "klein", "hyperboloid")
MODEL_NAMES = {"disk": "Poincare disk", "halfplane": "Poincare upper half-plane", "klein": "Beltrami-Klein disk",
               "hyperboloid": "hyperboloid (Minkowski) model"}


def hyperbolic_space(model: str, R: float) -> dict:
    return {"space": "hyperbolic plane H^2", "model": MODEL_NAMES[model],
            "curvature": f"K = -1/R^2 = {-1 / (R * R):.6g} (R = {R:g})",
            "rule": "hyperbolic formulas of this model only; never Euclidean ones"}


def spherical_space(R: float, elliptic: bool = False) -> dict:
    return {"space": "elliptic plane (sphere with antipodes identified)" if elliptic else "sphere S^2",
            "model": "unit vectors / latitude-longitude on a sphere", "curvature": f"K = +1/R^2 = {1 / (R * R):.6g} "
            f"(R = {R:g})", "rule": "spherical trigonometry only; never Euclidean formulas"}


# --------------------------------------------------------------------------- #
# Hyperbolic models (unit curvature; distances scale with R, areas with R^2)
# --------------------------------------------------------------------------- #

def to_hyperboloid(model: str, point) -> tuple[float, float, float]:
    if model == "hyperboloid":
        t, x, y = (float(v) for v in point)
        if t <= 0 or abs(-t * t + x * x + y * y + 1) > 1e-9 * max(1.0, t * t):
            raise MathLabError("a hyperboloid point satisfies -t^2 + x^2 + y^2 = -1 with t > 0")
        return t, x, y
    u, v = (float(c) for c in point)
    if model == "halfplane":
        if v <= 0:
            raise MathLabError("half-plane points have y > 0")
        w = complex(u, v)
        z = (w - 1j) / (w + 1j)                 # Cayley transform: half-plane -> disk
        return to_hyperboloid("disk", (z.real, z.imag))
    r2 = u * u + v * v
    if r2 >= 1:
        raise MathLabError(f"{MODEL_NAMES[model]} points lie inside the unit circle")
    if model == "klein":
        t = 1 / math.sqrt(1 - r2)
        return t, u * t, v * t
    if model == "disk":
        return (1 + r2) / (1 - r2), 2 * u / (1 - r2), 2 * v / (1 - r2)
    raise MathLabError(f"model: one of {', '.join(MODELS)}")


def from_hyperboloid(model: str, h) -> tuple:
    t, x, y = h
    if model == "hyperboloid":
        return t, x, y
    if model == "disk":
        return x / (1 + t), y / (1 + t)
    if model == "klein":
        return x / t, y / t
    if model == "halfplane":
        z = complex(x / (1 + t), y / (1 + t))
        w = 1j * (1 + z) / (1 - z)              # inverse Cayley transform: disk -> half-plane
        return w.real, w.imag
    raise MathLabError(f"model: one of {', '.join(MODELS)}")


def distance_in(model: str, p, q) -> float:
    """Unit-curvature distance with the formula OF THE MODEL (no conversion)."""
    if model == "disk":
        a, b = complex(*p), complex(*q)
        return math.acosh(1 + 2 * abs(a - b) ** 2 / ((1 - abs(a) ** 2) * (1 - abs(b) ** 2)))
    if model == "halfplane":
        return math.acosh(1 + ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) / (2 * p[1] * q[1]))
    if model == "klein":
        dot = p[0] * q[0] + p[1] * q[1]
        return math.acosh(max(1.0, (1 - dot) / math.sqrt((1 - p[0] ** 2 - p[1] ** 2) * (1 - q[0] ** 2 - q[1] ** 2))))
    if model == "hyperboloid":
        return math.acosh(max(1.0, p[0] * q[0] - p[1] * q[1] - p[2] * q[2]))
    raise MathLabError(f"model: one of {', '.join(MODELS)}")


def model_point(model: str, value, name: str = "point") -> list[float]:
    """
    A point of a model: a list of coordinates ([x, y], [t, x, y] for the hyperboloid), or for the plane models a
    complex number as people write it ("0.5i", "0.3+0.2i", "1-2j", 0.5 = 0.5 + 0i), the usual way to give points of
    the disk and the half-plane.
    """
    if model == "hyperboloid" or isinstance(value, (list, tuple)):
        values = numbers(value, name)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        values = [float(value), 0.0]
    else:
        text = str(value or "").strip().lower().replace(" ", "").replace("*", "")
        if re.search(r"[ij]", text):
            text = re.sub(r"(^|[+\-])([ij])$", r"\g<1>1\2", text).replace("i", "j")
            try:
                z = complex(text)
            except ValueError:
                raise MathLabError(f"{name}: cannot read the complex number {value!r}") from None
            values = [z.real, z.imag]
        else:
            values = numbers(value, name)
    if model != "hyperboloid" and len(values) == 1:
        values = [values[0], 0.0]
    return values


def _model(args: dict) -> str:
    model = str(args.get("model") or "").lower().replace(" ", "").replace("-", "").replace("_", "")
    model = {"poincare": "disk", "poincaredisk": "disk", "upperhalfplane": "halfplane", "uhp": "halfplane",
             "beltramiklein": "klein", "minkowski": "hyperboloid", "lorentz": "hyperboloid"}.get(model, model)
    if model not in MODELS:
        raise MathLabError(f"declare the model: one of {', '.join(MODELS)} (anti-confusion rule: no default)")
    return model


def _radius(args: dict) -> float:
    R = float(args.get("radius") or args.get("R") or 1)
    if R <= 0:
        raise MathLabError("the curvature radius R must be positive (K = -1/R^2)")
    return R


@operation("noneuclid", "hyperbolic point converted between the Poincare disk, upper half-plane, Klein disk and "
                        "hyperboloid models; round trip checked")
def hyperbolic_point(args: dict, ctx) -> Result:
    """model (disk | halfplane | klein | hyperboloid), point (2 coordinates, 3 for the hyperboloid)"""
    model = _model(args)
    h = to_hyperboloid(model, model_point(model, args.get("point"), "point"))
    images = {m: from_hyperboloid(m, h) for m in MODELS}
    result = Result(value=images, method="conversions through the hyperboloid (Cayley transform for the half-plane)",
                    space=hyperbolic_space(model, 1.0))
    back = to_hyperboloid(model, images[model])
    result.check("round trip back to the hyperboloid", all(close(a, b, 10) for a, b in zip(h, back)), "same point")
    origin = to_hyperboloid("disk", (0.0, 0.0))
    distances = [distance_in(m, from_hyperboloid(m, origin), images[m]) for m in MODELS]
    result.check("distance from the centre is the same in all four models", max(distances) - min(distances) < 1e-9,
                 f"{distances[0]:.12g}")
    return result


@operation("noneuclid", "hyperbolic distance between two points of a declared model (curvature -1/R^2), computed with "
                        "that model's metric and cross-checked in a second model")
def hyperbolic_distance(args: dict, ctx) -> Result:
    """model, p, q (points of that model), radius R (default 1)"""
    model = _model(args)
    R = _radius(args)
    p, q = model_point(model, args.get("p"), "p"), model_point(model, args.get("q"), "q")
    hp, hq = to_hyperboloid(model, p), to_hyperboloid(model, q)
    d = R * distance_in(model, p, q)
    result = Result(value={"distance": d}, method=f"metric of the {MODEL_NAMES[model]}", space=hyperbolic_space(model, R))
    other = "hyperboloid" if model != "hyperboloid" else "disk"
    d2 = R * distance_in(other, from_hyperboloid(other, hp), from_hyperboloid(other, hq))
    result.check(f"same distance in the {MODEL_NAMES[other]}", close(d, d2, 9), f"{d2:.12g}")
    euclid = math.dist(p, q)
    result.notes.append(f"for comparison only: the Euclidean length of the segment in the picture is {euclid:.6g} "
                        "(NOT the hyperbolic distance)")
    return result


def _to_disk(model: str, point) -> complex:
    return complex(*from_hyperboloid("disk", to_hyperboloid(model, point)))


def _angle_at(a: complex, b: complex, c: complex) -> float:
    """True angle at a between the geodesics to b and to c (disk model, conformal): move a to 0 by a Mobius map,
    where geodesics through 0 are diameters."""
    def move(z):
        return (z - a) / (1 - a.conjugate() * z)

    u, v = move(b), move(c)
    angle = abs(cmath.phase(v / u))
    return angle


@operation("noneuclid", "hyperbolic triangle from three vertices: sides, angles (law of cosines AND conformal "
                        "tangent directions), angle sum < 180 deg, area = R^2 (pi - angle sum) (Gauss-Bonnet)")
def hyperbolic_triangle(args: dict, ctx) -> Result:
    """model, vertices (three points of the model), radius R (default 1)"""
    model = _model(args)
    R = _radius(args)
    vertices = [model_point(model, v, "vertex") for v in (args.get("vertices") or [])]
    if len(vertices) != 3:
        raise MathLabError("three vertices")
    A, B, C = vertices
    a, b, c = (distance_in(model, B, C), distance_in(model, A, C), distance_in(model, A, B))
    if min(a, b, c) <= 0:
        raise MathLabError("the vertices must be distinct")

    def law(opposite, s1, s2):
        value = (math.cosh(s1) * math.cosh(s2) - math.cosh(opposite)) / (math.sinh(s1) * math.sinh(s2))
        return math.acos(max(-1.0, min(1.0, value)))

    angles = (law(a, b, c), law(b, a, c), law(c, a, b))
    total = sum(angles)
    area = R * R * (math.pi - total)
    result = Result(value={"sides": [R * a, R * b, R * c], "angles_deg": [math.degrees(x) for x in angles],
                           "angle_sum_deg": math.degrees(total), "area": area, "defect_deg": 180 - math.degrees(total)},
                    method="hyperbolic law of cosines cos C = (cosh a cosh b - cosh c) / (sinh a sinh b)",
                    space=hyperbolic_space(model, R))
    da, db, dc = (_to_disk(model, v) for v in (A, B, C))
    conformal = (_angle_at(da, db, dc), _angle_at(db, da, dc), _angle_at(dc, da, db))
    result.check("angles from the tangent directions in the conformal disk model (second method)",
                 all(close(x, y, 9) for x, y in zip(angles, conformal)),
                 ", ".join(f"{math.degrees(x):.10g}" for x in conformal))
    result.check("angle sum < 180 deg (hyperbolic rule)", total < math.pi, f"{math.degrees(total):.10g} deg")
    result.check("Gauss-Bonnet: area = -(1/K)(pi - angle sum) > 0", area > 0, f"{area:.12g}")
    result.notes.append("angles are true angles in every model, but only the disk and half-plane PICTURES show "
                        "them undistorted (the Klein model does not)")
    return result


@operation("noneuclid", "the hyperbolic geodesic through two points, drawn in the disk or half-plane model "
                        "(circle orthogonal to the boundary, or a line), orthogonality checked")
def hyperbolic_geodesic(args: dict, ctx) -> Result:
    """model ('disk' | 'halfplane'), p, q"""
    model = _model(args)
    if model not in ("disk", "halfplane"):
        raise MathLabError("geodesics are drawn in the disk or half-plane model (in the Klein model they are chords)")
    p, q = model_point(model, args.get("p"), "p"), model_point(model, args.get("q"), "q")
    result = Result(space=hyperbolic_space(model, 1.0), method="geodesics of the model")
    if model == "halfplane":
        a, b = complex(*p), complex(*q)
        direct = math.acosh(1 + abs(a - b) ** 2 / (2 * a.imag * b.imag))
        if abs(p[0] - q[0]) < 1e-14:
            result.value = {"kind": "vertical half-line", "x": p[0]}
            # second method: the distance along the geodesic from its ideal endpoints (x and infinity)
            along = abs(math.log(b.imag / a.imag))
            result.check("distance along the geodesic (ideal endpoints) = half-plane distance formula",
                         close(along, direct, 9), f"{along:.12g} vs {direct:.12g}")
            return result
        centre = ((q[0] ** 2 + q[1] ** 2) - (p[0] ** 2 + p[1] ** 2)) / (2 * (q[0] - p[0]))
        radius = math.hypot(p[0] - centre, p[1])
        result.value = {"kind": "semicircle centred on the real axis", "centre": [centre, 0.0], "radius": radius,
                        "ideal_endpoints": [centre - radius, centre + radius]}
        along = _cross_ratio_distance(a, b, complex(centre - radius, 0), complex(centre + radius, 0))
        result.check("distance from the cross-ratio with the ideal endpoints = half-plane distance formula",
                     close(along, direct, 9), f"{along:.12g} vs {direct:.12g}")
        return result
    a, b = complex(*p), complex(*q)
    cross = a.real * b.imag - a.imag * b.real
    if abs(cross) < 1e-14:
        result.value = {"kind": "diameter (straight line through the centre)"}
        tip = a if abs(a) > abs(b) else b
        if abs(tip) < 1e-14:
            return result                               # the same point twice: nothing to compare
        end = tip / abs(tip)
        direct = math.acosh(1 + 2 * abs(a - b) ** 2 / ((1 - abs(a) ** 2) * (1 - abs(b) ** 2)))
        along = _cross_ratio_distance(a, b, end, -end)
        result.check("distance from the cross-ratio with the ideal endpoints = disk distance formula",
                     close(along, direct, 9), f"{along:.12g} vs {direct:.12g}")
        return result
    # the circle through a, b and the inverse point a* = a / |a|^2 is orthogonal to the unit circle
    if abs(a) < 1e-14:
        a, b = b, a
    inverse = a / abs(a) ** 2
    centre = _circumcentre(a, b, inverse)
    radius = abs(a - centre)
    result.value = {"kind": "arc of a circle orthogonal to the unit circle", "centre": [centre.real, centre.imag],
                    "radius": radius}
    result.check("orthogonality: |centre|^2 = 1 + radius^2", close(abs(centre) ** 2, 1 + radius ** 2, 9),
                 f"{abs(centre) ** 2:.12g} vs {1 + radius ** 2:.12g}")
    result.check("both points on the circle", close(abs(b - centre), radius, 9), "equidistant")
    return result


def _cross_ratio_distance(a: complex, b: complex, end1: complex, end2: complex) -> float:
    """Hyperbolic distance of two points of a geodesic from its two ideal endpoints (the cross-ratio formula)."""
    return abs(math.log(abs(a - end2) * abs(b - end1) / (abs(a - end1) * abs(b - end2))))


def _circumcentre(a: complex, b: complex, c: complex) -> complex:
    d = 2 * (a.real * (b.imag - c.imag) + b.real * (c.imag - a.imag) + c.real * (a.imag - b.imag))
    ux = (abs(a) ** 2 * (b.imag - c.imag) + abs(b) ** 2 * (c.imag - a.imag) + abs(c) ** 2 * (a.imag - b.imag)) / d
    uy = (abs(a) ** 2 * (c.real - b.real) + abs(b) ** 2 * (a.real - c.real) + abs(c) ** 2 * (b.real - a.real)) / d
    return complex(ux, uy)


# --------------------------------------------------------------------------- #
# Sphere and elliptic plane
# --------------------------------------------------------------------------- #

def _unit(point) -> tuple[float, float, float]:
    values = numbers(point, "point")
    if len(values) == 2:                        # latitude, longitude in degrees
        lat, lon = (math.radians(v) for v in values)
        return math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)
    norm = math.sqrt(sum(v * v for v in values))
    if norm == 0:
        raise MathLabError("a point on the sphere cannot be the zero vector")
    return tuple(v / norm for v in values)


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _central(a, b) -> float:
    return math.atan2(math.sqrt(sum(c * c for c in _cross(a, b))), _dot(a, b))


@operation("noneuclid", "great-circle distance on a sphere of radius R (or in the elliptic plane), by atan2 of the "
                        "cross / dot product and by the haversine formula")
def spherical_distance(args: dict, ctx) -> Result:
    """p, q ([lat, lon] in degrees or 3D vectors), radius R (default 1; 6371.0088 for the Earth in km),
    elliptic (true: antipodal points identified)"""
    R = _radius(args)
    elliptic = bool(args.get("elliptic"))
    a, b = _unit(args.get("p")), _unit(args.get("q"))
    angle = _central(a, b)
    if elliptic:
        angle = min(angle, math.pi - angle)
    result = Result(value={"distance": R * angle, "central_angle_deg": math.degrees(angle)},
                    method="atan2(|a x b|, a . b)", space=spherical_space(R, elliptic))
    lat1, lon1 = math.asin(a[2]), math.atan2(a[1], a[0])
    lat2, lon2 = math.asin(b[2]), math.atan2(b[1], b[0])
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    haversine = 2 * math.asin(min(1.0, math.sqrt(h)))
    if elliptic:
        haversine = min(haversine, math.pi - haversine)
    result.check("haversine formula", close(haversine, angle, 9), f"{math.degrees(haversine):.12g} deg")
    result.notes.append("Earth as a sphere (R = 6371 km): geodesic distances on the ellipsoid differ up to ~0.5%")
    return result


@operation("noneuclid", "spherical triangle from vertices or from three sides / angles: spherical laws of cosines, "
                        "angle sum > 180 deg, area = R^2 x spherical excess (Girard) checked by L'Huilier's formula")
def spherical_triangle(args: dict, ctx) -> Result:
    """vertices (three [lat, lon] / vectors) or sides (three arcs in degrees) or angles (three in degrees);
    radius R (default 1)"""
    R = _radius(args)
    if args.get("vertices"):
        A, B, C = (_unit(v) for v in args["vertices"])
        a, b, c = _central(B, C), _central(A, C), _central(A, B)
        vectors = (A, B, C)
    elif args.get("sides"):
        a, b, c = (math.radians(v) for v in numbers(args["sides"], "sides"))
        if not (0 < min(a, b, c) and max(a, b, c) < math.pi and a + b + c < 2 * math.pi
                and a < b + c and b < a + c and c < a + b):
            raise MathLabError("no spherical triangle has these sides: each in (0, 180) deg, each less than the sum "
                               "of the other two, all three less than 360 deg")
        vectors = None
    elif args.get("angles"):
        al, be, ga = (math.radians(v) for v in numbers(args["angles"], "angles"))
        if al + be + ga <= math.pi:
            raise MathLabError("a spherical triangle has an angle sum > 180 deg")
        if not (0 < min(al, be, ga) and max(al, be, ga) < math.pi and al + be + ga < 3 * math.pi):
            raise MathLabError("spherical triangle angles are each in (0, 180) deg with a sum in (180, 540) deg")
        cosines = [(math.cos(x) + math.cos(y) * math.cos(z)) / (math.sin(y) * math.sin(z))
                   for x, y, z in ((al, be, ga), (be, al, ga), (ga, al, be))]  # polar law of cosines
        if any(abs(value) > 1 + 1e-12 for value in cosines):
            raise MathLabError("no spherical triangle has these angles (each exterior angle must be less than the sum "
                               "of the other two)")
        a, b, c = (math.acos(max(-1.0, min(1.0, value))) for value in cosines)
        vectors = None
    else:
        raise MathLabError("give vertices, sides or angles")

    def angle(opposite, s1, s2):
        return math.acos(max(-1.0, min(1.0, (math.cos(opposite) - math.cos(s1) * math.cos(s2))
                                       / (math.sin(s1) * math.sin(s2)))))

    angles = (angle(a, b, c), angle(b, a, c), angle(c, a, b))
    excess = sum(angles) - math.pi
    result = Result(value={"sides_arc_deg": [math.degrees(x) for x in (a, b, c)],
                           "sides_length": [R * x for x in (a, b, c)], "angles_deg": [math.degrees(x) for x in angles],
                           "angle_sum_deg": math.degrees(sum(angles)), "spherical_excess_deg": math.degrees(excess),
                           "area": R * R * excess},
                    method="spherical law of cosines; Girard's theorem area = R^2 E", space=spherical_space(R))
    s = (a + b + c) / 2
    product = math.tan(s / 2) * math.tan((s - a) / 2) * math.tan((s - b) / 2) * math.tan((s - c) / 2)
    lhuilier = 4 * math.atan(math.sqrt(max(0.0, product)))
    result.check("L'Huilier's formula for the excess (from the sides only)", close(lhuilier, excess, 8),
                 f"{math.degrees(lhuilier):.12g} deg")
    result.check("angle sum > 180 deg (spherical rule)", sum(angles) > math.pi, f"{math.degrees(sum(angles)):.10g} deg")
    if vectors:
        A, B, C = vectors

        def tangent_angle(P, Q, S):
            t1 = [q - _dot(P, Q) * p for p, q in zip(P, Q)]
            t2 = [s_ - _dot(P, S) * p for p, s_ in zip(P, S)]
            return math.acos(max(-1.0, min(1.0, _dot(t1, t2) / math.sqrt(_dot(t1, t1) * _dot(t2, t2)))))

        direct = (tangent_angle(A, B, C), tangent_angle(B, A, C), tangent_angle(C, A, B))
        result.check("angles between the tangent vectors at each vertex (second method)",
                     all(close(x, y, 8) for x, y in zip(angles, direct)), "same angles")
    return result


# --------------------------------------------------------------------------- #
# Riemannian geometry
# --------------------------------------------------------------------------- #

PRESETS = {
    "sphere": ("theta phi", "[[R**2, 0], [0, R**2*sin(theta)**2]]", "sphere of radius R", "2/R**2"),
    "hyperbolic_halfplane": ("x y", "[[R**2/y**2, 0], [0, R**2/y**2]]", "hyperbolic half-plane", "-2/R**2"),
    "poincare_disk": ("x y", "[[4*R**2/(1-x**2-y**2)**2, 0], [0, 4*R**2/(1-x**2-y**2)**2]]",
                      "Poincare disk", "-2/R**2"),
    "euclidean_polar": ("r theta", "[[1, 0], [0, r**2]]", "Euclidean plane in polar coordinates", "0"),
    "minkowski": ("t x y z", "[[-1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]", "Minkowski space-time (c = 1)", "0"),
    "schwarzschild": ("t r theta phi", "[[-(1-r_s/r), 0, 0, 0], [0, 1/(1-r_s/r), 0, 0], [0, 0, r**2, 0], "
                      "[0, 0, 0, r**2*sin(theta)**2]]", "Schwarzschild exterior (G = c = 1, r_s = 2M)", "0"),
    "flrw_flat": ("t x y z", "[[-1,0,0,0],[0,a(t)**2,0,0],[0,0,a(t)**2,0],[0,0,0,a(t)**2]]",
                  "flat FLRW universe, scale factor a(t)", "6*(a(t)*Derivative(a(t), (t, 2)) + Derivative(a(t), t)**2)"
                                                                 "/a(t)**2"),
}


def _metric(args: dict):
    sp = sympy()
    preset = str(args.get("preset") or "").lower()
    if preset:
        if preset not in PRESETS:
            raise MathLabError(f"preset: one of {', '.join(PRESETS)}")
        names, text, label, known = PRESETS[preset]
    else:
        names, text, label, known = args.get("coordinates"), args.get("metric"), "given metric", None
        if not names or not text:
            raise MathLabError("give coordinates and metric (matrix), or a preset")
    coords = sp.symbols(names if isinstance(names, str) else " ".join(names), real=True)
    local = {c.name: c for c in coords}
    local.update({"R": sp.Symbol("R", positive=True), "r_s": sp.Symbol("r_s", positive=True), "a": sp.Function("a")})
    from sympy.parsing.sympy_parser import parse_expr

    if isinstance(text, str):
        g = sp.Matrix(parse_expr(text, local_dict=local))
    else:
        g = sp.Matrix([[parse_expr(str(v), local_dict=local) for v in row] for row in text])
    if g.shape[0] != g.shape[1] or g.shape[0] != len(coords):
        raise MathLabError("the metric must be an n x n matrix for n coordinates")
    if not g.is_symmetric():
        raise MathLabError("the metric tensor must be symmetric")
    known_value = parse_expr(known, local_dict=local) if known else None
    return list(coords), g, label, known_value


def christoffel(g, coords):
    sp = sympy()
    n = len(coords)
    inverse = sp.simplify(g.inv())
    return [[[sp.simplify(sum(inverse[a, d] * (sp.diff(g[d, b], coords[c]) + sp.diff(g[d, c], coords[b])
                                                - sp.diff(g[b, c], coords[d])) for d in range(n)) / 2)
              for c in range(n)] for b in range(n)] for a in range(n)]


def riemann(gamma, coords):
    """R^a_{bcd} = d_c G^a_{db} - d_d G^a_{cb} + G^a_{ce} G^e_{db} - G^a_{de} G^e_{cb}"""
    sp = sympy()
    n = len(coords)
    return [[[[sp.simplify(sp.diff(gamma[a][d][b], coords[c]) - sp.diff(gamma[a][c][b], coords[d])
                           + sum(gamma[a][c][e] * gamma[e][d][b] - gamma[a][d][e] * gamma[e][c][b] for e in range(n)))
               for d in range(n)] for c in range(n)] for b in range(n)] for a in range(n)]


@operation("noneuclid", "Riemannian / Lorentzian geometry of a metric tensor: Christoffel symbols, Riemann, Ricci, "
                        "scalar curvature, geodesic equations (presets: sphere, hyperbolic half-plane / disk, "
                        "Schwarzschild, FLRW, Minkowski); checked by symmetries, Bianchi, Brioschi, known values")
def riemannian(args: dict, ctx) -> Result:
    """preset or coordinates ('x y') + metric (matrix of expressions), include ('all' default | 'scalar')"""
    sp = sympy()
    coords, g, label, known = _metric(args)
    n = len(coords)
    gamma = christoffel(g, coords)
    Rm = riemann(gamma, coords)
    ricci = sp.Matrix(n, n, lambda b, d: tidy(sum(Rm[a][b][a][d] for a in range(n))))
    inverse = sp.simplify(g.inv())
    scalar = tidy(sum(inverse[b, d] * ricci[b, d] for b in range(n) for d in range(n)))
    signature = sorted(sp.sign(sp.N(v.subs({c: sp.Rational(1, 3) for c in coords}).subs(
        {sp.Symbol("R", positive=True): 1, sp.Symbol("r_s", positive=True): sp.Rational(1, 10)})))
        for v in g.eigenvals() if not v.has(sp.Function)) if not g.has(sp.Function("a")) else None
    lorentzian = signature is not None and signature.count(-1) == 1
    nonzero = {f"Gamma^{coords[a]}_{coords[b]}{coords[c]}": gamma[a][b][c] for a in range(n) for b in range(n)
               for c in range(b, n) if gamma[a][b][c] != 0}
    s = sp.Symbol("s")
    path = [sp.Function(c.name)(s) for c in coords]
    geodesics = []
    for a in range(n):
        acc = sp.diff(path[a], s, 2) + sum(gamma[a][b][c].subs(dict(zip(coords, path))) * sp.diff(path[b], s)
                                           * sp.diff(path[c], s) for b in range(n) for c in range(n))
        geodesics.append(f"{sp.sstr(sp.simplify(acc))} = 0")
    data = {"metric": g, "christoffel_nonzero": nonzero, "ricci": ricci, "scalar_curvature": scalar,
            "geodesic_equations": geodesics}
    if n == 2:
        data["gaussian_curvature"] = sp.simplify(scalar / 2)
    riemann_nonzero = {f"R^{coords[a]}_{coords[b]}{coords[c]}{coords[d]}": Rm[a][b][c][d] for a in range(n)
                       for b in range(n) for c in range(n) for d in range(c + 1, n) if Rm[a][b][c][d] != 0}
    data["riemann_nonzero"] = riemann_nonzero
    curvature_text = ("depends on the point" if scalar.free_symbols & set(coords) or scalar.has(sp.Function)
                      else f"scalar curvature {sp.sstr(scalar)}")
    space = {"space": label, "model": f"coordinates ({', '.join(c.name for c in coords)})",
             "curvature": curvature_text + ("" if n != 2 else f"; K = R/2 = {sp.sstr(sp.simplify(scalar / 2))}"),
             "rule": "all formulas from this metric; signature " + ("Lorentzian (-+++)" if lorentzian else
                                                                    "Riemannian" if signature else "not determined")}
    result = Result(value=data, method="SymPy tensor components (Levi-Civita connection)", space=space)
    antisym = all(sp.simplify(Rm[a][b][c][d] + Rm[a][b][d][c]) == 0 for a in range(n) for b in range(n)
                  for c in range(n) for d in range(n))
    bianchi = all(sp.simplify(Rm[a][b][c][d] + Rm[a][c][d][b] + Rm[a][d][b][c]) == 0 for a in range(n)
                  for b in range(n) for c in range(n) for d in range(n))
    result.check("antisymmetry R^a_bcd = -R^a_bdc and first Bianchi identity R^a_[bcd] = 0", antisym and bianchi,
                 "tensor identities")
    ricci_symmetric = (ricci - ricci.T).applyfunc(sp.simplify).is_zero_matrix
    result.check("Ricci tensor symmetric", ricci_symmetric, "Levi-Civita connection")
    if n == 2:
        E, F, G = g[0, 0], g[0, 1], g[1, 1]
        from carlegid_math.geometry import _brioschi

        agrees, detail = same_function(sp.simplify(scalar / 2), _brioschi(E, F, G, coords[0], coords[1]),
                                       coords, ctx.digits)
        result.check("Gaussian curvature by Brioschi's formula", agrees, detail)
    if known is not None:
        agrees = sp.simplify(scalar - known) == 0
        result.check("known scalar curvature of the preset", agrees, f"expected {sp.sstr(known)}")
    return result


def _numeric_metric(args: dict):
    import numpy as np

    sp = sympy()
    coords, g, _label, _known = _metric(args)
    values = {sp.Symbol("R", positive=True): float(args.get("R") or 1),
              sp.Symbol("r_s", positive=True): float(args.get("r_s") or 1)}
    g = g.subs(values)
    gamma = christoffel(g, coords)
    n = len(coords)
    gamma_f = sp.lambdify(coords, [[[gamma[a][b][c] for c in range(n)] for b in range(n)] for a in range(n)], "numpy")
    g_f = sp.lambdify(coords, g, "numpy")
    return coords, (lambda x: np.array(gamma_f(*x), dtype=float)), (lambda x: np.array(g_f(*x), dtype=float))


@operation("noneuclid", "numeric geodesic from a point and a velocity (or parallel transport of a vector along it): "
                        "solve_ivp with g(v, v) conservation as the check")
def geodesic_numeric(args: dict, ctx) -> Result:
    """preset or coordinates + metric, start (point), velocity, length (parameter span, default 1),
    transport (optional vector parallel-transported along the geodesic), R, r_s (preset constants)"""
    import numpy as np
    from scipy.integrate import solve_ivp

    coords, gamma, metric = _numeric_metric(args)
    n = len(coords)
    x0 = np.array(numbers(args.get("start"), "start"))
    v0 = np.array(numbers(args.get("velocity"), "velocity"))
    w0 = np.array(numbers(args["transport"], "transport")) if args.get("transport") else None
    if len(x0) != n or len(v0) != n or (w0 is not None and len(w0) != n):
        raise MathLabError(f"start, velocity and transport need {n} components (coordinates {[c.name for c in coords]})")
    span = float(args.get("length") or 1)

    def rhs(_s, y):
        x, v = y[:n], y[n:2 * n]
        G = gamma(x)
        acc = -np.einsum("abc,b,c->a", G, v, v)
        out = [v, acc]
        if w0 is not None:
            w = y[2 * n:]
            out.append(-np.einsum("abc,b,c->a", G, w, v))
        return np.concatenate(out)

    y0 = np.concatenate([x0, v0] + ([w0] if w0 is not None else []))
    solution = solve_ivp(rhs, (0, span), y0, method="DOP853", rtol=1e-11, atol=1e-12, dense_output=True)
    if not solution.success:
        raise MathLabError(f"integration failed: {solution.message}")
    end = solution.y[:, -1]
    samples = np.linspace(0, span, 6)
    norms = [float(v @ metric(x) @ v) for x, v in ((solution.sol(s)[:n], solution.sol(s)[n:2 * n]) for s in samples)]
    data = {"end_point": end[:n].tolist(), "end_velocity": end[n:2 * n].tolist(),
            "trajectory": [solution.sol(s)[:n].tolist() for s in np.linspace(0, span, 11)]}
    result = Result(value=data, method="geodesic equations integrated with SciPy solve_ivp (DOP853)",
                    space={"space": "manifold with the given metric", "model": f"coordinates {[c.name for c in coords]}",
                           "curvature": "from the metric (see the riemannian operation)"})
    drift = max(norms) - min(norms)
    result.check("g(v, v) conserved along the geodesic", abs(drift) < 1e-7 * max(1.0, abs(norms[0])),
                 f"g(v,v) from {norms[0]:.12g} to {norms[-1]:.12g}")
    if w0 is not None:
        data["transported_vector"] = end[2 * n:].tolist()
        inner = [float(w @ metric(x) @ v) for x, v, w in ((solution.sol(s)[:n], solution.sol(s)[n:2 * n],
                                                          solution.sol(s)[2 * n:]) for s in samples)]
        result.check("g(w, v) conserved by parallel transport", max(inner) - min(inner) < 1e-7 * max(1.0, abs(inner[0])),
                     f"{inner[0]:.10g} -> {inner[-1]:.10g}")
    return result



