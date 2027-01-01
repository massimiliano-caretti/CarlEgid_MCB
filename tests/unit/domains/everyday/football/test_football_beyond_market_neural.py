"""
L5.3c - what the variables add beyond the market (engine/domains/everyday/football/beyond_market.py) and the residual
Poisson network (neural.py), on synthetic seasons and rows (no download, numpy only):

  - rows: only matches with valid prices, the market base, rest / derby / form / promoted variables per side;
  - apply / score / fit: a coefficient moves the expected goals, fit finds a variable that really matters and skips
    one that is always zero; study keeps only what the test seasons confirm;
  - the network: features, Adam training learning a systematic bias of the market, early stopping, the choice of size
    and penalty, the score against the flat (market) network, to_dict / from_dict.
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

import numpy as np
import pytest

from engine.domains.everyday.football import beyond_market, neural
from engine.domains.everyday.football.matches import Match, Odds, load
from tests.unit.domains.everyday.football.test_football_engine import folder  # noqa: F401  (fixture)


def _poisson(rng: random.Random, lam: float) -> int:
    k, p, limit = 0, 1.0, math.exp(-lam)
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def synthetic_rows(n: int, factor: float, seed: int, variable: str = "", effect: float = 0.0) -> list[beyond_market.Row]:
    """Rows whose real goals are Poisson(market * factor), times exp(effect) when `variable` is 1 for that side."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        lam, mu = rng.uniform(0.8, 2.2), rng.uniform(0.6, 1.8)
        home = {name: 0.0 for name in beyond_market.NAMES}
        away = dict(home)
        flag = float(i % 2) if variable else 0.0
        if variable:
            home[variable] = flag
        goals_h = _poisson(rng, lam * factor * math.exp(effect * flag))
        goals_a = _poisson(rng, mu * factor)
        match = Match("I1", "2425", date(2025, 1, 1) + timedelta(days=i), f"H{i}", f"A{i}", goals_h, goals_a)
        out.append(beyond_market.Row(match, lam, mu, -0.05, home, away))
    return out


# --------------------------------------------------------------------------- #
# beyond_market
# --------------------------------------------------------------------------- #

def test_rows_from_the_archive(folder):  # noqa: F811
    matches = load(folder)
    found = beyond_market.rows(matches, ("2425",), ("I1",), ridge=0.5)
    season = [m for m in matches if m.season == "2425"]
    assert len(found) == len(season) == 30                                # every match has valid prices
    for row in found:
        assert row.lam > 0 and row.mu > 0 and row.rho == -0.05
        assert set(row.home) == set(row.away) == set(beyond_market.NAMES)
        assert row.home["rest"] == -row.away["rest"] and -4 <= row.home["rest"] <= 4
        assert row.away["derby_home"] == 0.0
    derbies = [r for r in found if {r.match.home, r.match.away} in ({"Inter", "Milan"}, {"Roma", "Lazio"})]
    assert derbies and all(r.home["derby_goals"] == r.home["derby_home"] == 1.0 for r in derbies)
    assert any(r.home["form"] != 0.0 for r in found)                      # five matches played: form known


def test_rows_skip_matches_without_valid_prices(folder):  # noqa: F811
    matches = load(folder)
    priced = [m for m in matches if m.season == "2425"]
    target = priced[5]
    broken = Match(target.league, target.season, target.day, target.home, target.away, target.home_goals,
                   target.away_goals, odds=Odds(1.0, 3.0, 4.0), over25=None, under25=None)
    unpriced = Match(target.league, target.season, target.day, target.home, target.away, 1, 1)
    others = [m for m in matches if m is not target]
    assert len(beyond_market.rows([*others, broken], ("2425",), ("I1",))) == 29
    assert len(beyond_market.rows([*others, unpriced], ("2425",), ("I1",))) == 29
    no_over = Match(target.league, target.season, target.day, target.home, target.away, 1, 0, odds=target.odds)
    assert len(beyond_market.rows([*others, no_over], ("2425",), ("I1",))) == 30   # 1X2 alone is enough


def test_apply_and_score():
    row = synthetic_rows(1, 1.0, 1)[0]
    row.home["rest"], row.away["rest"] = 2.0, -2.0
    lam, mu = beyond_market.apply(row, {"rest": 0.1})
    assert lam == pytest.approx(row.lam * math.exp(0.2)) and mu == pytest.approx(row.mu * math.exp(-0.2))
    assert beyond_market.apply(row, {}) == (row.lam, row.mu)
    data = synthetic_rows(50, 1.0, 2)
    base = beyond_market.score(data, {})
    assert 0 < base < 2 and beyond_market.score([], {}) == 0.0


def test_fit_finds_a_real_effect_and_skips_absent_variables():
    data = synthetic_rows(300, 1.0, 3, variable="dead_for", effect=-0.6)
    coefficients = beyond_market.fit(data, rounds=1)
    assert set(coefficients) == set(beyond_market.NAMES)
    assert coefficients["dead_for"] <= -0.15                                # the real effect is found
    assert coefficients["derby_goals"] == 0.0 and coefficients["model"] == 0.0   # always zero: never tried
    assert beyond_market.score(data, coefficients) < beyond_market.score(data, {})


def test_study_keeps_only_confirmed_variables(folder):  # noqa: F811
    matches = load(folder)
    result = beyond_market.study(matches, tune=("2324",), test=("2425",), leagues=("I1",), ridge=0.5)
    assert result["tune_matches"] == result["test_matches"] == 30
    assert [row["variable"] for row in result["table"]] == list(beyond_market.NAMES)
    assert set(result["coefficients"]) == {row["variable"] for row in result["table"] if row["kept"]}
    assert set(result["fitted"]) == set(beyond_market.NAMES)
    for row in result["table"]:
        if row["kept"]:
            assert row["coefficient"] != 0.0 and row["test_gain_alone"] > 0 and row["test_gain_in_all"] > 0
    assert result["leagues"] == ["I1"] and result["tune"] == ["2324"]


# --------------------------------------------------------------------------- #
# neural
# --------------------------------------------------------------------------- #

def test_network_inputs_must_match():
    row = synthetic_rows(1, 1.0, 9)[0]
    n_in = len(neural.features(row, 0))
    net = neural.Network(np.zeros(n_in), np.ones(n_in), np.zeros((n_in, 2)), np.zeros(2), np.zeros(2), 0.0)
    assert neural.Network.from_dict({**net.to_dict(), "inputs": ["model"]}) is None
    assert neural.Network.from_dict({k: v for k, v in net.to_dict().items() if k != "inputs"}) is None


def test_features_per_side():
    row = synthetic_rows(1, 1.0, 4)[0]
    row.home["form"], row.away["promoted"] = 0.5, 1.0
    home, away = neural.features(row, 0), neural.features(row, 1)
    assert home[:2] == [math.log(row.lam), 1.0] and away[:2] == [math.log(row.mu), 0.0]
    assert len(home) == 2 + len(beyond_market.NAMES)
    assert home[2 + beyond_market.NAMES.index("form")] == 0.5
    assert away[2 + beyond_market.NAMES.index("promoted")] == 1.0


def test_fit_learns_a_biased_market_and_stops_early(monkeypatch):
    monkeypatch.setattr(neural, "PATIENCE", 5)
    fit_rows, choose_rows = synthetic_rows(600, 1.4, 5), synthetic_rows(300, 1.4, 6)
    X, base, goals = neural._data(fit_rows)
    Xv, bv, gv = neural._data(choose_rows)
    assert X.shape == (1200, 2 + len(beyond_market.NAMES)) and np.array_equal(base, X[:, 0])
    net, best = neural._fit(X, base, goals, Xv, bv, gv, hidden=4, penalty=1e-3)
    flat = neural.Network(net.mean, net.scale, np.zeros_like(net.W1), np.zeros(4), np.zeros(4), 0.0)
    assert best == pytest.approx(neural._loss(net, Xv, bv, gv))
    assert best < neural._loss(flat, Xv, bv, gv)
    home, away = neural.correction(net, choose_rows[0])
    assert home > 1.1 and away > 1.1                                       # the market's goals were 40 % short


def test_train_chooses_size_and_penalty(monkeypatch):
    monkeypatch.setattr(neural, "SIZES", (2, 4))
    monkeypatch.setattr(neural, "MAX_EPOCHS", 60)
    fit_rows, choose_rows = synthetic_rows(300, 1.3, 7), synthetic_rows(150, 1.3, 8)
    net, chosen = neural.train(fit_rows, choose_rows)
    assert chosen["hidden"] in (2, 4) and chosen["penalty"] in neural.PENALTIES
    assert chosen["choose_score"] == pytest.approx(neural.score(choose_rows, net))
    n_in = len(neural.features(choose_rows[0], 0))
    market = neural.Network(np.zeros(n_in), np.ones(n_in), np.zeros((n_in, 2)), np.zeros(2), np.zeros(2), 0.0)
    assert neural.score(choose_rows, market) == pytest.approx(beyond_market.score(choose_rows, {}))
    assert chosen["choose_score"] < neural.score(choose_rows, market)
    again = neural.Network.from_dict(net.to_dict())
    assert neural.correction(again, choose_rows[0]) == pytest.approx(neural.correction(net, choose_rows[0]))
    assert neural.score([], net) == 0.0
