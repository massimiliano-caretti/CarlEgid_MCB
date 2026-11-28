"""
What the variables add BEYOND the bookmakers' prices, measured. The base of every match is the market: its 1X2 and
Over/Under 2.5 prices before the kick-off, margin removed (Shin), turned into the two teams' expected goals
(scores.goals_from_market). Each variable then moves a team's expected goals by exp(coefficient * value):

  model      log(model lambda / market lambda): what the goal model sees that the price does not
  rest       days of rest more than the opponent (clipped to +-4), for and against
  derby      a city derby: on both teams' goals, and on the home advantage
  dead       nothing to play for (last 8 rounds): own goals and goals let in
  threatened in the relegation fight in the last 8 rounds: own goals
  form       points of the last five matches above 7.5, per 7.5 (momentum beyond the price)
  promoted   new to the league, in its first 10 matches: own goals

The coefficients are fitted on the TUNE seasons (coordinate descent over a grid, minimising the ranked probability
score of 1X2 plus the log loss of Over/Under 2.5) and judged on the TEST seasons, never seen while fitting. A variable
is kept only if the test seasons confirm it (a lower score than without it); the others are reported and set to 0.

    study(matches, tune=(...), test=(...)) -> {"coefficients": {...}, "kept": [...], "table": [...], ...}
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from engine.domains.everyday.football import backtest, market, metrics, scores
from engine.domains.everyday.football.features import Archive, derby
from engine.domains.everyday.football.matches import Match

NAMES = ("model", "rest", "derby_goals", "derby_home", "dead_for", "dead_against", "threatened", "form", "promoted")
GRID = (-0.3, -0.2, -0.15, -0.1, -0.07, -0.05, -0.03, -0.015, 0.0, 0.015, 0.03, 0.05, 0.07, 0.1, 0.15, 0.2, 0.3)
MODEL_GRID = (0.0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5)


@dataclass
class Row:
    match: Match
    lam: float                               # the market's expected goals
    mu: float
    rho: float
    home: dict                               # variable -> value for the home team's goals
    away: dict


def _values(archive: Archive, m: Match, model_lam: float, model_mu: float, lam: float, mu: float) -> tuple[dict, dict]:
    h, a = archive.state(m.home, m), archive.state(m.away, m)
    rest = 0.0
    if h.rest_days is not None and a.rest_days is not None:
        rest = max(-4.0, min(4.0, float(h.rest_days - a.rest_days)))
    is_derby = 1.0 if derby(m.home, m.away) else 0.0

    def form(state):
        return 0.0 if state.form_points is None else (state.form_points - 7.5) / 7.5

    home = {"model": math.log(model_lam / lam), "rest": rest, "derby_goals": is_derby, "derby_home": is_derby,
            "dead_for": float(h.dead), "dead_against": float(a.dead), "threatened": float(h.threatened and h.left <= 8),
            "form": form(h), "promoted": float(h.promoted and h.played < 10)}
    away = {"model": math.log(model_mu / mu), "rest": -rest, "derby_goals": is_derby, "derby_home": 0.0,
            "dead_for": float(a.dead), "dead_against": float(h.dead), "threatened": float(a.threatened and a.left <= 8),
            "form": form(a), "promoted": float(a.promoted and a.played < 10)}
    return home, away


def rows(matches: list[Match], seasons: tuple[str, ...], leagues: tuple[str, ...], **options) -> list[Row]:
    """Every match of these seasons with prices before the kick-off: the market base and the variables."""
    archive = Archive(matches)
    report = backtest.run(matches, seasons, leagues, **options)
    out = []
    for f in report.forecasts:
        m = f.match
        if not (m.odds and m.odds.valid()):
            continue
        p_home, _, p_away = market.implied([m.odds.home, m.odds.draw, m.odds.away])
        over = market.implied([m.over25, m.under25])[0] if m.over25 and m.under25 else None
        rho = -0.05
        lam, mu = scores.goals_from_market(p_home, p_away, over, rho)
        home, away = _values(archive, m, f.lam, f.mu, lam, mu)
        out.append(Row(m, lam, mu, rho, home, away))
    return out


def apply(row: Row, coefficients: dict) -> tuple[float, float]:
    lam = row.lam * math.exp(sum(coefficients.get(k, 0.0) * v for k, v in row.home.items()))
    mu = row.mu * math.exp(sum(coefficients.get(k, 0.0) * v for k, v in row.away.items()))
    return lam, mu


def score(data: list[Row], coefficients: dict) -> float:
    """Mean RPS of 1X2 + mean log loss of Over/Under 2.5 (lower is better)."""
    total = 0.0
    for row in data:
        lam, mu = apply(row, coefficients)
        out = scores.markets(lam, mu, row.rho)
        goals = row.match.home_goals + row.match.away_goals
        total += metrics.rps([out["1"], out["X"], out["2"]], row.match.result)
        total += metrics.binary_log_loss(out["over_2.5"], goals > 2.5)
    return total / max(1, len(data))


def fit(data: list[Row], names: tuple[str, ...] = NAMES, rounds: int = 2) -> dict:
    coefficients = {k: 0.0 for k in names}
    best = score(data, coefficients)
    for _ in range(rounds):
        for name in names:
            if not any(r.home.get(name) or r.away.get(name) for r in data):
                continue
            for value in MODEL_GRID if name == "model" else GRID:
                trial = {**coefficients, name: value}
                result = score(data, trial)
                if result < best - 1e-7:
                    best, coefficients = result, trial
    return coefficients


def study(matches: list[Match], tune: tuple[str, ...], test: tuple[str, ...], leagues: tuple[str, ...] = ("I1", "I2"),
          **options) -> dict:
    tune_rows, test_rows = rows(matches, tune, leagues, **options), rows(matches, test, leagues, **options)
    fitted = fit(tune_rows)
    base_test = score(test_rows, {})
    table, kept = [], {}
    for name in NAMES:
        alone = {name: fitted[name]}
        without = {k: v for k, v in fitted.items() if k != name}
        gain_alone = base_test - score(test_rows, alone)
        gain_in_all = score(test_rows, without) - score(test_rows, fitted)
        confirmed = fitted[name] != 0.0 and gain_alone > 0 and gain_in_all > 0
        if confirmed:
            kept[name] = fitted[name]
        table.append({"variable": name, "coefficient": fitted[name], "test_gain_alone": gain_alone,
                      "test_gain_in_all": gain_in_all, "kept": confirmed})
    return {"tune": list(tune), "test": list(test), "leagues": list(leagues), "tune_matches": len(tune_rows),
            "test_matches": len(test_rows), "market_score_test": base_test,
            "all_score_test": score(test_rows, fitted), "kept_score_test": score(test_rows, kept),
            "coefficients": kept, "fitted": fitted, "table": table}


__all__ = ["NAMES", "apply", "fit", "rows", "score", "study"]
