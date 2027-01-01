"""
The Model Arena's leaderboard: one rating per model from the votes the arena already stores (votes.py).

The method is a Bradley-Terry maximum-likelihood fit on all the votes at once, the method LMSYS Chatbot Arena moved
to, because a sequential Elo depends on the order of the votes. P(i beats j) = p_i / (p_i + p_j), fitted with the MM
algorithm of Hunter (2004, "MM algorithms for generalized Bradley-Terry models"), each sweep followed by an exact
line search on the common factor of all the strengths (the one direction the prior alone decides, where plain MM
crawls): pure Python, about 70 sweeps and a millisecond for ten models and a thousand votes.

  - A tie counts as half a win for each side.
  - The prior: every model plays PRIOR_TIES virtual tie(s) against a reference of fixed strength 1. A model that won
    (or lost) every game then stays finite instead of running to infinity, and a model with few votes is pulled
    toward the middle; the prior's weight fades as its votes grow.
  - The scale is the familiar Elo one: 400 points per factor 10 of strength (a 3-to-1 edge is about 191 points), the
    mean of the rated models at 1000.
  - Disconnected comparisons: models never compared with each other, directly or through a chain of other models,
    are in different groups. Each group is fitted and anchored on its own (its ratings say nothing about another
    group's); group 0 is the one with the most votes.
  - The 95% interval comes from a bootstrap: RESAMPLES resamples of the votes with a fixed seed, over the votes in a
    canonical order, so the same votes always give the same numbers, whatever the order they were cast in.
  - The gate: below MIN_VOTES voted runs, or with fewer than two models of one group at MIN_VOTES_PER_MODEL votes, no
    rating is given (it would mean nothing): the answer says how many more votes are needed. A model under
    MIN_VOTES_PER_MODEL is never rated, though its votes count for its opponents.
  - Blind and non-blind votes: blind_only=None (the default) rates on the blind votes when they pass the gate on
    their own, otherwise on all of them; True or False chooses. The answer says which.

The result is cached per votes file, keyed by the number of voted runs and the last vote's time: a page load
recomputes only after a new or changed vote.
"""

from __future__ import annotations

import copy
import math
import random
import threading
from typing import Any, Iterable

from engine.llm.model_arena.request import pair_key

MIN_VOTES = 10                  # voted runs before any rating
MIN_VOTES_PER_MODEL = 3         # votes of one model before it is rated
RESAMPLES = 200                 # bootstrap resamples behind the 95% interval
SEED = 2004                     # the bootstrap's fixed seed (Hunter 2004): the numbers never move between loads
PRIOR_TIES = 1.0                # virtual ties of every model against the reference of strength 1
ANCHOR = 1000                   # the mean rating of the rated models of a group
ELO_POINTS = 400 / math.log(10)  # Elo points per natural-log unit of strength (400 per factor 10)
TOLERANCE = 1e-8                # the fit stops when no log-strength moves more than this
MAX_ITERATIONS = 10_000
_FLOOR = 1e-12                  # a strength never reaches 0 (only reachable with prior_ties=0)

_CACHE: dict[tuple, dict] = {}
_CACHE_SIZE = 8
_CACHE_LOCK = threading.Lock()

Game = tuple[str, str, str]     # (first, second, outcome): first <= second, outcome "first", "second" or "tie"
Cells = dict[tuple[str, str], list[float]]   # (first, second) -> [first wins, second wins, ties]


def canonical(runs: Iterable[tuple]) -> list[Game]:
    """The voted runs (model_a, model_b, vote, ...) as games whatever was A, sorted: the order they came in is lost."""
    games = []
    for model_a, model_b, vote, *_ in runs:
        if model_a == model_b or vote not in ("a", "b", "tie"):
            continue
        first, second = pair_key(model_a, model_b)
        if vote == "tie":
            outcome = "tie"
        else:
            winner = model_a if vote == "a" else model_b
            outcome = "first" if winner == first else "second"
        games.append((first, second, outcome))
    return sorted(games)


def tally(games: Iterable[Game]) -> Cells:
    cells: Cells = {}
    for first, second, outcome in games:
        cell = cells.setdefault((first, second), [0.0, 0.0, 0.0])
        cell[{"first": 0, "second": 1, "tie": 2}[outcome]] += 1
    return cells


def fit(cells: Cells, names: Iterable[str], prior_ties: float = PRIOR_TIES,
        start: dict[str, float] | None = None) -> dict[str, float]:
    """Bradley-Terry log-strengths by the MM algorithm, ties as half a win each side, with `prior_ties` virtual ties of
    every model against a reference of strength 1 (0: the plain maximum likelihood, normalised to a geometric mean of
    1, finite only when every model won and lost something). `start`: log-strengths to start from (a warm start)."""
    names = sorted(set(names))
    score = {name: prior_ties / 2 for name in names}
    opponents: dict[str, list[tuple[str, float]]] = {name: [] for name in names}
    for (first, second), (first_wins, second_wins, ties) in cells.items():
        played = first_wins + second_wins + ties
        if not played:
            continue
        score[first] += first_wins + ties / 2
        score[second] += second_wins + ties / 2
        opponents[first].append((second, played))
        opponents[second].append((first, played))
    strength = {name: math.exp((start or {}).get(name, 0.0)) for name in names}
    for _ in range(MAX_ITERATIONS):
        new = {}
        for name in names:
            own = strength[name]
            denominator = prior_ties / (own + 1.0) + sum(played / (own + strength[other])
                                                         for other, played in opponents[name])
            new[name] = max(score[name] / denominator, _FLOOR) if denominator else own
        if not new:
            break
        if prior_ties:
            new = _best_scale(new)
        else:
            mean = math.exp(sum(math.log(value) for value in new.values()) / len(new))
            new = {name: value / mean for name, value in new.items()}
        moved = max((abs(math.log(new[name] / strength[name])) for name in names), default=0.0)
        strength = new
        if moved < TOLERANCE:
            break
    return {name: math.log(value) for name, value in strength.items()}


def _best_scale(strength: dict[str, float]) -> dict[str, float]:
    """All the strengths times the one factor that best fits the virtual ties (the real games do not see a common
    factor): an exact line search along the direction plain MM is slowest in, about 70 sweeps instead of thousands
    for a thousand votes. Newton on c in sum(sigmoid(log p_i + c)) = n / 2."""
    logs = [math.log(value) for value in strength.values()]
    shift = 0.0
    for _ in range(50):
        sigmoids = [1 / (1 + math.exp(-(value + shift))) for value in logs]
        slope = sum(s * (1 - s) for s in sigmoids)
        if not slope:
            break
        step = sum(s - 0.5 for s in sigmoids) / slope
        shift -= step
        if abs(step) < 1e-12:
            break
    factor = math.exp(shift)
    return {name: value * factor for name, value in strength.items()}


def anchored(strengths: dict[str, float], rated: Iterable[str]) -> dict[str, float]:
    """The Elo-scale ratings of `rated`, their mean at ANCHOR."""
    rated = list(rated)
    mean = sum(strengths[name] for name in rated) / len(rated)
    return {name: ANCHOR + ELO_POINTS * (strengths[name] - mean) for name in rated}


def groups(cells: Cells) -> list[list[str]]:
    """The connected groups of the comparison graph, the most voted first (then by name)."""
    parent: dict[str, str] = {}

    def root(name: str) -> str:
        parent.setdefault(name, name)
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    votes: dict[str, float] = {}
    for (first, second), cell in cells.items():
        parent[root(first)] = root(second)
        for name in (first, second):
            votes[name] = votes.get(name, 0) + sum(cell)
    found: dict[str, list[str]] = {}
    for name in sorted(parent):
        found.setdefault(root(name), []).append(name)
    return sorted(found.values(), key=lambda members: (-sum(votes[m] for m in members), members[0]))


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    at = share * (len(ordered) - 1)
    low = int(math.floor(at))
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def bootstrap(games: list[Game], names: list[str], rated: list[str], start: dict[str, float],
              resamples: int = RESAMPLES, seed: int = SEED) -> dict[str, tuple[float, float]]:
    """The 95% interval of each rated model's rating: `resamples` resamples of `games` (in their canonical order)
    with a fixed seed, each fitted (warm-started from `start`) and anchored like the point estimate."""
    chooser = random.Random(seed)
    drawn: dict[str, list[float]] = {name: [] for name in rated}
    for _ in range(resamples):
        sample = chooser.choices(games, k=len(games))
        ratings = anchored(fit(tally(sample), names, start=start), rated)
        for name in rated:
            drawn[name].append(ratings[name])
    return {name: (_percentile(values, 0.025), _percentile(values, 0.975)) for name, values in drawn.items()}


def _records(games: list[Game]) -> dict[str, dict]:
    records: dict[str, dict] = {}
    for first, second, outcome in games:
        for name in (first, second):
            records.setdefault(name, {"votes": 0, "wins": 0, "losses": 0, "ties": 0})["votes"] += 1
        if outcome == "tie":
            records[first]["ties"] += 1
            records[second]["ties"] += 1
        else:
            winner, loser = (first, second) if outcome == "first" else (second, first)
            records[winner]["wins"] += 1
            records[loser]["losses"] += 1
    return records


def gate(games: list[Game]) -> tuple[bool, int]:
    """(ready, the votes still needed): MIN_VOTES in all, and two models of one group at MIN_VOTES_PER_MODEL."""
    records = _records(games)
    short = {name: max(0, MIN_VOTES_PER_MODEL - record["votes"]) for name, record in records.items()}
    pair_short = MIN_VOTES_PER_MODEL
    for members in groups(tally(games)):
        if len(members) < 2:
            continue
        top = sorted(members, key=lambda name: (short[name], name))[:2]
        pair_short = min(pair_short, max(short[name] for name in top))   # one vote between them counts for both
    needed = max(MIN_VOTES - len(games), pair_short)
    return needed == 0, needed


def board(games: list[Game]) -> dict:
    """The leaderboard of these games: the gate, and one row per model (rated or not), group by group."""
    ready, needed = gate(games)
    records = _records(games)
    rows = []
    for index, members in enumerate(groups(tally(games))):
        rated = [name for name in members if records[name]["votes"] >= MIN_VOTES_PER_MODEL] if ready else []
        ratings: dict[str, float] = {}
        interval: dict[str, tuple[float, float]] = {}
        if len(rated) >= 2:
            inside = set(members)
            own = [game for game in games if game[0] in inside]
            strengths = fit(tally(own), members)
            ratings = anchored(strengths, rated)
            interval = bootstrap(own, members, rated, strengths)
        group_rows = []
        for name in members:
            row: dict[str, Any] = {"name": name, "group": index, **records[name],
                                   "votes_needed": max(0, MIN_VOTES_PER_MODEL - records[name]["votes"]),
                                   "rating": None, "ci": None, "ci_low": None, "ci_high": None}
            if name in ratings:
                low, high = interval[name]
                row.update(rating=round(ratings[name]), ci=round((high - low) / 2), ci_low=round(low),
                           ci_high=round(high))
            group_rows.append(row)
        group_rows.sort(key=lambda row: (row["rating"] is None, -(row["rating"] or 0), -row["votes"], row["name"]))
        rows.extend(group_rows)
    return {"ready": ready, "votes": len(games), "votes_needed": needed, "models": rows}


def leaderboard(runs: Iterable[tuple], blind_only: bool | None = None) -> dict:
    """The ratings of the voted runs (model_a, model_b, vote, blind): the blind ones only, all of them, or (None) the
    blind ones when they pass the gate on their own and all of them otherwise."""
    runs = list(runs)
    every = canonical(runs)
    blind = canonical(run for run in runs if run[3])
    use_blind = gate(blind)[0] if blind_only is None else bool(blind_only)
    return {**board(blind if use_blind else every), "blind_only": use_blind, "auto": blind_only is None,
            "blind_votes": len(blind), "all_votes": len(every), "min_votes": MIN_VOTES,
            "min_votes_per_model": MIN_VOTES_PER_MODEL, "resamples": RESAMPLES, "method": "bradley-terry"}


def cached(store, blind_only: bool | None = None) -> dict:
    """leaderboard() of an ArenaVotes store, recomputed only when its voted runs changed (count or last vote time)."""
    key = (str(store.path), store.signature(), blind_only)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is None:
        hit = leaderboard(store.voted_runs(), blind_only)
        with _CACHE_LOCK:
            while len(_CACHE) >= _CACHE_SIZE:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[key] = hit
    return copy.deepcopy(hit)
