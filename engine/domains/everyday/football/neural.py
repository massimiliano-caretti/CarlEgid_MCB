"""
The residual Poisson network, OFF until the backtest says it beats the current method (the owner, 2026-11-08: "la
rete" kept, switched on by itself only when it wins).

    log(lambda_side) = log(market lambda_side) + f(x_side)

f is a small multilayer perceptron (tanh hidden layer, numpy only) whose output layer starts at zero: before any
training the network IS the market, and an input that helps nothing ends with a near-zero weight. x_side: the market's
log expected goals, home or away, and the variables of beyond_market.NAMES for that side. Trained on the Poisson
likelihood of the goals (Adam, L2 on the weights), stopped early on the "choose" seasons; its size and penalty are
chosen there too, and the study (study.py) compares it ONCE with the current method on the judged seasons.

  train(fit_rows, choose_rows) -> Network     to_dict / from_dict     correction(network, row) -> (home x, away x)
Measured 2026-11-08 (2024-26 judged): 0.88653 (the market alone 0.88660) against 0.88603 of the current
method: OFF.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from engine.domains.everyday.football.beyond_market import NAMES, Row

SIZES = (4, 8, 16, 32)
PENALTIES = (1e-2, 1e-3)
PATIENCE = 25
MAX_EPOCHS = 400
BATCH = 512


def features(row: Row, side: int) -> list[float]:
    values, lam = (row.home, row.lam) if side == 0 else (row.away, row.mu)
    return [math.log(lam), float(side == 0)] + [float(values.get(name, 0.0)) for name in NAMES]


def _data(rows: list[Row]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    X = np.array([features(r, s) for r in rows for s in (0, 1)], float)
    base = X[:, 0].copy()
    goals = np.array([(r.match.home_goals if s == 0 else r.match.away_goals) for r in rows for s in (0, 1)], float)
    return X, base, goals


@dataclass
class Network:
    mean: np.ndarray
    scale: np.ndarray
    W1: np.ndarray
    b1: np.ndarray
    W2: np.ndarray
    b2: float

    def output(self, X: np.ndarray) -> np.ndarray:
        hidden = np.tanh(((X - self.mean) / self.scale) @ self.W1 + self.b1)
        return hidden @ self.W2 + self.b2

    def to_dict(self) -> dict:
        return {"mean": self.mean.tolist(), "scale": self.scale.tolist(), "W1": self.W1.tolist(),
                "b1": self.b1.tolist(), "W2": self.W2.tolist(), "b2": float(self.b2), "inputs": list(NAMES)}

    @classmethod
    def from_dict(cls, data: dict) -> "Network | None":
        if list(data.get("inputs") or []) != list(NAMES):
            return None                                   # trained on other variables: not usable
        return cls(np.array(data["mean"]), np.array(data["scale"]), np.array(data["W1"]), np.array(data["b1"]),
                   np.array(data["W2"]), float(data["b2"]))


def _loss(net: Network, X, base, goals) -> float:
    eta = base + net.output(X)
    return float(np.mean(np.exp(eta) - goals * eta))


def _fit(X, base, goals, Xv, bv, gv, hidden: int, penalty: float, seed: int = 0) -> tuple[Network, float]:
    rng = np.random.default_rng(seed)
    mean, scale = X.mean(0), X.std(0) + 1e-9
    net = Network(mean, scale, rng.normal(0, 0.3 / math.sqrt(X.shape[1]), (X.shape[1], hidden)), np.zeros(hidden),
                  np.zeros(hidden), 0.0)
    params = ["W1", "b1", "W2"]
    m = {p: np.zeros_like(getattr(net, p)) for p in params}
    v = {p: np.zeros_like(getattr(net, p)) for p in params}
    Z = (X - mean) / scale
    best, best_state, waited, step = math.inf, None, 0, 0
    for _ in range(MAX_EPOCHS):
        order = rng.permutation(len(goals))
        for start in range(0, len(goals), BATCH):
            part = order[start:start + BATCH]
            hidden_out = np.tanh(Z[part] @ net.W1 + net.b1)
            eta = base[part] + hidden_out @ net.W2 + net.b2
            g = (np.exp(eta) - goals[part]) / len(part)
            back = np.outer(g, net.W2) * (1 - hidden_out ** 2)
            grads = {"W2": hidden_out.T @ g, "W1": Z[part].T @ back, "b1": back.sum(0)}
            step += 1
            for p in params:
                grad = grads[p] + penalty * getattr(net, p)
                m[p] = 0.9 * m[p] + 0.1 * grad
                v[p] = 0.999 * v[p] + 0.001 * grad * grad
                setattr(net, p, getattr(net, p) - 3e-3 * (m[p] / (1 - 0.9 ** step)) /
                        (np.sqrt(v[p] / (1 - 0.999 ** step)) + 1e-8))
        loss = _loss(net, Xv, bv, gv)
        if loss < best - 1e-6:
            best, best_state, waited = loss, (net.W1.copy(), net.b1.copy(), net.W2.copy()), 0
        else:
            waited += 1
            if waited >= PATIENCE:
                break
    net.W1, net.b1, net.W2 = best_state
    return net, best


def train(fit_rows: list[Row], choose_rows: list[Row]) -> tuple[Network, dict]:
    """The best network on the choose seasons (its size and penalty chosen there too)."""
    X, base, goals = _data(fit_rows)
    Xv, bv, gv = _data(choose_rows)
    best = None
    for hidden in SIZES:
        for penalty in PENALTIES:
            net, _ = _fit(X, base, goals, Xv, bv, gv, hidden, penalty)
            value = score(choose_rows, net)
            if best is None or value < best[0]:
                best = (value, net, {"hidden": hidden, "penalty": penalty, "choose_score": value})
    return best[1], best[2]


def score(rows: list[Row], net: Network) -> float:
    """The study's score (RPS of 1X2 + log loss of Over/Under 2.5) with the network's expected goals."""
    from engine.domains.everyday.football import metrics, scores

    total = 0.0
    for row in rows:
        home, away = correction(net, row)
        out = scores.markets(row.lam * home, row.mu * away, row.rho)
        total += metrics.rps([out["1"], out["X"], out["2"]], row.match.result)
        total += metrics.binary_log_loss(out["over_2.5"], row.match.home_goals + row.match.away_goals > 2.5)
    return total / max(1, len(rows))


def correction(net: Network, row: Row) -> tuple[float, float]:
    out = net.output(np.array([features(row, 0), features(row, 1)], float))
    return math.exp(float(out[0])), math.exp(float(out[1]))


__all__ = ["Network", "correction", "features", "score", "train"]
