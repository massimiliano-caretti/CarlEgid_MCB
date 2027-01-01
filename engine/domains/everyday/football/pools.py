"""
Totocalcio since January 2022 (ADM regulation of 15 September 2021): the coupon has 8 compulsory events (panel 1) and
7-12 optional ones (panel 2), one sign each (1, X, 2) on the 90-minute result. Each FORMULA plays the first compulsory
events and optional events the player CHOOSES (Il 13 = all 8 + 5 chosen), and pays only when every played event is
right (one prize category: 12 of 13 pays nothing). EUR 1 a column; integral systems (doubles, triples) only for F11
and Il 13, up to 2,048 / 8,192 columns. An integral system covers 1, 2 or 3 signs per event and costs the product of
those numbers in columns (2 doubles and 1 triple = 12 columns).

  FORMULAS                   formula -> (compulsory events played: the first N of panel 1, optional events chosen)
  choose(fixed, optional, formula, budget)
                             the whole play: which optional events (the most predictable ones: with independent events
                             and a single column, the k with the highest best-sign probability is exactly optimal;
                             with a system every choice is tried when they are few) and the system on them

  distribution(covered)      the exact probability of 0..N matches right for a system that covers, in match i, a share
                             s_i of the probability (the matches are independent): P(N), P(N-1), ...
  optimise(probabilities, budget, target)
                             where to put the doubles and the triples within `budget` columns: for every number of
                             doubles and triples that fits, the best matches by dynamic programming on the logs
                             (exact for target "top": P(all right)), then a swap search for "top_or_one" (P(N) +
                             P(N-1), the "13 or 14" of a 14-match coupon), returning the best system found
  co_winners(...)            with the public's share of play per sign: how many other columns would share a prize
                             when this system wins (the value of a pari-mutuel game: being right where few are)
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

SIGNS = ("1", "X", "2")
FORMULAS = {"F3": (2, 1), "F5": (3, 2), "F7": (4, 3), "F9": (6, 3), "F11": (7, 4), "13": (8, 5)}
MAX_COLUMNS = {"F11": 2048, "13": 8192}
COLUMN_EUR = 1.0


@dataclass
class System:
    signs: list[str]                    # per match the signs covered, e.g. "1", "1X", "1X2"
    covered: list[float]                # the probability covered per match
    columns: int
    probability_all: float              # every match right
    probability_one_off: float          # exactly one wrong
    distribution: list[float]           # P(k right), k = 0..N

    @property
    def doubles(self) -> int:
        return sum(1 for s in self.signs if len(s) == 2)

    @property
    def triples(self) -> int:
        return sum(1 for s in self.signs if len(s) == 3)


def distribution(covered: list[float]) -> list[float]:
    """P(exactly k matches right), k = 0..N, for independent matches each right with probability covered[i]."""
    out = [1.0]
    for s in covered:
        nxt = [0.0] * (len(out) + 1)
        for k, p in enumerate(out):
            nxt[k] += p * (1.0 - s)
            nxt[k + 1] += p * s
        out = nxt
    return out


def _ranked(p: list[float]) -> list[int]:
    return sorted(range(3), key=lambda i: -p[i])


def _cover(p: list[float], width: int) -> tuple[str, float]:
    order = _ranked(p)[:width]
    return "".join(SIGNS[i] for i in sorted(order)), sum(p[i] for i in order)


def build(probabilities: list[list[float]], widths: list[int]) -> System:
    signs, covered = zip(*(_cover(p, w) for p, w in zip(probabilities, widths)))
    dist = distribution(list(covered))
    n = len(widths)
    return System(list(signs), list(covered), math.prod(widths), dist[n], dist[n - 1] if n else 0.0, dist)


def _best_for(probabilities: list[list[float]], doubles: int, triples: int) -> list[int] | None:
    """The widths with exactly `doubles` doubles and `triples` triples maximising P(all right) (DP on log gains)."""
    n = len(probabilities)
    base = [math.log(max(_cover(p, 1)[1], 1e-12)) for p in probabilities]
    gain2 = [math.log(max(_cover(p, 2)[1], 1e-12)) - b for p, b in zip(probabilities, base)]
    gain3 = [-b for b in base]
    best: dict[tuple[int, int], tuple[float, list[int]]] = {(0, 0): (0.0, [])}
    for i in range(n):
        nxt: dict[tuple[int, int], tuple[float, list[int]]] = {}
        for (d, t), (value, widths) in best.items():
            for width, dd, tt, g in ((1, 0, 0, 0.0), (2, 1, 0, gain2[i]), (3, 0, 1, gain3[i])):
                key = (d + dd, t + tt)
                if key[0] > doubles or key[1] > triples:
                    continue
                if key not in nxt or value + g > nxt[key][0]:
                    nxt[key] = (value + g, widths + [width])
        best = nxt
    found = best.get((doubles, triples))
    return found[1] if found else None


def score(system: System, target: str) -> float:
    return system.probability_all if target == "top" else system.probability_all + system.probability_one_off


def optimise(probabilities: list[list[float]], budget: int, target: str = "top_or_one",
             max_doubles: int | None = None, max_triples: int | None = None) -> System:
    """The integral system within `budget` columns that maximises the target ("top" = all right; "top_or_one" =
    all right or one wrong)."""
    n = len(probabilities)
    if budget < 1:
        raise ValueError("the budget is at least one column")
    best: System | None = None
    for triples in range(0, n + 1):
        if 3 ** triples > budget or (max_triples is not None and triples > max_triples):
            break
        for doubles in range(0, n - triples + 1):
            if 3 ** triples * 2 ** doubles > budget or (max_doubles is not None and doubles > max_doubles):
                break
            widths = _best_for(probabilities, doubles, triples)
            if widths is None:
                continue
            candidate = _improve(probabilities, widths, target)
            if best is None or score(candidate, target) > score(best, target) + 1e-15:
                best = candidate
    assert best is not None
    return best


def _improve(probabilities: list[list[float]], widths: list[int], target: str) -> System:
    """Swaps of two matches' widths while the target grows (P(all right) is already optimal: only top_or_one moves)."""
    current = build(probabilities, widths)
    if target == "top":
        return current
    improved = True
    while improved:
        improved = False
        for i, j in itertools.combinations(range(len(widths)), 2):
            if widths[i] == widths[j]:
                continue
            trial = list(widths)
            trial[i], trial[j] = trial[j], trial[i]
            candidate = build(probabilities, trial)
            if score(candidate, target) > score(current, target) + 1e-15:
                widths, current, improved = trial, candidate, True
    return current


def co_winners(system: System, public: list[list[float]], probabilities: list[list[float]],
               columns_played: float) -> float:
    """The expected number of OTHER columns with all signs right when this system wins: for the winning outcome of
    each match (weighted by its probability inside the system's signs), the public's share of that sign, multiplied
    over the matches, times the columns played by everyone (Poisson approximation of a pari-mutuel game)."""
    share = 1.0
    for signs, p, q in zip(system.signs, probabilities, public):
        index = [SIGNS.index(s) for s in signs]
        inside = sum(p[i] for i in index)
        share *= sum(p[i] / inside * q[i] for i in index) if inside > 0 else 0.0
    return share * columns_played


@dataclass
class Play:
    formula: str
    fixed: list[int]                    # indexes of the compulsory events played
    optional: list[int]                 # indexes of the optional events chosen
    system: System


def choose(fixed: list[list[float]], optional: list[list[float]], formula: str = "13", budget: int = 1,
           target: str = "top", exhaustive_limit: int = 1000) -> Play:
    """The formula's play with the highest chance of a win (every played event right) within `budget` columns."""
    if formula not in FORMULAS:
        raise ValueError(f"formula {formula!r}: one of {', '.join(FORMULAS)}")
    n_fixed, k = FORMULAS[formula]
    if len(fixed) < n_fixed:
        raise ValueError(f"formula {formula} plays the first {n_fixed} compulsory events: {len(fixed)} given")
    if len(optional) < k:
        raise ValueError(f"formula {formula} needs {k} optional events: {len(optional)} given")
    if budget > 1 and formula not in MAX_COLUMNS:
        raise ValueError(f"systems are allowed only for F11 and Il 13 (formula {formula}: one column)")
    budget = min(budget, MAX_COLUMNS.get(formula, 1))
    head = fixed[:n_fixed]
    ranked = sorted(range(len(optional)), key=lambda i: -max(optional[i]))
    if budget == 1:
        candidates = [sorted(ranked[:k])]
    else:
        combos = list(itertools.combinations(range(len(optional)), k))
        candidates = [list(c) for c in combos] if len(combos) <= exhaustive_limit else [sorted(ranked[:k])]
    best: Play | None = None
    for chosen in candidates:
        system = optimise(head + [optional[i] for i in chosen], budget, target)
        if best is None or score(system, target) > score(best.system, target):
            best = Play(formula, list(range(n_fixed)), chosen, system)
    assert best is not None
    return best


__all__ = ["COLUMN_EUR", "FORMULAS", "MAX_COLUMNS", "Play", "SIGNS", "System", "build", "choose", "co_winners",
           "distribution", "optimise", "score"]
