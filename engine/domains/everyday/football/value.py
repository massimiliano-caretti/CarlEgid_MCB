"""
Value: is a price a gift? Not "who wins" but "does this book pay more than the outcome is worth".

  fair(match, coefficients)  the fair probabilities of 1, X, 2, Over 2.5, Under 2.5: the sharpest book's prices
                             before the kick-off (Pinnacle; else the market average) without their margin (Shin), as
                             expected goals, moved by the variables the backtest confirmed (beyond_market.py)
  edges(fair, prices)        for each outcome: the price offered, the fair price, the edge = p * price - 1 (+0.05 =
                             the price pays 5% more than the outcome is worth on average)
  backtest(rows, book, ...)  the strategy "take every outcome whose edge passes the threshold" replayed on matches
                             already played, one unit each (a MEASURE of the strategy, never a stake advice): bets,
                             hit rate, return on investment with its 95% bootstrap interval

An edge is an estimate with an error: small edges are mostly noise, and the books limit who wins; the report says so.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from engine.domains.everyday.football import market, scores
from engine.domains.everyday.football.beyond_market import Row, apply

OUTCOMES = ("1", "X", "2", "over_2.5", "under_2.5")
SHARP_BOOKS = ("pinnacle", "average")


def fair_from(prices: dict, rho: float = -0.05) -> tuple[float, float] | None:
    """The expected goals of a book's prices (1X2 and, when given, Over/Under 2.5) without the margin."""
    if not all(prices.get(k) for k in ("1", "X", "2")):
        return None
    p_home, _, p_away = market.implied([prices["1"], prices["X"], prices["2"]])
    over = None
    if prices.get("over_2.5") and prices.get("under_2.5"):
        over = market.implied([prices["over_2.5"], prices["under_2.5"]])[0]
    return scores.goals_from_market(p_home, p_away, over, rho)


def probabilities(lam: float, mu: float, rho: float = -0.05) -> dict[str, float]:
    out = scores.markets(lam, mu, rho)
    return {k: out[k] for k in OUTCOMES}


def edges(fair: dict[str, float], prices: dict) -> list[dict]:
    found = []
    for outcome in OUTCOMES:
        price = prices.get(outcome)
        if price and outcome in fair:
            found.append({"outcome": outcome, "price": price, "fair_price": market.fair_odds(fair[outcome]),
                          "probability": fair[outcome], "edge": market.edge(fair[outcome], price)})
    return found


@dataclass
class Bet:
    outcome: str
    price: float
    edge: float
    won: bool

    @property
    def profit(self) -> float:
        return self.price - 1.0 if self.won else -1.0


def happened(row: Row, outcome: str) -> bool:
    m = row.match
    goals = m.home_goals + m.away_goals
    return {"1": m.result == 0, "X": m.result == 1, "2": m.result == 2, "over_2.5": goals > 2.5,
            "under_2.5": goals < 2.5}[outcome]


def sharp_row(row: Row) -> Row | None:
    """The same match with its base taken from the sharpest book (Pinnacle), else the average."""
    for book in SHARP_BOOKS:
        base = fair_from(row.match.books.get(book, {}), row.rho)
        if base:
            return Row(row.match, base[0], base[1], row.rho, row.home, row.away)
    return None


def backtest(rows: list[Row], book: str = "best", threshold: float = 0.02, coefficients: dict | None = None,
             outcomes: tuple[str, ...] = OUTCOMES, max_price: float = 10.0) -> dict:
    bets: list[Bet] = []
    for row in rows:
        prices = row.match.books.get(book)
        base = sharp_row(row)
        if not prices or base is None:
            continue
        lam, mu = apply(base, coefficients or {})
        fair = probabilities(lam, mu, row.rho)
        for item in edges(fair, prices):
            if item["outcome"] in outcomes and item["edge"] > threshold and item["price"] <= max_price:
                bets.append(Bet(item["outcome"], item["price"], item["edge"], happened(row, item["outcome"])))
    return summary(bets)


def summary(bets: list[Bet], samples: int = 2000, seed: int = 7) -> dict:
    if not bets:
        return {"bets": 0}
    profits = [b.profit for b in bets]
    roi = sum(profits) / len(profits)
    rng = random.Random(seed)
    boot = sorted(sum(rng.choice(profits) for _ in profits) / len(profits) for _ in range(samples))
    return {"bets": len(bets), "hit_rate": sum(b.won for b in bets) / len(bets),
            "mean_price": sum(b.price for b in bets) / len(bets), "mean_edge": sum(b.edge for b in bets) / len(bets),
            "roi": roi, "roi_low": boot[int(0.025 * samples)], "roi_high": boot[int(0.975 * samples)]}


__all__ = ["OUTCOMES", "backtest", "edges", "fair_from", "probabilities", "sharp_row", "summary"]
