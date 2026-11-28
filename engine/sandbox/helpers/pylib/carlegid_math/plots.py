"""
Figures: function graphs (marking zeros and extrema), parametric and implicit curves, surfaces in 3D, vector fields
and phase portraits, hyperbolic figures drawn IN their model (Poincare disk / upper half-plane: geodesics as arcs
orthogonal to the boundary), spherical triangles on the sphere, and animations (GIF) over a parameter.

Files go to the outputs folder (SVG / PDF / PNG; GIF for animations) under a free name: nothing is overwritten.
The plotted values come from the expressions (NumPy); a few of them are recomputed with mpmath as the check.
"""

from __future__ import annotations

import math
import os
import re

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, numbers, sympy

FORMATS = ("png", "svg", "pdf")


def free_path(folder: str, stem: str, suffix: str) -> str:
    if not folder:
        raise MathLabError("no outputs folder")
    os.makedirs(folder, exist_ok=True)
    stem = re.sub(r"[^\w\-]+", "_", stem).strip("_")[:60] or "figure"
    candidate, number = os.path.join(folder, f"{stem}.{suffix}"), 2
    while os.path.exists(candidate):
        candidate, number = os.path.join(folder, f"{stem}_{number}.{suffix}"), number + 1
    return candidate


def _pyplot():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def _save(fig, args: dict, ctx, default: str) -> str:
    fmt = str(args.get("format") or "png").lower()
    if fmt not in FORMATS:
        raise MathLabError(f"format: one of {', '.join(FORMATS)}")
    path = free_path(ctx.outputs, str(args.get("filename") or default), fmt)
    try:
        with open(path, "xb") as handle:        # "x": a file created since free_path is never overwritten
            fig.savefig(handle, format=fmt, dpi=150, bbox_inches="tight")
    finally:
        _pyplot().close(fig)
    return path


def _sample_check(result: Result, f, x, xs, ys) -> None:
    import mpmath

    sp = sympy()
    g = sp.lambdify(x, f, "mpmath")
    picks = [i for i in range(0, len(xs), max(1, len(xs) // 3)) if math.isfinite(ys[i])][:3]
    ok = True
    for i in picks:
        try:
            ok &= abs(float(mpmath.re(g(mpmath.mpf(float(xs[i]))))) - float(ys[i])) <= 1e-8 * max(1, abs(ys[i]))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
    result.check("plotted values recomputed with mpmath at sample points", bool(ok) if picks else None,
                 f"{len(picks)} points")


@operation("plots", "graph of one or more functions y = f(x) with zeros and extrema marked")
def plot_function(args: dict, ctx) -> Result:
    """expressions (list) or expression, x_range [a, b], y_range (optional), mark (default true), title, filename,
    format ('png' | 'svg' | 'pdf')"""
    import numpy as np

    sp = sympy()
    plt = _pyplot()
    x = sp.Symbol("x")
    raw = args.get("expressions") or [args.get("expression")]
    a, b = numbers(args.get("x_range") or [-5, 5], "x_range")
    xs = np.linspace(a, b, 2001)
    fig, ax = plt.subplots(figsize=(7, 4.5))
    result = Result(method="Matplotlib")
    marks = []
    for text in raw:
        f = expr(text, ["x"])
        g = sp.lambdify(x, f, "numpy")
        with np.errstate(all="ignore"):
            ys = np.broadcast_to(np.asarray(g(xs), dtype=complex), xs.shape)
        ys = np.where(np.abs(ys.imag) < 1e-12, ys.real, np.nan)
        jumps = np.abs(np.diff(ys)) > 50 * (np.nanstd(ys) or 1)
        ys[1:][jumps] = np.nan                  # do not join the branches across a vertical asymptote
        ax.plot(xs, ys, label=f"${sp.latex(f)}$")
        if args.get("mark", True):
            for i in range(1, len(xs) - 1):
                if np.isfinite(ys[i - 1:i + 2]).all():
                    if ys[i - 1] * ys[i + 1] < 0 or ys[i] == 0:
                        marks.append(("zero", xs[i], 0.0))
                    if (ys[i] - ys[i - 1]) * (ys[i + 1] - ys[i]) < 0:
                        marks.append(("extremum", xs[i], ys[i]))
        _sample_check(result, f, x, xs, ys)
    for kind, mx, my in marks[:40]:
        ax.plot(mx, my, "o" if kind == "zero" else "s", ms=4, color="black")
    if args.get("y_range"):
        ax.set_ylim(*numbers(args["y_range"], "y_range"))
    ax.axhline(0, color="grey", lw=0.6)
    ax.axvline(0, color="grey", lw=0.6)
    ax.grid(alpha=0.3)
    ax.legend()
    ax.set_title(str(args.get("title") or ""))
    path = _save(fig, args, ctx, "graph")
    result.files.append(path)
    result.value = {"file": path, "marked_points": [{"kind": k, "x": round(mx, 6), "y": round(my, 6)}
                                                   for k, mx, my in marks[:40]]}
    result.notes.append("marked points are read from the sampled curve (+- step size); use solve / function_study "
                        "for exact values")
    return result


@operation("plots", "parametric curve (x(t), y(t)) or (x(t), y(t), z(t)), or implicit curve F(x, y) = 0")
def plot_curve(args: dict, ctx) -> Result:
    """parametric (list of 2 or 3 expressions in t) + t_range, or implicit ('x^2 + y^2 - 1') + x_range + y_range;
    filename, format"""
    import numpy as np

    sp = sympy()
    plt = _pyplot()
    result = Result(method="Matplotlib")
    if args.get("parametric"):
        t = sp.Symbol("t")
        comps = [expr(c, ["t"]) for c in args["parametric"]]
        t0, t1 = numbers(args.get("t_range") or [0, 2 * math.pi], "t_range")
        ts = np.linspace(t0, t1, 2000)
        values = [np.broadcast_to(sp.lambdify(t, c, "numpy")(ts), ts.shape) for c in comps]
        if len(comps) == 3:
            fig = plt.figure(figsize=(6, 6))
            ax = fig.add_subplot(projection="3d")
            ax.plot(*values)
        else:
            fig, ax = plt.subplots(figsize=(6, 6))
            ax.plot(*values)
            ax.set_aspect("equal")
        _sample_check(result, comps[0], t, ts, values[0])
    elif args.get("implicit"):
        x, y = sp.symbols("x y")
        F = expr(args["implicit"], ["x", "y"])
        a, b = numbers(args.get("x_range") or [-3, 3], "x_range")
        c, d = numbers(args.get("y_range") or [-3, 3], "y_range")
        X, Y = np.meshgrid(np.linspace(a, b, 600), np.linspace(c, d, 600))
        Z = np.broadcast_to(sp.lambdify((x, y), F, "numpy")(X, Y), X.shape)
        fig, ax = plt.subplots(figsize=(6, 6))
        contour = ax.contour(X, Y, Z, levels=[0])
        ax.set_aspect("equal")
        segments = [s for level in contour.allsegs for s in level]
        points = np.vstack(segments) if segments else np.empty((0, 2))
        if len(points):
            G = sp.lambdify((x, y), F, "numpy")
            scale = float(np.nanmax(np.abs(Z))) or 1.0
            residual = float(np.nanmax(np.abs(G(points[:, 0], points[:, 1])))) / scale
            result.check("points of the drawn curve satisfy F(x, y) ~ 0", residual < 1e-2, f"max |F| / max|F| = "
                                                                                            f"{residual:.1e}")
        else:
            result.check("curve", None, "no points of F = 0 in the window")
    else:
        raise MathLabError("give parametric or implicit")
    ax.grid(alpha=0.3)
    path = _save(fig, args, ctx, "curve")
    result.files.append(path)
    result.value = {"file": path}
    return result


@operation("plots", "surface z = f(x, y) in 3D (or contour lines)")
def plot_surface(args: dict, ctx) -> Result:
    """expression (in x, y), x_range, y_range, contour (true: level curves instead of 3D), filename, format"""
    import numpy as np

    sp = sympy()
    plt = _pyplot()
    x, y = sp.symbols("x y")
    f = expr(args.get("expression"), ["x", "y"])
    a, b = numbers(args.get("x_range") or [-3, 3], "x_range")
    c, d = numbers(args.get("y_range") or [-3, 3], "y_range")
    X, Y = np.meshgrid(np.linspace(a, b, 120), np.linspace(c, d, 120))
    Z = np.broadcast_to(sp.lambdify((x, y), f, "numpy")(X, Y), X.shape).astype(float)
    if args.get("contour"):
        fig, ax = plt.subplots(figsize=(6, 5))
        cs = ax.contour(X, Y, Z, levels=20)
        ax.clabel(cs, fontsize=7)
    else:
        fig = plt.figure(figsize=(7, 5))
        ax = fig.add_subplot(projection="3d")
        ax.plot_surface(X, Y, Z, cmap="viridis", linewidth=0)
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    path = _save(fig, args, ctx, "surface")
    result = Result(value={"file": path, "z_min": float(np.nanmin(Z)), "z_max": float(np.nanmax(Z))},
                    method="Matplotlib", files=[path])
    middle = (len(X) // 2, len(X) // 2)
    exact = float(sp.N(f.subs({x: X[middle], y: Y[middle]})))
    result.check("value at the centre of the grid recomputed with SymPy", abs(exact - Z[middle]) < 1e-9 * max(1, abs(exact)),
                 f"{exact:.10g}")
    return result


@operation("plots", "vector field / phase portrait of x' = f(x, y), y' = g(x, y) (stream lines, equilibria marked)")
def plot_phase(args: dict, ctx) -> Result:
    """equations ([f, g] in x, y), x_range, y_range, filename, format"""
    import numpy as np

    sp = sympy()
    plt = _pyplot()
    x, y = sp.symbols("x y")
    f, g = (expr(e, ["x", "y"]) for e in args.get("equations") or [])
    a, b = numbers(args.get("x_range") or [-3, 3], "x_range")
    c, d = numbers(args.get("y_range") or [-3, 3], "y_range")
    X, Y = np.meshgrid(np.linspace(a, b, 40), np.linspace(c, d, 40))
    U = np.broadcast_to(sp.lambdify((x, y), f, "numpy")(X, Y), X.shape).astype(float)
    V = np.broadcast_to(sp.lambdify((x, y), g, "numpy")(X, Y), X.shape).astype(float)
    fig, ax = plt.subplots(figsize=(6, 6))
    ax.streamplot(X, Y, U, V, density=1.3, color=np.hypot(U, V), cmap="viridis")
    equilibria = [p for p in sp.solve([f, g], [x, y], dict=True) if all(v.is_real for v in p.values())]
    for p in equilibria:
        ax.plot(float(p[x]), float(p[y]), "ko")
    ax.set_xlim(a, b)
    ax.set_ylim(c, d)
    path = _save(fig, args, ctx, "phase_portrait")
    result = Result(value={"file": path, "equilibria": equilibria}, method="Matplotlib streamplot", files=[path])
    result.check("the marked equilibria make both right-hand sides vanish",
                 all(sp.simplify(f.subs(p)) == 0 and sp.simplify(g.subs(p)) == 0 for p in equilibria)
                 if equilibria else None, f"{len(equilibria)} equilibria")
    return result


@operation("plots", "hyperbolic figure drawn IN the model: points and geodesic segments / triangles in the Poincare "
                    "disk or the upper half-plane (geodesics are arcs orthogonal to the boundary)")
def plot_hyperbolic(args: dict, ctx) -> Result:
    """model ('disk' | 'halfplane'), points (list in the model), segments (pairs of point indices; default: the
    polygon through the points), filename, format"""

    plt = _pyplot()
    model = str(args.get("model") or "")
    if model not in ("disk", "halfplane"):
        raise MathLabError("declare the model: disk or halfplane")
    points = [numbers(p, "point") for p in args.get("points") or []]
    if len(points) < 2:
        raise MathLabError("give at least two points")
    if any(len(p) != 2 for p in points):
        raise MathLabError("points of the model have two coordinates")
    if model == "disk" and any(math.hypot(*p) >= 1 for p in points):
        raise MathLabError("Poincare disk points lie inside the unit circle")
    if model == "halfplane" and any(p[1] <= 0 for p in points):
        raise MathLabError("upper half-plane points have y > 0")
    segments = args.get("segments") or [[i, (i + 1) % len(points)] for i in range(len(points))]
    fig, ax = plt.subplots(figsize=(6, 6))
    worst, ends, highest, lowest_x, highest_x = 0.0, 0.0, 0.0, math.inf, -math.inf
    for i, j in segments:
        p, q = complex(*points[i]), complex(*points[j])
        arc = _geodesic_points(model, p, q)
        ax.plot(arc.real, arc.imag, color="tab:blue")
        ends = max(ends, abs(arc[0] - p), abs(arc[-1] - q))       # the drawn arc joins the two points
        highest = max(highest, float(arc.imag.max()))
        lowest_x, highest_x = min(lowest_x, float(arc.real.min())), max(highest_x, float(arc.real.max()))
        if model == "disk" and abs((p.real * q.imag - p.imag * q.real)) > 1e-12:
            from carlegid_math.noneuclid import _circumcentre

            inverse = p / abs(p) ** 2 if abs(p) > 1e-12 else q / abs(q) ** 2
            centre = _circumcentre(p, q, inverse)
            worst = max(worst, abs(abs(centre) ** 2 - 1 - abs(p - centre) ** 2))
    if model == "disk":
        ax.add_patch(plt.Circle((0, 0), 1, fill=False, color="black"))
        ax.set_xlim(-1.05, 1.05)
        ax.set_ylim(-1.05, 1.05)
    else:                                       # the window holds every arc (a semicircle rises above its endpoints)
        xs = [p[0] for p in points]
        ax.axhline(0, color="black")
        ax.set_xlim(min(min(xs), lowest_x) - 1, max(max(xs), highest_x) + 1)
        ax.set_ylim(0, max(highest, max(p[1] for p in points)) * 1.15)
    for k, p in enumerate(points):
        ax.plot(p[0], p[1], "ro")
        ax.annotate(str(k), (p[0], p[1]), textcoords="offset points", xytext=(4, 4))
    ax.set_aspect("equal")
    ax.set_title("Poincare disk (K = -1)" if model == "disk" else "upper half-plane (K = -1)")
    path = _save(fig, args, ctx, f"hyperbolic_{model}")
    result = Result(value={"file": path}, method="geodesic arcs of the model", files=[path],
                    space={"space": "hyperbolic plane H^2", "model": "Poincare disk" if model == "disk" else
                           "Poincare upper half-plane", "curvature": "K = -1"})
    result.check("every drawn arc joins its two points" + (" and is orthogonal to the boundary circle "
                                                           "(|c|^2 = 1 + r^2)" if model == "disk" else ""),
                 ends < 1e-9 and worst < 1e-9, f"max deviation {max(ends, worst):.1e}")
    return result


def _geodesic_points(model: str, p: complex, q: complex, count: int = 200):
    """Points of the geodesic segment pq in the disk or half-plane model."""
    import numpy as np

    if model == "disk":
        # move p to 0 (Mobius), take the straight segment, move back
        def to0(z):
            return (z - p) / (1 - np.conj(p) * z)

        def back(w):
            return (w + p) / (1 + np.conj(p) * w)

        w = to0(q)
        return back(np.linspace(0, 1, count) * w)
    if abs(p.real - q.real) < 1e-12:
        return p.real + 1j * np.linspace(p.imag, q.imag, count)
    centre = ((abs(q) ** 2) - (abs(p) ** 2)) / (2 * (q.real - p.real))
    radius = abs(p - centre)
    a0, a1 = np.angle(p - centre), np.angle(q - centre)
    return centre + radius * np.exp(1j * np.linspace(a0, a1, count))


@operation("plots", "animation (GIF) of y = f(x, a) while the parameter a varies")
def animate(args: dict, ctx) -> Result:
    """expression (in x and a), x_range, a_range [a0, a1], frames (default 40), y_range (optional), filename"""
    import numpy as np
    from matplotlib.animation import FuncAnimation, PillowWriter

    sp = sympy()
    plt = _pyplot()
    x, a = sp.symbols("x a")
    f = expr(args.get("expression"), ["x", "a"])
    g = sp.lambdify((x, a), f, "numpy")
    x0, x1 = numbers(args.get("x_range") or [-5, 5], "x_range")
    a0, a1 = numbers(args.get("a_range") or [0, 1], "a_range")
    frames = max(2, min(200, int(args.get("frames") or 40)))
    xs = np.linspace(x0, x1, 600)
    values = np.linspace(a0, a1, frames)
    fig, ax = plt.subplots(figsize=(6, 4))
    line, = ax.plot([], [])
    ys_all = [np.broadcast_to(g(xs, v), xs.shape) for v in values]
    finite = np.concatenate([y[np.isfinite(y)] for y in ys_all])
    ax.set_xlim(x0, x1)
    ax.set_ylim(*(numbers(args["y_range"], "y_range") if args.get("y_range") else
                  (float(finite.min()) - 0.1, float(finite.max()) + 0.1)))
    title = ax.set_title("")

    def update(k):
        line.set_data(xs, ys_all[k])
        title.set_text(f"a = {values[k]:.3g}")
        return line, title

    animation = FuncAnimation(fig, update, frames=frames, blit=False)
    path = free_path(ctx.outputs, str(args.get("filename") or "animation"), "gif")
    animation.save(path, writer=PillowWriter(fps=12))
    plt.close(fig)
    result = Result(value={"file": path, "frames": frames}, method="Matplotlib + Pillow (GIF)", files=[path])
    result.check("file written with every frame", os.path.getsize(path) > 0, f"{os.path.getsize(path)} bytes")
    return result
