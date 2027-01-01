"""Measurement uncertainty (GUM budget checked by Monte Carlo) and significant figures."""

from __future__ import annotations

import ast
import math
from typing import Any, Callable

import numpy as np

from engine.domains.science.chemistry.stats.distributions import StatsError, normal_ppf, t_ppf


# --------------------------------------------------------------------------- #
# Measurement uncertainty (GUM) with a Monte Carlo check
# --------------------------------------------------------------------------- #

_FUNCTIONS = {"sqrt": np.sqrt, "log": np.log, "ln": np.log, "log10": np.log10, "exp": np.exp, "sin": np.sin,
              "cos": np.cos, "tan": np.tan, "abs": np.abs, "pi": math.pi, "e": math.e}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Load, ast.Constant, ast.Call, ast.Add, ast.Sub,
            ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd)


def compile_expression(expression: str) -> Callable[[dict], Any]:
    """A safe arithmetic expression (numbers, variables, + - * / **, sqrt log ln log10 exp sin cos tan abs pi e)."""
    text = str(expression or "").replace("^", "**").strip()
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise StatsError(f"cannot read the expression: {exc.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise StatsError(f"not allowed in an expression: {type(node).__name__}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS):
            raise StatsError("only sqrt, log, ln, log10, exp, sin, cos, tan and abs may be called")
        if isinstance(node, ast.Constant) and (isinstance(node.value, bool)
                                               or not isinstance(node.value, (int, float))):
            raise StatsError("only numbers may appear as constants")
        if isinstance(node, ast.Constant):
            # floats only: "9**9**9" on Python ints would compute a number of millions of digits (the engine hangs);
            # on floats it overflows at once
            node.value = float(node.value)
    code = compile(tree, "<expression>", "eval")

    def evaluate(variables: dict) -> Any:
        return eval(code, {"__builtins__": {}}, {**_FUNCTIONS, **variables})      # names and nodes checked above

    return evaluate


def _standard_uncertainty(spec: dict) -> float:
    kind = str(spec.get("distribution") or "normal").lower()
    if "u" in spec:
        return float(spec["u"])
    if "half_width" in spec:
        a = float(spec["half_width"])
        return a / math.sqrt(3) if kind == "rectangular" else a / math.sqrt(6) if kind == "triangular" else a
    if "U" in spec:
        return float(spec["U"]) / float(spec.get("k", 2))
    raise StatsError("each input needs u (standard uncertainty), U with k, or half_width with a distribution")


def uncertainty_budget(expression: str, inputs: dict, coverage: float = 0.95, trials: int = 200_000,
                       seed: int = 1) -> dict:
    """
    GUM budget of y = f(inputs). inputs: name -> {value, u | U + k | half_width + distribution (rectangular,
    triangular, normal), dof (optional)}. Checked by a Monte Carlo propagation with the same distributions.
    """
    function = compile_expression(expression)
    if not inputs:
        raise StatsError("no inputs")
    values = {name: float(spec["value"]) for name, spec in inputs.items()}
    try:
        y = float(function(values))
    except NameError as exc:
        raise StatsError(f"the expression uses an input that is not given: {exc}") from None
    except (ArithmeticError, ValueError, TypeError) as exc:
        raise StatsError(f"the expression cannot be evaluated at the input values: {exc}") from None
    rows, variance = [], 0.0
    for name, spec in inputs.items():
        u = _standard_uncertainty(spec)
        step = u * 1e-3 if u else max(abs(values[name]) * 1e-8, 1e-12)
        up, down = dict(values), dict(values)
        up[name] += step
        down[name] -= step
        c = (float(function(up)) - float(function(down))) / (2 * step)
        contribution = c * u
        variance += contribution ** 2
        rows.append({"input": name, "value": values[name], "u": u,
                     "distribution": str(spec.get("distribution") or "normal"), "sensitivity": c,
                     "contribution": contribution, "dof": spec.get("dof")})
    uc = math.sqrt(variance)
    for row in rows:
        row["share_percent"] = 100 * row["contribution"] ** 2 / variance if variance else 0.0
    finite = [r for r in rows if r["dof"] not in (None, 0)]
    if finite and uc:
        denominator = sum(r["contribution"] ** 4 / float(r["dof"]) for r in finite)
        veff = uc ** 4 / denominator if denominator else math.inf
    else:
        veff = math.inf
    k = t_ppf(1 - (1 - coverage) / 2, veff) if math.isfinite(veff) else normal_ppf(1 - (1 - coverage) / 2)
    # check: Monte Carlo propagation (JCGM 101)
    rng = np.random.default_rng(seed)
    draws = {}
    for name, spec in inputs.items():
        kind = str(spec.get("distribution") or "normal").lower()
        u = _standard_uncertainty(spec)
        if kind == "rectangular":
            a = u * math.sqrt(3)
            draws[name] = rng.uniform(values[name] - a, values[name] + a, trials)
        elif kind == "triangular":
            a = u * math.sqrt(6)
            draws[name] = rng.triangular(values[name] - a, values[name], values[name] + a, trials)
        else:
            draws[name] = rng.normal(values[name], u, trials)
    with np.errstate(all="ignore"):
        simulated = np.asarray(function(draws), dtype=float)
    simulated = simulated[np.isfinite(simulated)]
    low, high = np.quantile(simulated, [(1 - coverage) / 2, 1 - (1 - coverage) / 2])
    mc_sd = float(simulated.std(ddof=1))
    rounded = round_to_uncertainty(y, k * uc)
    return {"expression": expression, "y": y, "combined_standard_uncertainty": uc,
            "effective_dof": veff if math.isfinite(veff) else "infinite", "coverage_factor": k,
            "expanded_uncertainty": k * uc, "coverage": coverage, "budget": rows,
            "result": f"{rounded['value']} ± {rounded['uncertainty']} (k = {k:.2f}, {round(coverage * 100)} %)",
            "notes": ["first-order GUM propagation; inputs treated as uncorrelated"],
            "check": {"monte_carlo_sd": mc_sd, "monte_carlo_mean": float(simulated.mean()),
                      "monte_carlo_interval": [float(low), float(high)], "trials": int(simulated.size),
                      "agrees": abs(mc_sd - uc) <= 0.05 * uc + 1e-15,
                      "note": "a disagreement means the function is markedly non-linear over the uncertainties: "
                              "use the Monte Carlo interval"}}


# --------------------------------------------------------------------------- #
# Significant figures
# --------------------------------------------------------------------------- #

def round_sig(value: float, figures: int) -> str:
    if value == 0 or not math.isfinite(value):
        return str(value)
    return f"{value:.{max(1, int(figures))}g}" if abs(value) >= 1e-4 and abs(value) < 1e15 else \
        f"{value:.{max(0, int(figures) - 1)}e}"


def round_to_uncertainty(value: float, uncertainty: float, figures: int = 2) -> dict:
    """The uncertainty to `figures` significant figures (GUM: at most two) and the value to the same decimal place."""
    if not uncertainty or not math.isfinite(uncertainty):
        return {"value": f"{value:g}", "uncertainty": "0", "decimals": None}
    exponent = math.floor(math.log10(abs(uncertainty)))
    decimals = figures - 1 - exponent
    u = round(abs(uncertainty), decimals)
    if u >= 10 ** (exponent + 1) and figures > 1:              # 0.0996 -> 0.10: one digit more appeared
        decimals -= 1
        u = round(abs(uncertainty), decimals)
    v = round(value, decimals)
    fmt = (lambda number: f"{number:.{decimals}f}") if decimals > 0 else (lambda number: f"{number:.0f}")
    return {"value": fmt(v), "uncertainty": fmt(u), "decimals": decimals}
