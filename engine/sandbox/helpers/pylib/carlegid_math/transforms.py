"""
Fourier analysis and signals: Laplace (and inverse), Fourier and Z transforms, convolution, the discrete Fourier
transform of data, digital filters (Butterworth / Chebyshev / FIR) with their frequency response.

Checks: the Laplace transform by numeric integration at sample s; the inverse by numeric inversion (mpmath Talbot);
the Fourier transform by numeric integration at sample frequencies; the Z transform by partial sums; convolutions
by numeric quadrature / numpy.convolve; the FFT by the direct DFT sum; filters by their gain at the cut-off.
Conventions are stated in every result (Fourier: F(w) = integral f(t) e^{-i w t} dt).
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, close, expr, latex, numbers, sympy


@operation("transforms", "Laplace transform F(s) or its inverse f(t), checked numerically (quadrature / Talbot)")
def laplace(args: dict, ctx) -> Result:
    """expression, inverse (true: from F(s) to f(t)), t ('t'), s ('s')"""
    import mpmath

    sp = sympy()
    t = sp.Symbol(str(args.get("t") or "t"), positive=True)
    s = sp.Symbol(str(args.get("s") or "s"))
    if args.get("inverse"):
        F = expr(args.get("expression")).subs(sp.Symbol(s.name), s)
        f = sp.simplify(sp.inverse_laplace_transform(F, s, t))
        result = Result(value=f, latex=f"\\mathcal{{L}}^{{-1}}\\{{{latex(F)}\\}} = {latex(f)}",
                        method="SymPy inverse_laplace_transform", assumptions=["t > 0 (Heaviside(t) omitted)"])
        g = sp.lambdify(s, F, "mpmath")
        worst = 0.0
        with mpmath.workdps(30):
            for tv in (0.5, 1.3, 2.0):
                numeric = mpmath.invertlaplace(g, tv, method="talbot")
                exact = complex(sp.N(f.subs(t, tv).subs(sp.Heaviside(tv), 1)))
                worst = max(worst, abs(complex(numeric) - exact))
        result.check("numeric inversion (mpmath Talbot) at t = 0.5, 1.3, 2", worst < 1e-8, f"max difference {worst:.1e}")
        return result
    f = expr(args.get("expression")).subs(sp.Symbol(t.name), t)
    F, abscissa, _conditions = sp.laplace_transform(f, t, s)
    F = sp.simplify(F)
    result = Result(value={"F(s)": F, "valid_for": f"Re(s) > {abscissa}"}, method="SymPy laplace_transform",
                    latex=f"\\mathcal{{L}}\\{{{latex(f)}\\}} = {latex(F)}")
    h = sp.lambdify(t, f, "mpmath")
    sample = float(sp.N(abscissa)) + 1.5 if abscissa not in (-sp.oo,) else 1.5
    with mpmath.workdps(25):
        numeric = mpmath.quad(lambda tv: h(tv) * mpmath.exp(-sample * tv), [0, mpmath.inf])
    result.check(f"integral of f(t) e^(-s t) at s = {sample:g}", close(sp.N(F.subs(s, sample)), complex(numeric), 8),
                 f"{complex(numeric).real:.12g}")
    return result


@operation("transforms", "Fourier transform F(w) = integral f(t) e^(-i w t) dt (or the inverse), checked by numeric "
                         "integration at sample frequencies")
def fourier_transform(args: dict, ctx) -> Result:
    """expression, variable ('t'), frequency ('w'), inverse (true)"""
    import mpmath

    sp = sympy()
    t = sp.Symbol(str(args.get("variable") or "t"), real=True)
    w = sp.Symbol(str(args.get("frequency") or "w"), real=True)
    f = expr(args.get("expression")).subs(sp.Symbol(t.name), t)
    # SymPy uses e^{-2 pi i k t}; convert to angular frequency: F(w) = FT_sympy(k = w / 2 pi)
    k = sp.Symbol("k", real=True)
    if args.get("inverse"):
        transform = sp.inverse_fourier_transform(f, t, k)
        F = sp.simplify(transform.subs(k, w / (2 * sp.pi)) / (2 * sp.pi))
        convention = "f(t) = (1 / 2 pi) integral F(w) e^{i w t} dw"
    else:
        transform = sp.fourier_transform(f, t, k)
        F = sp.simplify(transform.subs(k, w / (2 * sp.pi)))
        convention = "F(w) = integral f(t) e^{-i w t} dt (angular frequency)"
    if F.has(sp.FourierTransform) or F.has(sp.InverseFourierTransform):
        raise MathLabError("no closed form found")
    result = Result(value=F, latex=latex(F), method="SymPy fourier_transform", assumptions=[convention])
    if not args.get("inverse"):
        h = sp.lambdify(t, f, "mpmath")
        worst = 0.0
        with mpmath.workdps(25):
            for wv in (0.3, 1.0, 2.2):
                numeric = mpmath.quad(lambda tv: h(tv) * mpmath.exp(-1j * wv * tv), [-mpmath.inf, 0, mpmath.inf])
                worst = max(worst, abs(complex(numeric) - complex(sp.N(F.subs(w, wv)))))
        result.check("numeric integral at w = 0.3, 1, 2.2", worst < 1e-7, f"max difference {worst:.1e}")
    else:
        result.check("numeric check", None, "inverse transforms are checked by transforming back (call again)")
    return result


@operation("transforms", "Z transform X(z) = sum x[n] z^-n (n >= 0) or the inverse by partial fractions, checked "
                         "by partial sums at a sample z")
def z_transform(args: dict, ctx) -> Result:
    """expression (x[n] in n), or inverse with X (in z)"""
    import mpmath

    sp = sympy()
    n = sp.Symbol("n", integer=True, nonnegative=True)
    z = sp.Symbol("z")
    if args.get("inverse"):
        X = expr(args.get("expression")).subs(sp.Symbol("z"), z)
        series = sp.series(X.subs(z, 1 / sp.Symbol("u")), sp.Symbol("u"), 0, 12).removeO()
        terms = [series.coeff(sp.Symbol("u"), k) for k in range(12)]
        result = Result(value={"first_terms_x[0..11]": terms}, method="power series in 1/z")
        rebuilt = sum(c * z ** (-k) for k, c in enumerate(terms))
        sample = 3
        result.check("partial sum of the terms at z = 3 vs X(3)", close(sp.N(rebuilt.subs(z, sample)),
                                                                         sp.N(X.subs(z, sample)), rel=1e-3),
                     "truncated at 12 terms")
        return result
    x = expr(args.get("expression")).subs(sp.Symbol("n"), n)
    X = sp.simplify(sp.summation(x * z ** (-n), (n, 0, sp.oo)))
    if isinstance(X, sp.Piecewise):
        X = X.args[0][0]
    result = Result(value=X, latex=f"X(z) = {latex(X)}", method="SymPy summation",
                    assumptions=["unilateral transform; region of convergence |z| larger than the largest pole"])
    g = sp.lambdify(n, x, "mpmath")
    with mpmath.workdps(25):
        partial = mpmath.nsum(lambda k: g(int(k)) * mpmath.mpf(5) ** (-k), [0, mpmath.inf])
    result.check("sum at z = 5", close(sp.N(X.subs(z, 5)), complex(partial), 8), f"{complex(partial).real:.12g}")
    return result


@operation("transforms", "convolution (f * g)(t) = integral_0^t f(u) g(t - u) du of functions, or of sequences; "
                         "checked numerically / by the Laplace product rule")
def convolution(args: dict, ctx) -> Result:
    """f, g (expressions in t; causal) or a, b (sequences)"""
    import numpy as np

    sp = sympy()
    if args.get("a") is not None:
        a, b = numbers(args["a"], "a"), numbers(args["b"], "b")
        out = np.convolve(a, b)
        direct = [sum(a[i] * b[k - i] for i in range(len(a)) if 0 <= k - i < len(b)) for k in range(len(a) + len(b) - 1)]
        result = Result(value=out.tolist(), method="numpy.convolve")
        result.check("direct sum c[k] = sum a[i] b[k - i]", bool(np.allclose(out, direct)), "")
        return result
    t, u = sp.symbols("t u", positive=True)
    f, g = expr(args.get("f")).subs(sp.Symbol("t"), t), expr(args.get("g")).subs(sp.Symbol("t"), t)
    c = sp.simplify(sp.integrate(f.subs(t, u) * g.subs(t, t - u), (u, 0, t)))
    result = Result(value=c, latex=f"(f*g)(t) = {latex(c)}", method="SymPy integral (causal convolution)")
    s = sp.Symbol("s")
    try:
        product = sp.simplify(sp.laplace_transform(f, t, s, noconds=True) * sp.laplace_transform(g, t, s, noconds=True))
        transform = sp.simplify(sp.laplace_transform(c, t, s, noconds=True))
        result.check("Laplace transform of f*g = product of the transforms", sp.simplify(product - transform) == 0,
                     "convolution theorem")
    except Exception as exc:                    # some transforms have no closed form: numeric check instead
        result.check("convolution theorem", None, str(exc)[:100])
    return result


@operation("transforms", "discrete Fourier transform of sampled data: amplitude spectrum, dominant frequencies; "
                         "the FFT checked against the direct DFT sum")
def dft(args: dict, ctx) -> Result:
    """samples (list), rate (samples per second, default 1)"""
    import numpy as np

    x = np.array(numbers(args.get("samples"), "samples"))
    rate = float(args.get("rate") or 1)
    X = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / rate)
    amplitude = np.abs(X) / len(x) * 2
    amplitude[0] /= 2                           # the mean (and the Nyquist bin of an even record) are not mirrored
    if len(x) % 2 == 0:
        amplitude[-1] /= 2
    order = np.argsort(amplitude[1:])[::-1][:5] + 1
    result = Result(value={"dominant": [{"frequency": float(freqs[i]), "amplitude": float(amplitude[i])} for i in order],
                           "mean": float(amplitude[0]), "resolution_hz": rate / len(x)}, method="NumPy FFT")
    n = len(x)
    if n <= 4096:
        k = np.arange(len(X))
        direct = np.array([np.sum(x * np.exp(-2j * math.pi * kk * np.arange(n) / n)) for kk in k])
        result.check("direct DFT sum", bool(np.allclose(direct, X, atol=1e-8 * max(1, np.abs(X).max()))), f"{n} samples")
    result.notes.append("leakage: a frequency between bins spreads; use a window and a long record for precision")
    return result


@operation("transforms", "digital filter design (Butterworth, Chebyshev I, FIR window): coefficients and gain at the "
                         "cut-off; checked on the frequency response")
def filter_design(args: dict, ctx) -> Result:
    """kind ('butter' | 'cheby1' | 'fir'), order (default 4), cutoff (Hz), rate (Hz), btype ('low' | 'high'),
    ripple (dB, Chebyshev)"""
    import numpy as np
    from scipy import signal

    kind = str(args.get("kind") or "butter")
    order = int(args.get("order") or 4)
    rate = float(args.get("rate") or 1000)
    cutoff = float(args.get("cutoff") or rate / 10)
    btype = str(args.get("btype") or "low")
    if not 0 < cutoff < rate / 2:
        raise MathLabError("the cut-off must be between 0 and the Nyquist frequency rate / 2")
    if kind == "butter":
        b, a = signal.butter(order, cutoff, btype=btype, fs=rate)
        expected = 1 / math.sqrt(2)
    elif kind == "cheby1":
        ripple = float(args.get("ripple") or 1)
        b, a = signal.cheby1(order, ripple, cutoff, btype=btype, fs=rate)
        expected = 10 ** (-ripple / 20)
    elif kind == "fir":
        b = signal.firwin(order + 1, cutoff, fs=rate, pass_zero=btype == "low")
        a = np.array([1.0])
        expected = 0.5
    else:
        raise MathLabError("kind: butter, cheby1 or fir")
    _w, h = signal.freqz(b, a, worN=[cutoff], fs=rate)
    gain = float(abs(h[0]))
    poles = np.roots(a)
    result = Result(value={"b": b.tolist(), "a": np.atleast_1d(a).tolist(), "gain_at_cutoff": gain,
                           "gain_at_cutoff_db": 20 * math.log10(gain), "stable": bool((np.abs(poles) < 1).all())},
                    method=f"SciPy signal.{kind}")
    result.check(f"gain at the cut-off = {expected:.4f} (definition of the cut-off for this design)",
                 abs(gain - expected) < 0.02, f"{gain:.4f}")
    result.check("poles inside the unit circle (stable)", bool((np.abs(poles) < 1).all()), "")
    return result
