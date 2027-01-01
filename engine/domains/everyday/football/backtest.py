"""
Walk-forward evaluation: the seasons asked are replayed week by week; before each week the model is fitted on the
matches played before it (never one of that week or later) and every match of the week is predicted. Scored with the
ranked probability score, the log loss and the Brier score of 1X2, and the log loss of Over/Under 2.5, next to the
bookmakers' prices before the match and at the close (margin removed by Shin's method).

    run(matches, seasons=("2324", "2425", "2526"), leagues=("I1",), **model options) -> Report
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable

from engine.domains.everyday.football import market, metrics, model, scores
from engine.domains.everyday.football.matches import Match


@dataclass
class Forecast:
    match: Match
    model: list[float]                        # 1X2
    over25: float
    lam: float
    mu: float


@dataclass
class Report:
    forecasts: list[Forecast] = field(default_factory=list)

    def score(self, pick: Callable[[Forecast], list[float] | None]) -> dict:
        rows = [(pick(f), f.match.result) for f in self.forecasts]
        rows = [(p, r) for p, r in rows if p is not None]
        if not rows:
            return {"matches": 0}
        n = len(rows)
        return {"matches": n, "rps": sum(metrics.rps(p, r) for p, r in rows) / n,
                "log_loss": sum(metrics.log_loss(p, r) for p, r in rows) / n,
                "brier": sum(metrics.brier(p, r) for p, r in rows) / n}

    def over_under(self, pick: Callable[[Forecast], float | None]) -> dict:
        rows = [(pick(f), f.match.home_goals + f.match.away_goals > 2.5) for f in self.forecasts]
        rows = [(p, h) for p, h in rows if p is not None]
        if not rows:
            return {"matches": 0}
        return {"matches": len(rows), "log_loss": sum(metrics.binary_log_loss(p, h) for p, h in rows) / len(rows)}


def market_1x2(f: Forecast, closing: bool = False) -> list[float] | None:
    odds = f.match.closing if closing else f.match.odds
    return market.implied([odds.home, odds.draw, odds.away]) if odds and odds.valid() else None


def market_over(f: Forecast) -> float | None:
    m = f.match
    if m.over25 and m.under25:
        return market.implied([m.over25, m.under25], "shin")[0]
    return None


def run(matches: list[Match], seasons: tuple[str, ...] = ("2324", "2425", "2526"), leagues: tuple[str, ...] = ("I1",),
        adjust: Callable[[Match, float, float], tuple[float, float]] | None = None, **options) -> Report:
    report = Report()
    weeks: dict = defaultdict(list)
    for m in matches:
        if m.season in seasons and m.league in leagues:
            weeks[m.day - timedelta(days=m.day.weekday())].append(m)
    for monday in sorted(weeks):
        ratings = model.fit(matches, monday, **options)
        for m in weeks[monday]:
            lam, mu = ratings.expected_goals(m.home, m.away, m.league)
            if adjust is not None:
                lam, mu = adjust(m, lam, mu)
            out = scores.markets(lam, mu, ratings.rho)
            report.forecasts.append(Forecast(m, [out["1"], out["X"], out["2"]], out["over_2.5"], lam, mu))
    return report


__all__ = ["Forecast", "Report", "market_1x2", "market_over", "run"]
