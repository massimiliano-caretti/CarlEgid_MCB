"""
Applied mathematics for engineering: control systems (transfer functions: poles, zeros, stability, step response,
Bode data, PID closed loop; python-control used when installed), single-degree-of-freedom vibrations, beam deflection
by integrating E I y'''' = q, and quantities with units (pint).

The physics and mechanics agents own their fields; these are the mathematical tools they (and this agent) share.
Checks: stability by the poles AND by the Routh-Hurwitz table; step responses by the final-value theorem; vibration
frequencies by the characteristic equation; beam deflections against the textbook formulas when the case is
standard and by the boundary conditions always; units by a round-trip conversion.
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, close, expr, numbers, sympy


def _routh(coefficients: list[float]) -> tuple[int, list[list[float]]]:
    """Sign changes in the first column of the Routh table (= poles in the right half-plane)."""
    n = len(coefficients)
    rows = [coefficients[0::2], coefficients[1::2]]
    width = len(rows[0])
    rows[1] += [0.0] * (width - len(rows[1]))
    for _ in range(n - 2):
        upper, lower = rows[-2], rows[-1]
        if abs(lower[0]) < 1e-15 and any(abs(v) > 1e-15 for v in lower):
            lower[0] = 1e-9                     # epsilon method: a zero pivot in a non-zero row
        pivot = lower[0] if abs(lower[0]) > 1e-15 else 1e-9
        new = [(pivot * upper[j + 1] - upper[0] * lower[j + 1]) / pivot for j in range(width - 1)] + [0.0]
        rows.append(new)
    first = [r[0] for r in rows if any(abs(v) > 0 for v in r)]
    changes = sum(1 for a, b in zip(first, first[1:]) if a * b < 0)
    return changes, rows


@operation("applied", "transfer function G(s) = num / den: poles, zeros, stability (poles and Routh-Hurwitz), DC "
                      "gain, step response, Bode points; optional PID controller in unity feedback")
def control(args: dict, ctx) -> Result:
    """numerator, denominator (polynomials in s), pid ({kp, ki, kd}, optional: closed loop with unity feedback),
    frequencies (optional list in rad/s for Bode), t_end (step response horizon)"""
    import numpy as np
    from scipy import signal

    sp = sympy()
    s = sp.Symbol("s")
    num, den = expr(args.get("numerator")), expr(args.get("denominator"))
    G = num / den
    if args.get("pid"):
        pid = args["pid"]
        C = expr(pid.get("kp", 0)) + expr(pid.get("ki", 0)) / s + expr(pid.get("kd", 0)) * s
        G = sp.cancel(C * G / (1 + C * G))
        num, den = sp.fraction(sp.together(G))
    num_c = [float(c) for c in sp.Poly(num, s).all_coeffs()]
    den_c = [float(c) for c in sp.Poly(den, s).all_coeffs()]
    poles = np.roots(den_c)
    zeros = np.roots(num_c) if len(num_c) > 1 else np.array([])
    margin = 1e-9 * max(1.0, float(np.abs(poles).max()) if len(poles) else 1.0)
    stable = bool((poles.real < -margin).all())
    marginal = bool((np.abs(poles.real) <= margin).any())
    data = {"transfer_function": sp.sstr(sp.simplify(G)), "poles": [complex(p) for p in poles],
            "zeros": [complex(z) for z in zeros], "stable": stable,
            "marginally_stable": marginal and not (poles.real > margin).any()}
    result = Result(value=data, method="SciPy signal (LTI)", assumptions=["continuous-time LTI system"])
    changes, rows = _routh(den_c)
    zero_row = any(all(abs(v) < 1e-12 for v in r) for r in rows[2:])
    result.check("Routh-Hurwitz: sign changes in the first column = poles with Re > 0",
                 None if zero_row or marginal else changes == int((poles.real > margin).sum()),
                 "a zero row (poles on the imaginary axis): use the auxiliary polynomial" if zero_row or marginal
                 else f"{changes} sign changes")
    system = signal.lti(num_c, den_c)
    if stable:
        dc = float(sp.N(G.subs(s, 0)))
        data["dc_gain"] = dc
        t_end = float(args.get("t_end") or 10 / max(1e-3, min(abs(p.real) for p in poles)))
        t, y = signal.step(system, T=np.linspace(0, t_end, 2000))
        data["step"] = {"final_value": float(y[-1]), "peak": float(y.max()),
                        "overshoot_percent": float(max(0.0, (y.max() - dc) / abs(dc) * 100)) if dc else None,
                        "settling_time_2pct": float(next((t[i] for i in range(len(y) - 1, -1, -1)
                                                          if abs(y[i] - dc) > 0.02 * abs(dc)), 0.0)) if dc else None}
        result.check("final-value theorem: step response -> G(0)", close(y[-1], dc, rel=1e-2), f"{y[-1]:.6g} vs {dc:.6g}")
    frequencies = numbers(args["frequencies"], "frequencies") if args.get("frequencies") else [0.1, 1, 10]
    _w, magnitude, phase = signal.bode(system, w=frequencies)
    data["bode"] = [{"w": w, "magnitude_db": float(m), "phase_deg": float(p)} for w, m, p in
                    zip(frequencies, magnitude, phase)]
    direct = []
    for w in frequencies:
        value = abs(complex(sp.N(G.subs(s, sp.I * sp.nsimplify(w)))))
        direct.append(20 * math.log10(value) if 0 < value < float("inf") else float("nan"))
    pairs = [(a, b) for a, b in zip(direct, magnitude) if math.isfinite(a) and math.isfinite(b)]
    result.check("|G(i w)| evaluated directly", all(abs(a - b) < 1e-6 for a, b in pairs) if pairs else None,
                 f"dB at {len(pairs)} frequencies (poles on the axis skipped)")
    try:
        import control as ct  # noqa: F401
        result.notes.append("python-control is installed: root locus / margins via run_python (control.rlocus)")
    except ImportError:
        pass
    return result


@operation("applied", "single-degree-of-freedom vibration m x'' + c x' + k x = F0 cos(w t): natural frequency, "
                      "damping ratio, damped frequency, response amplitude; checked by the characteristic roots")
def vibration(args: dict, ctx) -> Result:
    """m, c (default 0), k, F0 (optional), w (forcing angular frequency, optional)"""
    import numpy as np

    m, k = float(args["m"]), float(args["k"])
    c = float(args.get("c") or 0)
    wn = math.sqrt(k / m)
    zeta = c / (2 * math.sqrt(k * m))
    critical = math.isclose(zeta, 1.0, rel_tol=1e-9)    # c = 2 sqrt(k m) computed in floating point is not exactly 1
    underdamped = zeta < 1 and not critical
    data = {"natural_frequency_rad_s": wn, "natural_frequency_hz": wn / (2 * math.pi), "damping_ratio": zeta,
            "regime": "critically damped" if critical else "underdamped" if underdamped else "overdamped"}
    if underdamped:
        data["damped_frequency_rad_s"] = wn * math.sqrt(1 - zeta ** 2)
    result = Result(value=data, method="closed-form SDOF formulas", assumptions=["linear spring and viscous damping"])
    roots = np.roots([m, c, k])
    if underdamped:
        result.check("imaginary part of the characteristic roots = damped frequency",
                     close(abs(roots[0].imag), data["damped_frequency_rad_s"], 10), f"{abs(roots[0].imag):.10g}")
    else:
        # a double root (critical damping) comes out of np.roots with an imaginary part ~ sqrt(eps) * wn
        result.check("characteristic roots real and negative", bool((roots.real < 0).all() and
                                                                     (abs(roots.imag) < 1e-6 * wn).all()), str(roots))
    if args.get("F0") and args.get("w"):
        F0, w = float(args["F0"]), float(args["w"])
        r = w / wn
        amplitude = (F0 / k) / math.sqrt((1 - r * r) ** 2 + (2 * zeta * r) ** 2)
        data["steady_amplitude"] = amplitude
        data["phase_rad"] = math.atan2(2 * zeta * r, 1 - r * r)
        direct = F0 / abs(complex(k - m * w * w, c * w))
        result.check("amplitude from the complex impedance F0 / |k - m w^2 + i c w|", close(direct, amplitude, 10),
                     f"{direct:.10g}")
    return result


@operation("applied", "Euler-Bernoulli beam: deflection, slope, moment, shear from E I y'''' = q(x) with the support "
                      "conditions, checked by the boundary conditions and the textbook maximum deflection")
def beam(args: dict, ctx) -> Result:
    """length L, EI, load (distributed q(x), default constant 1, or 0 with a point load), q (value), supports
    ('simply_supported' | 'cantilever' | 'fixed_fixed'), point_load (optional {P, a}: a concentrated load P at
    x = a, default a = L)"""
    sp = sympy()
    x = sp.Symbol("x")

    def positive(value):                        # a named quantity (L, EI, q) is a positive symbol
        value = expr(value)
        return value.subs({s: sp.Symbol(s.name, positive=True) for s in value.free_symbols if s.name != "x"})

    L = positive(args.get("length") or args.get("L") or 1)
    EI = positive(args.get("EI") or 1)
    point = args.get("point_load") or None
    distributed = next((args[k] for k in ("load", "q") if args.get(k) not in (None, "")), 0 if point else 1)
    q = positive(distributed)                   # an explicit 0 is kept (only a point load)
    supports = str(args.get("supports") or "simply_supported")
    C = sp.symbols("C1:5")
    y = sp.integrate(q / EI, x, x, x, x) + C[0] * x ** 3 / 6 + C[1] * x ** 2 / 2 + C[2] * x + C[3]
    P = a = None
    if point:                                   # E I y'''' = P delta(x - a): the Macaulay term P <x - a>^3 / 6 EI
        if not isinstance(point, dict) or point.get("P") in (None, ""):
            raise MathLabError("point_load: {P: force, a: position from x = 0 (default L)}")
        P = positive(point["P"])
        a = positive(point["a"]) if point.get("a") not in (None, "") else L
        y += P / EI * sp.Piecewise(((x - a) ** 3 / 6, x >= a), (0, True))
    d = [y, sp.diff(y, x), sp.diff(y, x, 2), sp.diff(y, x, 3)]
    conditions = {"simply_supported": [d[0].subs(x, 0), d[2].subs(x, 0), d[0].subs(x, L), d[2].subs(x, L)],
                  "cantilever": [d[0].subs(x, 0), d[1].subs(x, 0), d[2].subs(x, L), d[3].subs(x, L)],
                  "fixed_fixed": [d[0].subs(x, 0), d[1].subs(x, 0), d[0].subs(x, L), d[1].subs(x, L)]}
    if supports not in conditions:
        raise MathLabError(f"supports: one of {', '.join(conditions)}")
    constants = sp.solve(conditions[supports], C, dict=True)[0]
    deflection = sp.simplify(y.subs(constants))
    moment = sp.simplify(-EI * sp.diff(deflection, x, 2))
    shear = sp.simplify(sp.diff(moment, x))
    data = {"deflection_y(x)": deflection, "slope": sp.simplify(sp.diff(deflection, x)), "moment_M(x)": moment,
            "shear_V(x)": shear}
    # where the deflection is largest: decided with the parameters set to 1, reported symbolically
    unit = {s: 1 for s in deflection.free_symbols | L.free_symbols if s != x}
    length = float(sp.N(L.subs(unit)))
    critical = [c for c in sp.solve(sp.diff(deflection, x), x)
                if sp.N(c.subs(unit)).is_real and -1e-12 <= float(sp.N(c.subs(unit))) <= length + 1e-12] + [L]
    extreme = max((sp.Abs(deflection.subs(x, c)) for c in critical), key=lambda v: float(sp.N(v.subs(unit))))
    data["max_abs_deflection"] = sp.simplify(extreme)
    result = Result(value=data, method="four integrations of E I y'''' = q with the support conditions",
                    assumptions=["small deflections, linear elastic (Euler-Bernoulli); y positive along the load"])
    ok = all(sp.simplify(c.subs(constants)) == 0 for c in conditions[supports])
    result.check("support conditions satisfied", ok, supports)
    # textbook maxima (uniform load; point load at mid-span, or at the tip of a cantilever): both largest at the same
    # place, so they add up; a constant symbol q is uniform too (q.is_number alone skipped it)
    standard_point = P is None or sp.simplify(a - (L if supports == "cantilever" else L / 2)) == 0
    if not q.has(x) and standard_point:
        textbook = {"simply_supported": 5 * q * L ** 4 / (384 * EI), "cantilever": q * L ** 4 / (8 * EI),
                    "fixed_fixed": q * L ** 4 / (384 * EI)}[supports]
        if P is not None:
            textbook += {"simply_supported": P * L ** 3 / (48 * EI), "cantilever": P * L ** 3 / (3 * EI),
                         "fixed_fixed": P * L ** 3 / (192 * EI)}[supports]
        result.check("textbook maximum deflection (uniform load" + (" + point load" if P is not None else "") + ")",
                     sp.simplify(extreme - sp.Abs(textbook)) == 0, f"{sp.sstr(textbook)}")
    return result


@operation("applied", "quantities with units (pint): conversion, dimension check, arithmetic of quantities; "
                      "converted back as the check")
def units(args: dict, ctx) -> Result:
    """quantity ('3 kWh', '9.81 m/s^2 * 2 kg'), to (target unit; empty = SI base units)"""
    try:
        import pint
    except ImportError:
        raise ModuleNotFoundError("pint", name="pint") from None
    registry = pint.UnitRegistry()
    text = str(args.get("quantity") or "")
    if not text:
        raise MathLabError("give the quantity, e.g. '60 mile/hour'")
    try:
        quantity = registry.parse_expression(text)
        if not isinstance(quantity, registry.Quantity):
            quantity = registry.Quantity(quantity)
        target = str(args.get("to") or "")
        converted = quantity.to(target) if target else quantity.to_base_units()
    except (pint.errors.DimensionalityError, pint.errors.UndefinedUnitError) as exc:
        raise MathLabError(str(exc)) from None
    result = Result(value={"value": float(converted.magnitude), "unit": f"{converted.units:~}",
                           "dimensionality": str(converted.dimensionality)}, method=f"pint {pint.__version__}")
    back = converted.to(quantity.units)
    result.check("converted back to the original unit", close(back.magnitude, quantity.magnitude, 12),
                 f"{back.magnitude:.12g} {quantity.units:~}")
    return result
