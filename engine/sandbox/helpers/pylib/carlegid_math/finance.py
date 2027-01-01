"""
Financial mathematics: compound interest (nominal / effective / continuous), annuities (present and future value,
payment), amortisation schedules, net present value and internal rate of return, bond price and yield, options
(Black-Scholes European prices and Greeks).

Checks: the amortisation schedule ends at a zero balance and its principal parts add up to the loan; annuity values
by summing every discounted payment; the IRR by NPV(IRR) = 0 and a second root finder; bond yields by repricing;
Black-Scholes prices by put-call parity and by a binomial tree (Cox-Ross-Rubinstein).
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, close, numbers


@operation("finance", "compound interest: future / present value with periodic or continuous compounding, effective "
                      "annual rate; checked period by period")
def interest(args: dict, ctx) -> Result:
    """principal, rate (annual nominal, e.g. 0.05), years, periods_per_year (default 1; 0 = continuous)"""
    P, r, t = float(args["principal"]), float(args["rate"]), float(args["years"])
    m = int(args.get("periods_per_year") if args.get("periods_per_year") is not None else 1)
    if m == 0:
        future = P * math.exp(r * t)
        effective = math.exp(r) - 1
    else:
        future = P * (1 + r / m) ** (m * t)
        effective = (1 + r / m) ** m - 1
    result = Result(value={"future_value": future, "interest": future - P, "effective_annual_rate": effective},
                    method="compound interest formula")
    if m and float(m * t).is_integer():
        balance = P
        for _ in range(int(m * t)):
            balance += balance * r / m
        result.check("balance accumulated period by period", close(balance, future, 11), f"{balance:.10f}")
    else:
        result.check("(1 + effective rate)^t", close(P * (1 + effective) ** t, future, 11), "same value")
    return result


@operation("finance", "annuity: present / future value of n equal payments or the payment for a given present "
                      "value; checked by summing every discounted payment")
def annuity(args: dict, ctx) -> Result:
    """rate (per period), n (periods), payment or present_value, due (true: payments at the start)"""
    i, n = float(args["rate"]), int(args["n"])
    due = bool(args.get("due"))
    factor = (1 - (1 + i) ** -n) / i if i else n
    if due:
        factor *= 1 + i
    if args.get("payment") is not None:
        payment = float(args["payment"])
        pv = payment * factor
    elif args.get("present_value") is not None:
        pv = float(args["present_value"])
        payment = pv / factor
    else:
        raise MathLabError("give payment or present_value")
    fv = pv * (1 + i) ** n
    result = Result(value={"payment": payment, "present_value": pv, "future_value": fv},
                    method="annuity formulas" + (" (annuity due)" if due else " (ordinary annuity)"))
    start = 0 if due else 1
    summed = sum(payment * (1 + i) ** -k for k in range(start, n + start))
    result.check("sum of every discounted payment", close(summed, pv, 11), f"{summed:.10f}")
    return result


@operation("finance", "amortisation schedule of a loan (French: constant payment; Italian: constant principal); "
                      "checked by the final balance 0 and the principal total")
def amortization(args: dict, ctx) -> Result:
    """loan, rate (per period), n (periods), method ('french' | 'italian')"""
    L, i, n = float(args["loan"]), float(args["rate"]), int(args["n"])
    method = str(args.get("method") or "french")
    rows, balance = [], L
    payment = L * i / (1 - (1 + i) ** -n) if i else L / n
    for k in range(1, n + 1):
        interest_part = balance * i
        principal = (payment - interest_part) if method == "french" else L / n
        instalment = principal + interest_part
        balance -= principal
        rows.append({"period": k, "instalment": instalment, "interest": interest_part, "principal": principal,
                     "balance": balance})
    result = Result(value={"payment" if method == "french" else "first_instalment": rows[0]["instalment"],
                           "total_interest": sum(r["interest"] for r in rows), "schedule": rows[:60]},
                    method=f"{method} amortisation")
    result.check("final balance = 0", abs(balance) < 1e-6 * L, f"{balance:.2e}")
    result.check("principal parts add up to the loan", close(sum(r["principal"] for r in rows), L, 11), "")
    if n > 60:
        result.notes.append(f"schedule shown for the first 60 of {n} periods")
    return result


@operation("finance", "net present value and internal rate of return of cash flows; IRR checked by NPV(IRR) = 0 and "
                      "a second root finder")
def npv_irr(args: dict, ctx) -> Result:
    """cashflows (list, the first at time 0), rate (discount rate for the NPV)"""
    from scipy.optimize import brentq, newton

    flows = numbers(args.get("cashflows"), "cashflows")

    def npv(r: float) -> float:
        return sum(c / (1 + r) ** k for k, c in enumerate(flows))

    data = {}
    if args.get("rate") is not None:
        data["npv"] = npv(float(args["rate"]))
    result = Result(value=data, method="discounted cash flows")
    signs = sum(1 for a, b in zip(flows, flows[1:]) if a * b < 0)
    try:
        irr = brentq(npv, -0.99, 10, xtol=1e-14)
        data["irr"] = irr
        result.check("NPV at the IRR = 0", abs(npv(irr)) < 1e-8 * max(1, max(abs(c) for c in flows)), f"{npv(irr):.1e}")
        second = newton(npv, 0.1, tol=1e-14, maxiter=200)
        result.check("Newton's method from 10% (second root finder)", abs(second - irr) < 1e-8 or signs > 1,
                     f"{second:.12g}" + (" (several sign changes: several IRRs may exist)" if signs > 1 else ""))
    except (ValueError, RuntimeError):
        data["irr"] = None
        result.check("IRR", None, "no IRR in (-99%, 1000%): no sign change of the NPV")
    return result


@operation("finance", "bond: price from the yield or yield to maturity from the price, Macaulay / modified duration; "
                      "the yield checked by repricing")
def bond(args: dict, ctx) -> Result:
    """face (default 100), coupon_rate (annual), years, frequency (default 1), yield (annual) or price"""
    from scipy.optimize import brentq

    face = float(args.get("face") or 100)
    coupon = float(args["coupon_rate"]) * face / int(args.get("frequency") or 1)
    f = int(args.get("frequency") or 1)
    n = int(round(float(args["years"]) * f))

    def price(y: float) -> float:
        return sum(coupon / (1 + y / f) ** k for k in range(1, n + 1)) + face / (1 + y / f) ** n

    if args.get("yield") is not None:
        y = float(args["yield"])
        p = price(y)
    elif args.get("price") is not None:
        p = float(args["price"])
        y = brentq(lambda r: price(r) - p, -0.5, 2, xtol=1e-14)
    else:
        raise MathLabError("give yield or price")
    times = [k / f for k in range(1, n + 1)]
    flows = [coupon] * (n - 1) + [coupon + face]
    pv = [c / (1 + y / f) ** (k + 1) for k, c in enumerate(flows)]
    macaulay = sum(t * v for t, v in zip(times, pv)) / sum(pv)
    result = Result(value={"price": p, "yield": y, "macaulay_duration": macaulay,
                           "modified_duration": macaulay / (1 + y / f)}, method="discounted coupons")
    result.check("repricing at the yield", close(price(y), p, 11), f"{price(y):.10f}")
    h = 1e-6
    numeric = -(price(y + h) - price(y - h)) / (2 * h) / p
    result.check("modified duration = -(dP/dy)/P numerically", close(numeric, macaulay / (1 + y / f), 6),
                 f"{numeric:.8g}")
    return result


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


@operation("finance", "European option (Black-Scholes): call / put price and Greeks; checked by put-call parity "
                      "and a 2000-step binomial tree")
def option(args: dict, ctx) -> Result:
    """S (spot), K (strike), T (years), r (risk-free rate), sigma (volatility), q (dividend yield, default 0)"""
    S, K, T, r, sigma = (float(args[k]) for k in ("S", "K", "T", "r", "sigma"))
    q = float(args.get("q") or 0)
    d1 = (math.log(S / K) + (r - q + sigma ** 2 / 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    call = S * math.exp(-q * T) * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    put = K * math.exp(-r * T) * _norm_cdf(-d2) - S * math.exp(-q * T) * _norm_cdf(-d1)
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    data = {"call": call, "put": put, "delta_call": math.exp(-q * T) * _norm_cdf(d1),
            "gamma": math.exp(-q * T) * pdf / (S * sigma * math.sqrt(T)), "vega": S * math.exp(-q * T) * pdf * math.sqrt(T),
            "d1": d1, "d2": d2}
    result = Result(value=data, method="Black-Scholes-Merton", assumptions=["European exercise, lognormal prices, "
                                                                            "constant r and sigma"])
    parity = call - put - (S * math.exp(-q * T) - K * math.exp(-r * T))
    result.check("put-call parity C - P = S e^{-qT} - K e^{-rT}", abs(parity) < 1e-10 * max(1, S), f"{parity:.1e}")
    steps = 2000
    dt = T / steps
    u = math.exp(sigma * math.sqrt(dt))
    d = 1 / u
    p = (math.exp((r - q) * dt) - d) / (u - d)
    disc = math.exp(-r * dt)
    values = [max(S * u ** j * d ** (steps - j) - K, 0.0) for j in range(steps + 1)]
    for i in range(steps, 0, -1):
        values = [disc * (p * values[j + 1] + (1 - p) * values[j]) for j in range(i)]
    result.check("binomial tree (Cox-Ross-Rubinstein, 2000 steps)", abs(values[0] - call) < 5e-3 * max(1, call),
                 f"{values[0]:.6f}")
    return result
