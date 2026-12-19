"""
The challengers of the learned chooser (RSN-M3), in the order they must be beaten (training.py selects):

  fixed      today's slot rule: D, the deterministic choice (slot.py's precedence, RSN-2's matcher)
  constant   the best cheap rule: always the one candidate KIND that did best on the training comparisons
  knn        the nearest successful example: the candidate that succeeded on the most similar training structure
             (cosine of the structure values), among this turn's candidates
  logistic   regularized pairwise logistic regression on the contract's features (contract.py): one weight per
             feature, a score is a sparse dot product (microseconds, CPU, no numpy at choice time)
  mlp        one hidden layer of 64 ReLU units on the same features (and the cached request embedding when the
             contract carries one); kept only when it beats all the others on separate validation families

A scoring chooser keeps D unless its best candidate scores at least MARGIN above D (the abstention margin, frozen on
validation): a small winning margin keeps D; a confident silence withdraws only the optional hint. Training (fit_*)
uses numpy; choosing does not need it for the rules and the logistic.
"""

from __future__ import annotations

import math
from typing import Any

from engine.agents.reasoning.ranker.contract import KINDS, SILENCE, Candidate, encode

NAMES = ("fixed", "constant", "knn", "logistic", "mlp")     # the order a challenger must beat the earlier ones
HIDDEN = 64
L2 = 0.01                     # the logistic's ridge, on the mean case-weighted loss
STEPS, RATE = 400, 0.05       # full-batch Adam (deterministic)


def pick(scores: dict[Candidate, float], default: Candidate, margin: float) -> Candidate:
    """The best-scored candidate, or D when it does not beat D by the margin (ties: D, then the sorted order)."""
    best = max(sorted(scores), key=lambda c: (scores[c], c == default))
    if best != default and scores[best] - scores.get(default, -math.inf) < margin:
        return default
    return best


# --------------------------------------------------------------------------- #
# The rules: fixed, constant, nearest example
# --------------------------------------------------------------------------- #

class Fixed:
    name = "fixed"

    def choose(self, structure: dict, candidates: tuple, default: Candidate, embedding: Any = None) -> Candidate:
        return default

    def payload(self) -> dict:
        return {}


class Constant:
    name = "constant"

    def __init__(self, kind: str):
        self.kind = kind if kind in KINDS else ""

    def choose(self, structure: dict, candidates: tuple, default: Candidate, embedding: Any = None) -> Candidate:
        if not self.kind or default.kind == self.kind:
            return default
        return next((c for c in candidates if c.kind == self.kind), default)

    def payload(self) -> dict:
        return {"kind": self.kind}


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    norm = math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


class Nearest:
    name = "knn"

    def __init__(self, examples: list[tuple[dict[str, float], Candidate]]):
        self.examples = examples

    def choose(self, structure: dict, candidates: tuple, default: Candidate, embedding: Any = None) -> Candidate:
        allowed = set(candidates)
        best: tuple[float, bool] | None = None
        chosen = default
        for values, candidate in self.examples:
            if candidate not in allowed:
                continue
            rank = (_cosine(structure, values), candidate == default)
            if best is None or rank > best:
                best, chosen = rank, candidate
        return chosen

    def payload(self) -> dict:
        return {"examples": [{"structure": v, "kind": c.kind, "key": c.key} for v, c in self.examples]}


# --------------------------------------------------------------------------- #
# The scorers: pairwise logistic, small MLP
# --------------------------------------------------------------------------- #

class Logistic:
    name = "logistic"

    def __init__(self, weights: dict[str, float], margin: float = 0.0):
        self.weights, self.margin = weights, margin

    def score(self, structure: dict, candidate: Candidate, default: Candidate) -> float:
        get = self.weights.get
        return sum(get(name, 0.0) * value for name, value in encode(structure, candidate, default).items())

    def choose(self, structure: dict, candidates: tuple, default: Candidate, embedding: Any = None) -> Candidate:
        return pick({c: self.score(structure, c, default) for c in candidates}, default, self.margin)

    def payload(self) -> dict:
        return {"features": list(self.weights), "weights": list(self.weights.values())}


class Mlp:
    name = "mlp"

    def __init__(self, index: dict[str, int], first: Any, bias: Any, second: Any, embedding_dim: int = 0,
                 margin: float = 0.0):
        import numpy as np

        self.index, self.embedding_dim, self.margin = index, embedding_dim, margin
        self.first, self.bias, self.second = (np.asarray(x, dtype=np.float64) for x in (first, bias, second))

    def score(self, structure: dict, candidate: Candidate, default: Candidate, embedding: Any = None) -> float:
        import numpy as np

        hidden = self.bias.copy()
        for name, value in encode(structure, candidate, default).items():
            row = self.index.get(name)
            if row is not None:
                hidden += value * self.first[row]
        if self.embedding_dim:
            hidden += np.asarray(embedding, dtype=np.float64) @ self.first[len(self.index):]
        return float(np.maximum(hidden, 0.0) @ self.second)

    def choose(self, structure: dict, candidates: tuple, default: Candidate, embedding: Any = None) -> Candidate:
        return pick({c: self.score(structure, c, default, embedding) for c in candidates}, default, self.margin)

    def payload(self) -> dict:
        return {"features": list(self.index), "first": self.first.round(8).tolist(),
                "bias": self.bias.round(8).tolist(), "second": self.second.round(8).tolist(),
                "embedding_dim": self.embedding_dim}


# --------------------------------------------------------------------------- #
# Fitting (numpy; offline only)
# --------------------------------------------------------------------------- #

def _adam(gradient, start: Any, steps: int = STEPS, rate: float = RATE) -> Any:
    import numpy as np

    theta, m, v = start.copy(), np.zeros_like(start), np.zeros_like(start)
    for t in range(1, steps + 1):
        g = gradient(theta)
        m = 0.9 * m + 0.1 * g
        v = 0.999 * v + 0.001 * g * g
        theta -= rate * (m / (1 - 0.9 ** t)) / (np.sqrt(v / (1 - 0.999 ** t)) + 1e-8)
    return theta


def vocabulary(pairs: list[tuple[dict, dict, float]]) -> dict[str, int]:
    names = sorted({name for a, b, _w in pairs for name in (*a, *b)})
    return {name: i for i, name in enumerate(names)}


def _dense(features: dict[str, float], index: dict[str, int]) -> Any:
    import numpy as np

    row = np.zeros(len(index))
    for name, value in features.items():
        if name in index:
            row[index[name]] = value
    return row


def fit_logistic(pairs: list[tuple[dict, dict, float]], l2: float = L2) -> Logistic:
    """pairs: (winner's features, loser's features, weight). Minimises the weighted mean of log(1 + exp(-(w.a - w.b)))
    plus l2 / 2 |w|^2 (no bias: it cancels in a pair)."""
    import numpy as np

    index = vocabulary(pairs)
    x = np.array([_dense(a, index) - _dense(b, index) for a, b, _w in pairs])
    weight = np.array([w for _a, _b, w in pairs])
    weight = weight / weight.sum()

    def gradient(theta):
        margin = x @ theta
        return -(x.T @ (weight / (1.0 + np.exp(np.clip(margin, -50, 50))))) + l2 * theta

    theta = _adam(gradient, np.zeros(len(index)))
    return Logistic({name: round(float(theta[i]), 8) for name, i in index.items()})


def fit_mlp(pairs: list[tuple[dict, dict, float]], embeddings: list[tuple[Any, Any]] | None = None,
            seed: int = 0, l2: float = 1e-3) -> Mlp:
    """The same pairs through one hidden layer of HIDDEN ReLU units (embeddings: the pair's two request vectors)."""
    import numpy as np

    index = vocabulary(pairs)
    dim = len(embeddings[0][0]) if embeddings else 0
    xa = np.array([np.concatenate([_dense(a, index), embeddings[i][0] if dim else []]) for i, (a, _b, _w) in
                   enumerate(pairs)])
    xb = np.array([np.concatenate([_dense(b, index), embeddings[i][1] if dim else []]) for i, (_a, b, _w) in
                   enumerate(pairs)])
    weight = np.array([w for _a, _b, w in pairs])
    weight = weight / weight.sum()
    n = xa.shape[1]
    rng = np.random.default_rng(seed)
    shapes = (n * HIDDEN, HIDDEN, HIDDEN)
    start = np.concatenate([rng.normal(0, math.sqrt(2.0 / max(1, n)), shapes[0]), np.zeros(HIDDEN),
                            rng.normal(0, math.sqrt(1.0 / HIDDEN), HIDDEN)])

    def unpack(theta):
        return theta[:shapes[0]].reshape(n, HIDDEN), theta[shapes[0]:shapes[0] + HIDDEN], theta[-HIDDEN:]

    def gradient(theta):
        first, bias, second = unpack(theta)
        ha, hb = xa @ first + bias, xb @ first + bias
        ra, rb = np.maximum(ha, 0), np.maximum(hb, 0)
        coef = -weight / (1.0 + np.exp(np.clip((ra - rb) @ second, -50, 50)))     # d loss / d (f(a) - f(b))
        g_second = (ra - rb).T @ coef
        da, db = np.outer(coef, second) * (ha > 0), -np.outer(coef, second) * (hb > 0)
        g_first = xa.T @ da + xb.T @ db
        g_bias = da.sum(0) + db.sum(0)
        return np.concatenate([g_first.ravel(), g_bias, g_second]) + l2 * theta

    first, bias, second = unpack(_adam(gradient, start))
    return Mlp(index, first, bias, second, dim)


def fit_constant(pairs_by_kind: dict[str, list[bool]]) -> Constant:
    """The kind with the best mean outcome on the training comparisons (ties: silence last, the cheapest to keep D)."""
    rates = {k: sum(v) / len(v) for k, v in pairs_by_kind.items() if v}
    if not rates:
        return Constant("")
    return Constant(max(sorted(rates), key=lambda k: (rates[k], k != SILENCE)))


def from_payload(name: str, data: dict, margin: float = 0.0):
    """A chooser from its saved form (weights.py checked the digest and the numbers)."""
    if name == "fixed":
        return Fixed()
    if name == "constant":
        return Constant(str(data.get("kind") or ""))
    if name == "knn":
        return Nearest([({str(k): float(v) for k, v in e["structure"].items()}, Candidate(e["kind"], e["key"]))
                        for e in data["examples"]])
    if name == "logistic":
        if len(data["features"]) != len(data["weights"]):
            raise ValueError("logistic: features and weights differ in length")
        return Logistic(dict(zip(data["features"], map(float, data["weights"]))), margin)
    if name == "mlp":
        index = {str(f): i for i, f in enumerate(data["features"])}
        dim = int(data.get("embedding_dim") or 0)
        if len(data["first"]) != len(index) + dim or len(data["second"]) != len(data["bias"]):
            raise ValueError("mlp: the layers do not match the features")
        return Mlp(index, data["first"], data["bias"], data["second"], dim, margin)
    raise ValueError(f"unknown chooser {name!r}")
