"""
The goal model. Each team has an attack and a defence strength; the goals a team scores in a match are Poisson with

    log(lambda_home) = base + home_advantage[league] + attack[home] - defence[away]
    log(lambda_away) = base +                         attack[away] - defence[home]

(Maher 1982; Dixon & Coles 1997). The fit maximises the Poisson likelihood with every past match weighted by
exp(-decay * days ago) (Dixon & Coles' time weighting: recent form counts more) and a small ridge penalty on the
strengths (a team with few matches stays near the average). Serie A and Serie B are fitted TOGETHER: the teams moving
between the two leagues tie their scales, so a promoted team starts with the strength it showed one level down.
Newton's method (iteratively reweighted least squares) solves it exactly in a few steps, with numpy only.

Optionally the target is a blend of goals and shots on target scaled to goals (shots carry the same information with
less noise); `shots_weight` = 0 is goals only. The share is chosen by the backtest, not by taste.

Dixon-Coles' rho then corrects the four low scores (0-0, 1-0, 0-1, 1-1), which independent Poissons get slightly
wrong; it is fitted on the same weighted matches by a one-dimensional search.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from engine.domains.everyday.football import LEAGUES, FootballError
from engine.domains.everyday.football.matches import Match

DECAY_PER_DAY = 0.0019            # half-life ~1 year (Dixon & Coles' xi); chosen again by the backtest
RIDGE = 2.0                       # penalty on the strengths (in units of matches' weight)
WINDOW_DAYS = 3 * 365             # older matches weigh < exp(-2) at the default decay: left out (speed)
MAX_ITERATIONS = 25
RHO_GRID = np.linspace(-0.25, 0.15, 81)


@dataclass
class Ratings:
    as_of: date
    base: float
    home: dict[str, float]                       # league -> home advantage (log scale)
    attack: dict[str, float]
    defence: dict[str, float]
    league_of: dict[str, str]                    # the league of each team's latest match
    rho: float = 0.0
    matches: int = 0
    weight_of: dict[str, float] = field(default_factory=dict)   # the weighted matches behind each team

    def known(self, team: str) -> bool:
        return team in self.attack

    def strengths(self, team: str, league: str) -> tuple[float, float, bool]:
        """(attack, defence, known): a team with no match in the archive gets the weakest quarter of its league."""
        if team in self.attack:
            return self.attack[team], self.defence[team], True
        peers = sorted((self.attack[t] + self.defence[t], t) for t, lg in self.league_of.items() if lg == league)
        weak = [t for _, t in peers[: max(1, len(peers) // 4)]]
        if not weak:
            return 0.0, 0.0, False
        return (float(np.mean([self.attack[t] for t in weak])), float(np.mean([self.defence[t] for t in weak])), False)

    def expected_goals(self, home: str, away: str, league: str, neutral: bool = False) -> tuple[float, float]:
        attack_h, defence_h, _ = self.strengths(home, league)
        attack_a, defence_a, _ = self.strengths(away, league)
        advantage = 0.0 if neutral else self.home.get(league, 0.0)
        return (math.exp(self.base + advantage + attack_h - defence_a), math.exp(self.base + attack_a - defence_h))


def _targets(train: list[Match], shots_weight: float) -> tuple[np.ndarray, np.ndarray]:
    goals_h = np.array([m.home_goals for m in train], float)
    goals_a = np.array([m.away_goals for m in train], float)
    if shots_weight <= 0:
        return goals_h, goals_a
    with_shots = [m for m in train if m.home_shots_on is not None and m.away_shots_on is not None]
    shots = sum(m.home_shots_on + m.away_shots_on for m in with_shots)
    if not with_shots or shots <= 0:
        return goals_h, goals_a
    per_shot = sum(m.home_goals + m.away_goals for m in with_shots) / shots       # goals per shot on target
    shots_h = np.array([m.home_shots_on * per_shot if m.home_shots_on is not None else m.home_goals for m in train])
    shots_a = np.array([m.away_shots_on * per_shot if m.away_shots_on is not None else m.away_goals for m in train])
    return ((1 - shots_weight) * goals_h + shots_weight * shots_h, (1 - shots_weight) * goals_a + shots_weight * shots_a)


def tau(x: np.ndarray, y: np.ndarray, lam: np.ndarray, mu: np.ndarray, rho: float) -> np.ndarray:
    """Dixon-Coles' correction of the low scores (1 elsewhere)."""
    out = np.ones_like(lam)
    out = np.where((x == 0) & (y == 0), 1 - lam * mu * rho, out)
    out = np.where((x == 0) & (y == 1), 1 + lam * rho, out)
    out = np.where((x == 1) & (y == 0), 1 + mu * rho, out)
    out = np.where((x == 1) & (y == 1), 1 - rho, out)
    return out


def fit(matches: list[Match], as_of: date, decay: float = DECAY_PER_DAY, ridge: float = RIDGE,
        shots_weight: float = 0.0, window_days: int = WINDOW_DAYS) -> Ratings:
    """The ratings from every match played before `as_of` (never on or after it)."""
    train = [m for m in matches if m.day < as_of and (as_of - m.day).days <= window_days]
    if len(train) < 50:
        raise FootballError(f"only {len(train)} matches before {as_of}: too few to rate the teams")
    names = sorted({name for m in train for name in (m.home, m.away)})
    index = {name: i for i, name in enumerate(names)}
    leagues = sorted(LEAGUES)
    n_teams, n_leagues = len(names), len(leagues)
    size = 1 + n_leagues + 2 * n_teams                              # base, home per league, attack, defence
    rows = 2 * len(train)
    X = np.zeros((rows, size))
    X[:, 0] = 1.0
    for k, m in enumerate(train):
        h, a = index[m.home], index[m.away]
        X[2 * k, 1 + leagues.index(m.league)] = 1.0
        X[2 * k, 1 + n_leagues + h] = 1.0
        X[2 * k, 1 + n_leagues + n_teams + a] = -1.0
        X[2 * k + 1, 1 + n_leagues + a] = 1.0
        X[2 * k + 1, 1 + n_leagues + n_teams + h] = -1.0
    target_h, target_a = _targets(train, shots_weight)
    y = np.empty(rows)
    y[0::2], y[1::2] = target_h, target_a
    ages = np.array([(as_of - m.day).days for m in train], float)
    w = np.repeat(np.exp(-decay * ages), 2)
    penalty = np.full(size, 1e-6)                                   # a league without matches stays at 0
    penalty[0] = 0.0
    penalty[1 + n_leagues:] = ridge
    theta = np.zeros(size)
    theta[0] = math.log(max(float(np.average(y, weights=w)), 0.1))
    for _ in range(MAX_ITERATIONS):
        mu = np.exp(np.clip(X @ theta, -10, 5))
        gradient = X.T @ (w * (y - mu)) - penalty * theta
        hessian = (X * (w * mu)[:, None]).T @ X + np.diag(penalty)
        step = np.linalg.solve(hessian, gradient)
        theta += step
        if float(np.max(np.abs(step))) < 1e-7:
            break
    attack = {name: float(theta[1 + n_leagues + i]) for name, i in index.items()}
    defence = {name: float(theta[1 + n_leagues + n_teams + i]) for name, i in index.items()}
    league_of = {}
    weight_of: dict[str, float] = {}
    for m, weight in zip(train, w[0::2]):
        league_of[m.home] = league_of[m.away] = m.league
        weight_of[m.home] = weight_of.get(m.home, 0.0) + float(weight)
        weight_of[m.away] = weight_of.get(m.away, 0.0) + float(weight)
    ratings = Ratings(as_of, float(theta[0]), {lg: float(theta[1 + i]) for i, lg in enumerate(leagues)}, attack,
                      defence, league_of, 0.0, len(train), weight_of)
    ratings.rho = _fit_rho(train, ratings, w[0::2])
    return ratings


def _fit_rho(train: list[Match], ratings: Ratings, weights: np.ndarray) -> float:
    pairs = [ratings.expected_goals(m.home, m.away, m.league) for m in train]
    lam = np.array([p[0] for p in pairs])
    mu = np.array([p[1] for p in pairs])
    x = np.array([m.home_goals for m in train])
    y = np.array([m.away_goals for m in train])
    low = (x <= 1) & (y <= 1)
    best, best_value = 0.0, -math.inf
    for rho in RHO_GRID:
        t = tau(x[low], y[low], lam[low], mu[low], float(rho))
        if np.any(t <= 0):
            continue
        value = float(np.sum(weights[low] * np.log(t)))
        if value > best_value:
            best, best_value = float(rho), value
    return best


__all__ = ["DECAY_PER_DAY", "RIDGE", "Ratings", "fit", "tau"]
