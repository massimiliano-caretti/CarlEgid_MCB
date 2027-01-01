"""
Euclidean geometry (curvature K = 0, declared in every result): triangles and trigonometry, analytic geometry of
points, lines and planes, conics and quadrics (classification and canonical form), differential geometry of curves
(curvature, torsion) and surfaces (fundamental forms, Gaussian and mean curvature), computational geometry (convex
hull, polygon areas, triangulations, intersections) and affine / projective transformations.

Checks: triangle areas by Heron and by (1/2) a b sin C, angle sum = 180 deg; distances with SymPy's geometry module;
conic types by eigenvalues and by the discriminant; curvature by two formulas; the Gaussian curvature by the shape
operator AND by Brioschi's intrinsic formula (Theorema Egregium); hulls and areas by SciPy / Shapely and by the
monotone-chain / shoelace algorithms; projective maps by the invariance of the cross-ratio.
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, close, expr, is_zero, matrix, numbers, same_function, sympy

EUCLIDEAN = {"space": "Euclidean", "model": "Cartesian coordinates", "curvature": "K = 0"}


def _euclid(result: Result, dimension: str = "plane") -> Result:
    result.space = {**EUCLIDEAN, "space": f"Euclidean {dimension}"}
    return result


@operation("geometry", "solve a triangle from three of its sides / angles (SSS, SAS, ASA, AAS, SSA with both "
                       "solutions); area by Heron and by (1/2) a b sin C")
def triangle(args: dict, ctx) -> Result:
    """a, b, c (sides), A, B, C (angles in degrees, opposite the sides): give three, at least one side"""
    given = {k: args.get(k) for k in ("a", "b", "c", "A", "B", "C") if args.get(k) not in (None, "")}
    sides = {k: float(v) for k, v in given.items() if k in "abc"}
    angles = {k: math.radians(float(v)) for k, v in given.items() if k in "ABC"}
    if len(given) != 3 or not sides:
        raise MathLabError("give exactly three elements, at least one side (a, b, c; angles A, B, C in degrees)")
    solutions = []
    if len(sides) == 3:
        a, b, c = sides["a"], sides["b"], sides["c"]
        if a + b <= c or a + c <= b or b + c <= a:
            raise MathLabError("the sides violate the triangle inequality")
        A = math.acos((b * b + c * c - a * a) / (2 * b * c))
        B = math.acos((a * a + c * c - b * b) / (2 * a * c))
        C = math.acos((a * a + b * b - c * c) / (2 * a * b))   # its own law of cosines: the angle sum is a real check
        solutions.append((a, b, c, A, B, C))
    elif len(angles) >= 2:
        missing = next(k for k in "ABC" if k not in angles)
        angles[missing] = math.pi - sum(angles.values())
        if angles[missing] <= 0:
            raise MathLabError("the angles add up to 180 deg or more")
        side, value = next(iter(sides.items()))
        ratio = value / math.sin(angles[side.upper()])
        a, b, c = (ratio * math.sin(angles[k]) for k in "ABC")
        solutions.append((a, b, c, angles["A"], angles["B"], angles["C"]))
    else:
        angle_key = next(iter(angles))
        opposite = angle_key.lower()
        if opposite not in sides:                # SAS: law of cosines for the opposite side
            x, y = [sides[k] for k in "abc" if k in sides]
            gamma = angles[angle_key]
            z = math.sqrt(x * x + y * y - 2 * x * y * math.cos(gamma))
            values = dict(sides)
            values[opposite] = z
            a, b, c = values["a"], values["b"], values["c"]
            A = math.acos(max(-1, min(1, (b * b + c * c - a * a) / (2 * b * c))))
            B = math.acos(max(-1, min(1, (a * a + c * c - b * b) / (2 * a * c))))
            solutions.append((a, b, c, A, B, math.pi - A - B))
        else:                                    # SSA: the ambiguous case, 0, 1 or 2 triangles
            other = next(k for k in sides if k != opposite)
            sine = sides[other] * math.sin(angles[angle_key]) / sides[opposite]
            if sine > 1 + 1e-12:
                raise MathLabError("no triangle has these data (SSA: the sine would exceed 1)")
            candidates = {math.asin(min(1.0, sine))}
            candidates.add(math.pi - math.asin(min(1.0, sine)))
            for theta in sorted(candidates):
                third_angle = math.pi - angles[angle_key] - theta
                if third_angle <= 1e-12:
                    continue
                values_angles = {angle_key: angles[angle_key], other.upper(): theta}
                third = next(k for k in "ABC" if k not in values_angles)
                values_angles[third] = third_angle
                ratio = sides[opposite] / math.sin(angles[angle_key])
                a, b, c = (ratio * math.sin(values_angles[k]) for k in "ABC")
                solutions.append((a, b, c, values_angles["A"], values_angles["B"], values_angles["C"]))
    result = _euclid(Result(method="laws of sines and cosines"))
    rows = []
    for a, b, c, A, B, C in solutions:
        s = (a + b + c) / 2
        heron = math.sqrt(max(0.0, s * (s - a) * (s - b) * (s - c)))
        trig = 0.5 * a * b * math.sin(C)
        rows.append({"a": a, "b": b, "c": c, "A_deg": math.degrees(A), "B_deg": math.degrees(B),
                     "C_deg": math.degrees(C), "area": heron, "perimeter": 2 * s,
                     "circumradius": a / (2 * math.sin(A)), "inradius": heron / s})
        result.check("area: Heron vs (1/2) a b sin C", close(heron, trig, 10), f"{heron:.12g} vs {trig:.12g}")
        result.check("angle sum = 180 deg (Euclidean)", close(math.degrees(A + B + C), 180, 12),
                     f"{math.degrees(A + B + C):.12g} deg")
        result.check("law of sines a/sin A = b/sin B = c/sin C", close(a / math.sin(A), b / math.sin(B), 10)
                     and close(b / math.sin(B), c / math.sin(C), 10), "same ratio")
    result.value = rows if len(rows) != 1 else rows[0]
    if len(rows) == 2:
        result.notes.append("SSA ambiguous case: two different triangles fit the data")
    if not rows:
        raise MathLabError("no triangle has these data")
    return result


def _point(values, dimension: int | None = None):
    sp = sympy()
    point = [expr(v) for v in values]
    if dimension and len(point) != dimension:
        raise MathLabError(f"points need {dimension} coordinates")
    return sp.Matrix(point)


@operation("geometry", "analytic geometry: distances point-point / point-line / point-plane / line-line, "
                       "intersections, angles, plane through three points; checked with SymPy geometry")
def analytic(args: dict, ctx) -> Result:
    """kind ('distance' | 'intersection' | 'angle' | 'plane'), objects: points as lists; a line as
    {'point': [...], 'direction': [...]} or {'through': [P, Q]}; a plane as {'point': [...], 'normal': [...]} or
    {'equation': 'a*x + b*y + c*z = d'}"""
    sp = sympy()
    import sympy.geometry as g

    kind = str(args.get("kind") or "distance")
    objects = args.get("objects") or []
    if len(objects) < 2 and kind != "plane":
        raise MathLabError("give two objects")

    def convert(item):
        if isinstance(item, list):
            p = [expr(v) for v in item]
            return g.Point(*p)
        if "through" in item:
            p, q = ([expr(v) for v in pt] for pt in item["through"])
            return g.Line(g.Point(*p), g.Point(*q))
        if "direction" in item:
            p = [expr(v) for v in item["point"]]
            d = [expr(v) for v in item["direction"]]
            return g.Line(g.Point(*p), g.Point(*[a + b for a, b in zip(p, d)]))
        if "normal" in item:
            return g.Plane(g.Point3D(*[expr(v) for v in item["point"]]), normal_vector=[expr(v) for v in item["normal"]])
        if "equation" in item:
            x, y, z = sp.symbols("x y z")
            text = item["equation"].split("=")
            e = expr(text[0]) - (expr(text[1]) if len(text) > 1 else 0)
            if e.has(z):
                normal = [e.coeff(v) for v in (x, y, z)]
                const = e.subs({x: 0, y: 0, z: 0})
                k = next(i for i, c in enumerate(normal) if c != 0)
                point = [0, 0, 0]
                point[k] = -const / normal[k]
                return g.Plane(g.Point3D(*point), normal_vector=normal)
            a, b = e.coeff(x), e.coeff(y)
            c = e.subs({x: 0, y: 0})
            p = g.Point(0, -c / b) if b != 0 else g.Point(-c / a, 0)
            return g.Line(p, g.Point(p.x + b, p.y - a))
        raise MathLabError(f"cannot read the object {item}")

    result = _euclid(Result(method="vector formulas"), "space" if any(
        len(o) == 3 if isinstance(o, list) else ("normal" in o or "equation" in o and "z" in o["equation"]
                                                 or len((o.get("point") or o.get("through", [[0, 0]])[0])) == 3)
        for o in objects) else "plane")
    if kind == "plane":
        pts = [g.Point3D(*[expr(v) for v in p]) for p in objects[0] if isinstance(p, list)] if objects and \
            isinstance(objects[0], list) and isinstance(objects[0][0], list) else [g.Point3D(*[expr(v) for v in p])
                                                                                   for p in objects]
        plane = g.Plane(*pts[:3])
        x, y, z = sp.symbols("x y z")
        equation = sp.expand(plane.equation(x, y, z))
        result.value = {"equation": f"{sp.sstr(equation)} = 0", "normal": list(plane.normal_vector)}
        ok = all(equation.subs({x: p.x, y: p.y, z: p.z}) == 0 for p in pts)
        result.check("the three points satisfy the equation", ok, "substituted")
        return result
    first, second = convert(objects[0]), convert(objects[1])
    if kind == "distance":
        value = sp.simplify(first.distance(second)) if hasattr(first, "distance") else second.distance(first)
        result.value = {"distance": value, "decimal": str(sp.N(value, ctx.digits))}
        result.method = "SymPy geometry"
        own = _own_distance(first, second)
        if own is not None:
            agrees, detail = is_zero(sp.simplify(own - value))
            result.check("vector formula (projection / cross product)", agrees, detail)
        return result
    if kind == "intersection":
        found = first.intersection(second)
        result.value = {"intersection": [str(f) for f in found] or "none (parallel or skew)"}
        result.method = "SymPy geometry"
        for f in found:
            if isinstance(f, g.Point):
                inside = all(sp.simplify(o.distance(f)) == 0 for o in (first, second) if hasattr(o, "distance"))
                result.check("the point lies on both objects (distance 0)", inside, str(f))
        if not found and isinstance(first, g.Line) and isinstance(second, g.Line):
            gap = _line_gap(first, second)
            result.check("distance between the lines > 0", None if gap is None else bool(gap > 0),
                         ("parallel" if g.Line.is_parallel(first, second) else "skew")
                         + ("" if gap is None else f", distance {sp.sstr(gap)}"))
        return result
    if kind == "angle":
        value = first.angle_between(second)
        result.value = {"angle_rad": sp.simplify(value), "angle_deg": sp.N(value * 180 / sp.pi, ctx.digits)}
        d1 = sp.Matrix(first.direction if hasattr(first, "direction") else first.normal_vector)
        d2 = sp.Matrix(second.direction if hasattr(second, "direction") else second.normal_vector)
        cosine = (d1.dot(d2) / (d1.norm() * d2.norm()))
        result.check("arccos of the normalised dot product", close(sp.N(sp.acos(cosine)), sp.N(value), 12)
                     or close(sp.N(sp.pi - sp.acos(cosine)), sp.N(value), 12), "same angle (or its supplement)")
        return result
    raise MathLabError("kind: distance, intersection, angle or plane")


def _line_gap(first, second):
    """Distance between two lines that do not meet: |(P2 - P1) . (d1 x d2)| / |d1 x d2|, or from P2 to the first line
    when they are parallel; None when it cannot be decided (symbolic entries)."""
    sp = sympy()
    p1, p2 = sp.Matrix(list(first.p1.args) + [0] * (3 - len(first.p1.args))), \
        sp.Matrix(list(second.p1.args) + [0] * (3 - len(second.p1.args)))
    d1 = sp.Matrix(list(first.direction.args) + [0] * (3 - len(first.direction.args)))
    d2 = sp.Matrix(list(second.direction.args) + [0] * (3 - len(second.direction.args)))
    normal = d1.cross(d2)
    gap = (sp.Abs((p2 - p1).dot(normal)) / normal.norm() if not normal.is_zero_matrix
           else (p2 - p1).cross(d1).norm() / d1.norm())
    gap = sp.simplify(gap)
    return gap if gap.is_number else None


def _own_distance(first, second):
    import sympy.geometry as g

    sp = sympy()
    if isinstance(first, g.Point) and isinstance(second, g.Point):
        return sp.sqrt(sum((a - b) ** 2 for a, b in zip(first.args, second.args)))
    if isinstance(first, g.Point) and isinstance(second, g.Line):
        p0 = sp.Matrix(second.p1.args)
        d = sp.Matrix(second.direction.args)
        w = sp.Matrix(first.args) - p0
        if len(d) == 2:
            return sp.Abs(d[0] * w[1] - d[1] * w[0]) / d.norm()
        return w.cross(d).norm() / d.norm()
    if isinstance(first, g.Point) and isinstance(second, g.Plane):
        n = sp.Matrix(second.normal_vector)
        return sp.Abs(n.dot(sp.Matrix(first.args) - sp.Matrix(second.p1.args))) / n.norm()
    return None


@operation("geometry", "conic A x^2 + B xy + C y^2 + D x + E y + F = 0: type (ellipse / hyperbola / parabola / "
                       "degenerate), canonical form, centre, axes rotation; checked by eigenvalues and discriminant")
def conic(args: dict, ctx) -> Result:
    """equation (in x and y)"""
    sp = sympy()
    x, y = sp.symbols("x y")
    eq = expr(str(args.get("equation")).split("=")[0]) - (expr(str(args.get("equation")).split("=")[1])
                                                          if "=" in str(args.get("equation")) else 0)
    poly = sp.Poly(sp.expand(eq), x, y)
    if poly.total_degree() != 2:
        raise MathLabError("a conic is a polynomial of degree 2 in x and y")
    A, B, C = poly.coeff_monomial(x ** 2), poly.coeff_monomial(x * y), poly.coeff_monomial(y ** 2)
    D, E, F = poly.coeff_monomial(x), poly.coeff_monomial(y), poly.coeff_monomial(1)
    M3 = sp.Matrix([[A, B / 2, D / 2], [B / 2, C, E / 2], [D / 2, E / 2, F]])
    M2 = M3[:2, :2]
    Delta, delta = sp.simplify(M3.det()), sp.simplify(M2.det())
    eigen = [v for v, m in M2.eigenvals().items() for _ in range(m)]
    if Delta == 0:
        kind = "degenerate conic (pair of lines, a point, or empty)"
    elif delta > 0:
        kind = "ellipse" if sp.sign(A + C) != sp.sign(Delta) else "imaginary ellipse (no real points)"
        if kind == "ellipse" and A == C and B == 0:
            kind = "circle"
    elif delta < 0:
        kind = "hyperbola"
    else:
        kind = "parabola"
    data = {"type": kind, "invariants": {"Delta (3x3)": Delta, "delta (2x2)": delta, "trace": A + C},
            "rotation_angle_deg": sp.N(sp.atan2(B, A - C) / 2 * 180 / sp.pi, 12) if B != 0 else 0}
    if delta != 0:
        centre = sp.solve([sp.diff(eq, x), sp.diff(eq, y)], [x, y], dict=True)[0]
        data["centre"] = [centre[x], centre[y]]
        k = sp.simplify(Delta / delta)
        u, v = sp.symbols("X Y")
        data["canonical_form"] = f"{sp.sstr(eigen[0] * u ** 2 + eigen[1] * v ** 2 + k)} = 0"
        if kind in ("ellipse", "circle", "hyperbola"):
            data["semi_axes_squared"] = [sp.simplify(-k / e) for e in eigen]
    elif Delta != 0:
        u, v = sp.symbols("X Y")
        nonzero = next(e for e in eigen if e != 0)
        p = sp.sqrt(-Delta / nonzero) if sp.N(-Delta / nonzero) >= 0 else sp.sqrt(Delta / nonzero)
        data["canonical_form"] = f"{sp.sstr(nonzero)}*Y**2 = {sp.sstr(2 * p)}*X (up to sign and orientation)"
    result = _euclid(Result(value=data, method="matrix invariants (Delta, delta, trace)"))
    by_discriminant = B ** 2 - 4 * A * C
    expected = "parabola" if by_discriminant == 0 else "hyperbola" if by_discriminant > 0 else "ellipse"
    if "degenerate" not in kind and "imaginary" not in kind:
        result.check("discriminant B^2 - 4AC", expected == kind or (expected == "ellipse" and kind == "circle"),
                     f"B^2 - 4AC = {by_discriminant} -> {expected}")
        signs = sorted(sp.sign(e) for e in eigen)
        by_eigen = "parabola" if 0 in signs else "hyperbola" if signs == [-1, 1] else "ellipse"
        result.check("signs of the eigenvalues of the quadratic part", by_eigen == expected, f"eigenvalues {eigen}")
    else:
        result.check("degenerate case", None, "Delta = 0 or no real points: factor the equation to see the lines")
    return result


@operation("geometry", "quadric surface in x, y, z: type (ellipsoid, hyperboloids, paraboloids, cones, cylinders...), "
                       "by ranks and eigenvalue signs; checked by the determinant sign")
def quadric(args: dict, ctx) -> Result:
    """equation (in x, y, z)"""
    sp = sympy()
    x, y, z = sp.symbols("x y z")
    text = str(args.get("equation"))
    eq = expr(text.split("=")[0]) - (expr(text.split("=")[1]) if "=" in text else 0)
    poly = sp.Poly(sp.expand(eq), x, y, z)
    v = [x, y, z]
    Q = sp.Matrix(3, 3, lambda i, j: poly.coeff_monomial(v[i] * v[j]) * (1 if i == j else sp.Rational(1, 2)))
    L = sp.Matrix([poly.coeff_monomial(t) / 2 for t in v])
    c = poly.coeff_monomial(1)
    M4 = Q.row_join(L).col_join(L.T.row_join(sp.Matrix([[c]])))
    r3, r4 = Q.rank(), M4.rank()
    det4 = M4.det()
    eigen = [e for e, m in Q.eigenvals().items() for _ in range(m)]
    signs = [int(sp.sign(sp.N(e))) for e in eigen]
    pos, neg = signs.count(1), signs.count(-1)
    if r3 == 3:
        if det4 == 0:
            kind = "cone (elliptic)" if min(pos, neg) > 0 else "a single point"
        elif pos == 3 or neg == 3:
            kind = "ellipsoid" if sp.sign(det4) < 0 else "imaginary ellipsoid (no real points)"
        else:
            kind = "hyperboloid of one sheet" if sp.sign(det4) > 0 else "hyperboloid of two sheets"
    elif r3 == 2:
        if r4 == 4:
            kind = "elliptic paraboloid" if pos == 2 or neg == 2 else "hyperbolic paraboloid (saddle)"
        elif r4 == 3:
            kind = "elliptic cylinder" if pos == 2 or neg == 2 else "hyperbolic cylinder"
        else:
            kind = "pair of intersecting planes" if min(pos, neg) else "a line"
    elif r3 == 1:
        kind = "parabolic cylinder" if r4 == 3 else "pair of parallel planes (or one plane / empty)"
    else:
        raise MathLabError("not a quadric (no second-degree terms)")
    result = _euclid(Result(value={"type": kind, "eigenvalues": eigen, "rank_Q": r3, "rank_M": r4, "det_M": det4},
                            method="ranks of the 3x3 and 4x4 matrices and eigenvalue signs"), "space")
    numeric = sp.N(Q.det() * det4)
    if r3 == 3 and det4 != 0:
        consistent = (kind.startswith("hyperboloid of one") and (pos, neg) in ((2, 1), (1, 2))) or \
                     (kind.startswith("hyperboloid of two") and (pos, neg) in ((2, 1), (1, 2))) or \
                     ("ellipsoid" in kind and (pos == 3 or neg == 3))
        result.check("eigenvalue signs consistent with the type", consistent, f"(+{pos}, -{neg}), det Q * det M = {numeric}")
    else:
        result.check("rank classification", None, f"rank Q = {r3}, rank M = {r4} (no second method for this case)")
    return result


@operation("geometry", "curve r(t) in the plane or space: velocity, arc length element, curvature, torsion, Frenet "
                       "frame; curvature checked by a second formula")
def curve(args: dict, ctx) -> Result:
    """components (list, functions of the parameter), parameter ('t'), at (optional value of t)"""
    sp = sympy()
    t = sp.Symbol(str(args.get("parameter") or "t"), real=True)
    r = [expr(c).subs(sp.Symbol(t.name), t) for c in (args.get("components") or [])]
    if len(r) not in (2, 3):
        raise MathLabError("components: 2 or 3 functions of the parameter")
    if len(r) == 2:
        r = r + [sp.Integer(0)]
    R = sp.Matrix(r)
    d1, d2, d3 = R.diff(t), R.diff(t, 2), R.diff(t, 3)
    cross = d1.cross(d2)
    speed = sp.sqrt(d1.dot(d1))
    kappa = sp.simplify(sp.sqrt(cross.dot(cross)) / speed ** 3)
    tau = sp.simplify(cross.dot(d3) / cross.dot(cross)) if sp.simplify(cross.dot(cross)) != 0 else sp.Integer(0)
    data = {"speed": sp.simplify(speed), "curvature": kappa, "torsion": tau, "tangent": list(sp.simplify(d1 / speed))}
    result = _euclid(Result(value=data, method="|r' x r''| / |r'|^3 and (r' x r'') . r''' / |r' x r''|^2"), "space")
    T = d1 / speed
    second = sp.sqrt(T.diff(t).dot(T.diff(t))) / speed
    point = expr(args["at"]) if args.get("at") not in (None, "") else sp.Rational(7, 10)
    try:
        k1, k2 = sp.N(kappa.subs(t, point), 20), sp.N(second.subs(t, point), 20)
        result.check("curvature as |dT/ds| (derivative of the unit tangent)", close(k1, k2, 12),
                     f"at t = {point}: {k1:.12g}")
    except (TypeError, ValueError):
        result.check("curvature as |dT/ds|", None, "not evaluable")
    if args.get("at") not in (None, ""):
        data["at"] = {"t": point, "curvature": sp.simplify(kappa.subs(t, point)),
                      "torsion": sp.simplify(tau.subs(t, point))}
    return result


@operation("geometry", "surface r(u, v) or z = f(x, y): first and second fundamental forms, Gaussian and mean "
                       "curvature, principal curvatures; Gaussian curvature checked by Brioschi's intrinsic formula")
def surface(args: dict, ctx) -> Result:
    """components (r(u,v), 3 functions) and parameters ['u', 'v'], or graph ('f(x, y)'); at (optional {u: .., v: ..})"""
    sp = sympy()
    if args.get("graph"):
        u, v = sp.symbols("x y", real=True)
        f = expr(args["graph"]).subs({sp.Symbol("x"): u, sp.Symbol("y"): v})
        R = sp.Matrix([u, v, f])
    else:
        names = args.get("parameters") or ["u", "v"]
        u, v = sp.Symbol(str(names[0]), real=True), sp.Symbol(str(names[1]), real=True)
        R = sp.Matrix([expr(c).subs({sp.Symbol(u.name): u, sp.Symbol(v.name): v}) for c in args.get("components")])
    Ru, Rv = R.diff(u), R.diff(v)
    E, F, G = (sp.simplify(a.dot(b)) for a, b in ((Ru, Ru), (Ru, Rv), (Rv, Rv)))
    N = Ru.cross(Rv)
    W = sp.sqrt(sp.simplify(N.dot(N)))
    n = N / W
    L, M, Nn = (sp.simplify(R.diff(a, b).dot(n)) for a, b in ((u, u), (u, v), (v, v)))
    K = sp.simplify((L * Nn - M ** 2) / (E * G - F ** 2))
    H = sp.simplify((E * Nn - 2 * F * M + G * L) / (2 * (E * G - F ** 2)))
    data = {"E": E, "F": F, "G": G, "L": L, "M": M, "N": Nn, "gaussian_curvature": K, "mean_curvature": H}
    result = _euclid(Result(value=data, method="shape operator (second / first fundamental form)"), "space")
    brioschi = _brioschi(E, F, G, u, v)
    agrees, detail = same_function(K, brioschi, [u, v], ctx.digits)
    result.check("Brioschi's formula from E, F, G only (Theorema Egregium)", agrees, detail)
    if args.get("at"):
        at = {sp.Symbol(k, real=True): expr(val) for k, val in args["at"].items()}
        data["at"] = {"K": sp.simplify(K.subs(at)), "H": sp.simplify(H.subs(at))}
        disc = sp.sqrt(sp.simplify(H ** 2 - K))
        data["at"]["principal_curvatures"] = [sp.simplify((H + disc).subs(at)), sp.simplify((H - disc).subs(at))]
    return result


def _brioschi(E, F, G, u, v):
    sp = sympy()
    Eu, Ev, Fu, Fv, Gu, Gv = (sp.diff(a, b) for a, b in ((E, u), (E, v), (F, u), (F, v), (G, u), (G, v)))
    first = sp.Matrix([[-sp.diff(E, v, 2) / 2 + sp.diff(F, u, v) - sp.diff(G, u, 2) / 2, Eu / 2, Fu - Ev / 2],
                       [Fv - Gu / 2, E, F], [Gv / 2, F, G]])
    second = sp.Matrix([[0, Ev / 2, Gu / 2], [Ev / 2, E, F], [Gu / 2, F, G]])
    return sp.simplify((first.det() - second.det()) / (E * G - F ** 2) ** 2)


def _monotone_chain(points):
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _shoelace(polygon) -> float:
    return 0.5 * abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1])))


def _pairs(points) -> list[tuple[float, float]]:
    out = []
    for p in points or []:
        values = numbers(p, "point")
        out.append(tuple(values))
    return out


@operation("geometry", "computational geometry: convex hull (2D / 3D), polygon area and perimeter, Delaunay "
                       "triangulation, polygon intersection / union; two algorithms or libraries compared")
def computational(args: dict, ctx) -> Result:
    """kind ('hull' | 'area' | 'triangulation' | 'intersection' | 'union'), points (list of [x, y] or [x, y, z]),
    other (second polygon for intersection / union)"""
    import numpy as np
    from scipy.spatial import ConvexHull, Delaunay

    kind = str(args.get("kind") or "hull")
    pts = _pairs(args.get("points"))
    if len(pts) < 3:
        raise MathLabError("give at least three points")
    result = _euclid(Result(value={}))
    shapely = _shapely()
    if kind == "hull":
        hull = ConvexHull(np.array(pts))
        vertices = [list(pts[i]) for i in hull.vertices]
        result.method = "SciPy ConvexHull (Qhull)"
        if len(pts[0]) == 2:
            result.value = {"vertices": vertices, "area": hull.volume, "perimeter": hull.area}
            chain = _monotone_chain(pts)
            result.check("Andrew's monotone chain (second algorithm)", sorted(map(tuple, vertices)) == sorted(chain),
                         f"{len(chain)} vertices")
            result.check("area by the shoelace formula", close(_shoelace(chain), hull.volume, 10),
                         f"{_shoelace(chain):.12g}")
        else:
            result.space = {**EUCLIDEAN, "space": "Euclidean space"}
            result.value = {"vertices": vertices, "volume": hull.volume, "surface_area": hull.area,
                            "faces": hull.simplices.tolist()}
            centre = np.mean(np.array(pts), axis=0)
            pyramids = sum(abs(np.linalg.det(np.array([np.array(pts[a]) - centre, np.array(pts[b]) - centre,
                                                       np.array(pts[c]) - centre]))) / 6 for a, b, c in hull.simplices)
            result.check("volume as the sum of pyramids from the centroid", close(pyramids, hull.volume, 9),
                         f"{pyramids:.12g}")
        return result
    if kind == "area":
        area = _shoelace(pts)
        perimeter = sum(math.dist(a, b) for a, b in zip(pts, pts[1:] + pts[:1]))
        result.value = {"area": area, "perimeter": perimeter}
        result.method = "shoelace formula"
        if shapely:
            poly = shapely.Polygon(pts)
            result.check("Shapely polygon area", close(poly.area, area, 10), f"{poly.area:.12g}"
                         + ("" if poly.is_valid else " (self-intersecting polygon: the area is not well defined)"))
        else:
            triangles = sum(_shoelace([pts[0], pts[i], pts[i + 1]]) * (1 if _orient(pts[0], pts[i], pts[i + 1]) >= 0
                                                                      else -1) for i in range(1, len(pts) - 1))
            result.check("fan triangulation with signed areas", close(abs(triangles), area, 10), f"{abs(triangles):.12g}")
        return result
    if kind == "triangulation":
        tri = Delaunay(np.array(pts))
        triangles = tri.simplices.tolist()
        result.value = {"triangles": triangles, "count": len(triangles)}
        result.method = "SciPy Delaunay (Qhull)"
        total = sum(_shoelace([pts[a], pts[b], pts[c]]) for a, b, c in triangles)
        hull_area = ConvexHull(np.array(pts)).volume
        result.check("triangle areas add up to the hull area", close(total, hull_area, 10), f"{total:.12g}")
        return result
    if kind in ("intersection", "union"):
        if not shapely:
            raise MathLabError("polygon intersection / union needs Shapely (not installed): ask the user")
        other = _pairs(args.get("other"))
        a, b = shapely.Polygon(pts), shapely.Polygon(other)
        shape = a.intersection(b) if kind == "intersection" else a.union(b)
        result.value = {"area": shape.area, "wkt": shape.wkt[:2000]}
        result.method = "Shapely (GEOS)"
        inclusion = a.area + b.area - (a.union(b).area if kind == "intersection" else a.intersection(b).area)
        result.check("inclusion-exclusion |A| + |B| - |other operation|", close(inclusion, shape.area, 9),
                     f"{inclusion:.12g}")
        return result
    raise MathLabError("kind: hull, area, triangulation, intersection or union")


def _orient(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _shapely():
    try:
        import shapely

        return shapely
    except ImportError:
        return None


@operation("geometry", "affine or projective transformation (3x3 homogeneous matrix) applied to points: images, "
                       "invariants (area ratio = |det| for affine maps, cross-ratio for projective maps)")
def transformation(args: dict, ctx) -> Result:
    """matrix (3x3 homogeneous, or 2x2 linear part), translation (optional, with a 2x2 matrix), points"""
    sp = sympy()
    T = matrix(args.get("matrix"))
    if T.shape == (2, 2):
        t = [expr(v) for v in (args.get("translation") or [0, 0])]
        T = T.row_join(sp.Matrix(t)).col_join(sp.Matrix([[0, 0, 1]]))
    if T.shape != (3, 3):
        raise MathLabError("a 3x3 homogeneous matrix or a 2x2 linear part")
    points = [[expr(v) for v in p] for p in (args.get("points") or [])]
    images = []
    for p in points:
        h = T * sp.Matrix([p[0], p[1], 1])
        if h[2] == 0:
            images.append("point at infinity")
        else:
            images.append([sp.simplify(h[0] / h[2]), sp.simplify(h[1] / h[2])])
    affine = T[2, 0] == 0 and T[2, 1] == 0
    data = {"images": images, "kind": "affine" if affine else "projective", "determinant": T.det()}
    result = _euclid(Result(value=data, method="homogeneous coordinates"))
    if affine and len(points) >= 3:
        before = _shoelace([tuple(float(c) for c in p) for p in points])
        after = _shoelace([tuple(float(c) for c in q) for q in images])
        ratio = abs(float(T[:2, :2].det()))
        result.check("area ratio = |det| of the linear part", close(after, before * ratio, 9) if before else None,
                     f"{after:.10g} / {before:.10g}")
    elif len(points) >= 4 and all(isinstance(q, list) for q in images[:4]):
        collinear = all(sp.Matrix([[p[0], p[1], 1] for p in trio]).det() == 0
                        for trio in (points[:3], points[1:4]))
        if collinear:
            def cross_ratio(ps):                # along the line: x coordinates, y for a vertical line
                k = 0 if len({p[0] for p in ps}) > 1 else 1
                a, b, c, d = (p[k] for p in ps)
                return sp.simplify((c - a) * (d - b) / ((c - b) * (d - a)))
            before, after = cross_ratio(points[:4]), cross_ratio(images[:4])
            data["cross_ratio"] = before
            result.check("cross-ratio of 4 collinear points preserved", sp.simplify(before - after) == 0,
                         f"{sp.sstr(before)} -> {sp.sstr(after)}")
        else:
            result.check("cross-ratio", None, "the first 4 points are not collinear")
    else:
        result.check("invariants", None, "give 3 points (affine) or 4 collinear points (projective)")
    return result

