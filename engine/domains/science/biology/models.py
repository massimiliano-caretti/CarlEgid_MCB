"""
Population and epidemic models, simulated with the fixed-step RK4 of numeric.integrate, and the basic measures of
epidemiology.

  logistic        dN/dt = r N (1 - N/K)                       (+ the closed form, to check the integration)
  lotka_volterra  dx/dt = alpha x - beta x y ; dy/dt = delta x y - gamma y      (prey x, predators y)
  competition     dN1/dt = r1 N1 (1 - (N1 + a12 N2)/K1) ; dN2/dt = r2 N2 (1 - (N2 + a21 N1)/K2)
  sir             dS/dt = -beta S I / N ; dI/dt = beta S I / N - gamma I ; dR/dt = gamma I        R0 = beta / gamma
  seir            ... + E with incubation rate sigma (1 / mean latent period)                  R0 = beta / gamma
  epi_measures    incidence proportion (attack rate), incidence rate per person-time, prevalence, case fatality
                  ratio (Wilson 95 % intervals), herd-immunity threshold 1 - 1/R0
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.science.biology.numeric import BiologyError, Report, Series, integrate, wilson_interval

MODELS = ("logistic", "lotka_volterra", "competition", "sir", "seir")


def _need(params: dict, *names: str) -> list[float]:
    missing = [n for n in names if params.get(n) in (None, "")]
    if missing:
        raise BiologyError("missing parameter(s): " + ", ".join(missing))
    try:
        return [float(params[n]) for n in names]
    except (TypeError, ValueError) as exc:
        raise BiologyError(f"parameters must be numbers ({exc})") from exc


def simulate(model: str, params: dict, t_end: float, dt: float | None = None, time_unit: str = "days") -> Report:
    if model not in MODELS:
        raise BiologyError(f"model must be one of {', '.join(MODELS)}")
    t_end = float(t_end)
    step = float(dt) if dt else t_end / 2000.0
    report = Report(x_label=f"time ({time_unit})", y_label="individuals", title=model.replace("_", "-"))
    if model == "logistic":
        n0, r, k = _need(params, "N0", "r", "K")
        times, states = integrate(lambda t, y: np.array([r * y[0] * (1 - y[0] / k)]), [n0], t_end, step)
        exact = k / (1 + (k - n0) / n0 * np.exp(-r * times)) if n0 > 0 else np.zeros_like(times)
        error = float(np.max(np.abs(states[:, 0] - exact)))
        report.series = [Series("N (logistic)", times.tolist(), states[:, 0].tolist())]
        report.lines.append(f"Logistic growth N0 = {n0:g}, r = {r:g} per {time_unit}, K = {k:g}: N({t_end:g}) = "
                            f"{states[-1, 0]:.6g}; inflection at N = K/2 at t = "
                            + (f"{math.log((k - n0) / n0) / r:.4g} {time_unit}" if 0 < n0 < k / 2 and r > 0 else
                               "n/a") + f"; RK4 vs closed form: max difference {error:.2g}")
        names = ["N"]
    elif model == "lotka_volterra":
        x0, y0, alpha, beta, delta, gamma = _need(params, "prey0", "predator0", "alpha", "beta", "delta", "gamma")
        times, states = integrate(lambda t, y: np.array([alpha * y[0] - beta * y[0] * y[1],
                                                          delta * y[0] * y[1] - gamma * y[1]]),
                                  [x0, y0], t_end, step)
        names = ["prey", "predators"]
        report.lines.append(f"Lotka-Volterra: equilibrium prey* = gamma/delta = {gamma / delta:.4g}, predators* = "
                            f"alpha/beta = {alpha / beta:.4g}; period of small oscillations ~ 2π/sqrt(alpha·gamma) = "
                            f"{2 * math.pi / math.sqrt(alpha * gamma):.4g} {time_unit}")
    elif model == "competition":
        n1, n2, r1, r2, k1, k2, a12, a21 = _need(params, "N1", "N2", "r1", "r2", "K1", "K2", "a12", "a21")
        times, states = integrate(lambda t, y: np.array([r1 * y[0] * (1 - (y[0] + a12 * y[1]) / k1),
                                                          r2 * y[1] * (1 - (y[1] + a21 * y[0]) / k2)]),
                                  [n1, n2], t_end, step)
        names = ["species 1", "species 2"]
        if a12 * a21 < 1 and k1 > a12 * k2 and k2 > a21 * k1:
            outcome = "stable coexistence"
        elif k1 > a12 * k2 and k2 < a21 * k1:
            outcome = "species 1 excludes species 2"
        elif k2 > a21 * k1 and k1 < a12 * k2:
            outcome = "species 2 excludes species 1"
        else:
            outcome = "unstable: the winner depends on the starting numbers"
        report.lines.append(f"Lotka-Volterra competition: isocline analysis -> {outcome}.")
    else:
        if model == "sir":
            s0, i0, r0_, beta, gamma = _need(params, "S0", "I0", "R0", "beta", "gamma")
            e0, sigma = 0.0, None
        else:
            s0, e0, i0, r0_, beta, sigma, gamma = _need(params, "S0", "E0", "I0", "R0", "beta", "sigma", "gamma")
        n = s0 + e0 + i0 + r0_
        if n <= 0 or gamma <= 0:
            raise BiologyError("the population and gamma must be positive")
        if model == "sir":
            rhs = lambda t, y: np.array([-beta * y[0] * y[1] / n, beta * y[0] * y[1] / n - gamma * y[1],  # noqa: E731
                                         gamma * y[1]])
            times, states = integrate(rhs, [s0, i0, r0_], t_end, step)
            names, infected = ["S", "I", "R"], 1
        else:
            rhs = lambda t, y: np.array([-beta * y[0] * y[2] / n, beta * y[0] * y[2] / n - sigma * y[1],  # noqa: E731
                                         sigma * y[1] - gamma * y[2], gamma * y[2]])
            times, states = integrate(rhs, [s0, e0, i0, r0_], t_end, step)
            names, infected = ["S", "E", "I", "R"], 2
        basic = beta / gamma
        peak = int(np.argmax(states[:, infected]))
        report.lines.append(f"{model.upper()} model, N = {n:g}: R0 = beta/gamma = {basic:.4g}; infectious period "
                            f"1/gamma = {1 / gamma:.4g} {time_unit}"
                            + (f"; latent period 1/sigma = {1 / sigma:.4g} {time_unit}" if sigma else ""))
        report.lines.append(f"peak of infectious I = {states[peak, infected]:.6g} at t = {times[peak]:.4g} {time_unit};"
                            f" at t = {t_end:g}: S = {states[-1, 0]:.6g}, recovered R = {states[-1, -1]:.6g} "
                            f"({100 * states[-1, -1] / n:.2f} % of N)")
        if basic > 1:
            final = _final_size(basic)
            report.lines.append(f"final size equation (whole epidemic, S0 ≈ N): {100 * final:.2f} % infected; "
                                f"herd-immunity threshold 1 - 1/R0 = {100 * (1 - 1 / basic):.2f} %")
        else:
            report.lines.append("R0 <= 1: no epidemic (the infection dies out).")
    report.series = report.series or [Series(name, times.tolist(), states[:, i].tolist()) for i, name in
                                      enumerate(names)]
    report.rows = [{"time": float(t), **{name: float(states[j, i]) for i, name in enumerate(names)}}
                   for j, t in enumerate(times)]
    report.lines.append(f"Integration: fixed-step RK4, step {t_end / math.ceil(t_end / step):.4g} {time_unit}, "
                        f"{t_end:g} {time_unit} simulated (deterministic model: real populations add noise).")
    return report


def _final_size(basic: float) -> float:
    """z = 1 - exp(-R0 z), solved by bisection on (0, 1]."""
    low, high = 1e-12, 1.0
    for _ in range(200):
        mid = (low + high) / 2
        if mid - (1 - math.exp(-basic * mid)) < 0:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def epi_measures(params: dict) -> Report:
    report = Report()
    population = params.get("population")
    if params.get("new_cases") not in (None, "") and population:
        cases, pop = float(params["new_cases"]), float(population)
        low, high = wilson_interval(cases, pop)
        report.lines.append(f"incidence proportion (attack rate) = {cases:g} / {pop:g} = {cases / pop:.4%} "
                            f"(95% CI {low:.4%} to {high:.4%}) = {100000 * cases / pop:.4g} per 100,000")
    if params.get("new_cases") not in (None, "") and params.get("person_time"):
        cases, time = float(params["new_cases"]), float(params["person_time"])
        report.lines.append(f"incidence rate = {cases:g} / {time:g} person-time = {cases / time:.4g} per person-time "
                            f"unit ({1000 * cases / time:.4g} per 1,000)")
    if params.get("existing_cases") not in (None, "") and population:
        cases, pop = float(params["existing_cases"]), float(population)
        low, high = wilson_interval(cases, pop)
        report.lines.append(f"prevalence = {cases:g} / {pop:g} = {cases / pop:.4%} (95% CI {low:.4%} to {high:.4%})")
    if params.get("deaths") not in (None, "") and params.get("new_cases"):
        deaths, cases = float(params["deaths"]), float(params["new_cases"])
        low, high = wilson_interval(deaths, cases)
        report.lines.append(f"case fatality ratio = {deaths:g} / {cases:g} = {deaths / cases:.4%} (95% CI {low:.4%} to "
                            f"{high:.4%}; biased by under-ascertainment and by deaths still to come)")
    if params.get("r0") not in (None, ""):
        r0 = float(params["r0"])
        if r0 > 1:
            report.lines.append(f"herd-immunity threshold 1 - 1/R0 = {1 - 1 / r0:.2%}; with vaccine efficacy E the "
                                "coverage needed is (1 - 1/R0) / E")
        else:
            report.lines.append("R0 <= 1: no sustained transmission.")
    if params.get("beta") not in (None, "") and params.get("gamma"):
        report.lines.append(f"R0 = beta / gamma = {float(params['beta']) / float(params['gamma']):.4g}")
    if not report.lines:
        raise BiologyError("give new_cases + population (attack rate), new_cases + person_time (rate), "
                           "existing_cases + population (prevalence), deaths + new_cases (CFR), r0, or beta + gamma")
    return report
