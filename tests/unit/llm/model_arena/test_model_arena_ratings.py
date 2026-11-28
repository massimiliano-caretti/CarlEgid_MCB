"""
The Model Arena's leaderboard (engine/llm/model_arena/ratings.py): the Bradley-Terry fit gives the known strength
ratios (3 wins to 1: a factor 3, 400*log10(3) Elo points), a tie is half a win each side, the votes' order and the A/B
places change nothing, a perfect record stays finite, disconnected models are rated apart, the gate holds back
ratings below the minimum votes and says how many are missing, the bootstrap interval is the same on every call, blind
votes are chosen when there are enough, and the result is cached until a vote changes.
"""

from __future__ import annotations

import math
import random

import pytest

from engine.llm.model_arena import ratings
from engine.llm.model_arena.votes import ArenaVotes


def runs(*spec: tuple[str, str, str, int], blind: bool = False) -> list[tuple]:
    """(model_a, model_b, vote, times) -> the voted runs."""
    return [(a, b, vote, blind) for a, b, vote, times in spec for _ in range(times)]


def by_name(board: dict) -> dict[str, dict]:
    return {row["name"]: row for row in board["models"]}


def test_three_wins_to_one_is_a_strength_ratio_of_three():
    cells = ratings.tally(ratings.canonical(runs(("x", "y", "a", 3), ("x", "y", "b", 1))))
    plain = ratings.fit(cells, ["x", "y"], prior_ties=0)
    assert math.exp(plain["x"] - plain["y"]) == pytest.approx(3.0, rel=1e-6)
    elo = ratings.anchored(plain, ["x", "y"])
    assert elo["x"] - elo["y"] == pytest.approx(400 * math.log10(3), abs=1e-4)            # 190.85 points
    assert (elo["x"] + elo["y"]) / 2 == pytest.approx(ratings.ANCHOR)
    shrunk = ratings.fit(cells, ["x", "y"])                                               # the virtual ties
    assert 1.0 < math.exp(shrunk["x"] - shrunk["y"]) < 3.0


def test_a_tie_is_half_a_win_each_side():
    one_win_two_ties = ratings.tally(ratings.canonical(runs(("x", "y", "a", 1), ("x", "y", "tie", 2))))
    fitted = ratings.fit(one_win_two_ties, ["x", "y"], prior_ties=0)                      # 2 points to 1
    assert math.exp(fitted["x"] - fitted["y"]) == pytest.approx(2.0, rel=1e-6)
    only_ties = ratings.fit(ratings.tally(ratings.canonical(runs(("x", "y", "tie", 5)))), ["x", "y"])
    assert only_ties["x"] == pytest.approx(only_ties["y"], abs=1e-9)


def test_a_perfect_record_stays_finite():
    fitted = ratings.fit(ratings.tally(ratings.canonical(runs(("x", "y", "a", 8)))), ["x", "y"])
    assert all(math.isfinite(value) for value in fitted.values()) and fitted["x"] > fitted["y"]
    board = ratings.leaderboard(runs(("x", "y", "a", 12)))
    assert board["ready"] and all(math.isfinite(row["rating"]) and math.isfinite(row["ci"]) for row in board["models"])


def test_the_order_of_the_votes_and_the_ab_places_change_nothing():
    votes = runs(("x", "y", "a", 5), ("y", "z", "a", 4), ("x", "z", "tie", 3), ("z", "x", "a", 2), ("y", "x", "b", 1))
    first = ratings.leaderboard(votes)
    shuffled = list(votes)
    random.Random(7).shuffle(shuffled)
    swapped = [(b, a, {"a": "b", "b": "a"}.get(vote, vote), blind) for a, b, vote, blind in shuffled]
    assert ratings.leaderboard(shuffled) == first == ratings.leaderboard(swapped)


def test_the_fit_is_the_maximum_likelihood_not_a_sequential_elo():
    # x beats y, y beats z, z beats x as often: a cycle, so everyone is level whatever the order the votes came in
    board = ratings.leaderboard(runs(("x", "y", "a", 4), ("y", "z", "a", 4), ("z", "x", "a", 4)))
    assert {row["rating"] for row in board["models"]} == {1000}


def test_models_never_compared_are_rated_apart():
    votes = runs(("a", "b", "a", 6), ("a", "b", "b", 2), ("c", "d", "a", 2), ("c", "d", "b", 2))
    board = ratings.leaderboard(votes)
    rows = by_name(board)
    assert board["ready"] and [rows[n]["group"] for n in "abcd"] == [0, 0, 1, 1]           # the most voted first
    assert rows["a"]["rating"] + rows["b"]["rating"] in (1999, 2000, 2001)                # each group's mean at 1000
    assert rows["c"]["rating"] == rows["d"]["rating"] == 1000
    assert ratings.groups(ratings.tally(ratings.canonical(votes))) == [["a", "b"], ["c", "d"]]


def test_the_gate_holds_ratings_back_and_says_how_many_votes_are_missing():
    empty = ratings.leaderboard([])
    assert not empty["ready"] and empty["votes_needed"] == ratings.MIN_VOTES and empty["models"] == []
    nine = ratings.leaderboard(runs(("x", "y", "a", 5), ("x", "y", "b", 4)))
    assert not nine["ready"] and nine["votes_needed"] == 1
    assert all(row["rating"] is None for row in nine["models"])
    # ten votes, but every model in only two of them: two models of one group need one more vote each
    spread = ratings.leaderboard(runs(*[(f"m{i}", f"m{(i + 1) % 10}", "a", 1) for i in range(10)]))
    assert not spread["ready"] and spread["votes_needed"] == 1
    # ready: a newcomer with one vote is listed, not rated, and still counts for its opponent
    ready = ratings.leaderboard(runs(("x", "y", "a", 6), ("x", "y", "b", 4), ("x", "new", "a", 1)))
    rows = by_name(ready)
    assert ready["ready"] and rows["x"]["rating"] > rows["y"]["rating"]
    assert rows["new"]["rating"] is None and rows["new"]["votes_needed"] == 2 and rows["x"]["votes"] == 11
    assert ready["models"][-1]["name"] == "new"


def test_the_bootstrap_interval_is_the_same_on_every_call():
    votes = runs(("x", "y", "a", 7), ("x", "y", "b", 3), ("y", "z", "a", 5), ("y", "z", "tie", 2), ("x", "z", "a", 3))
    first, again = ratings.leaderboard(votes), ratings.leaderboard(list(reversed(votes)))
    assert first == again and first["resamples"] == ratings.RESAMPLES
    for row in first["models"]:
        assert row["ci_low"] <= row["rating"] <= row["ci_high"] and row["ci"] > 0
        assert abs(row["ci"] * 2 - (row["ci_high"] - row["ci_low"])) <= 2                 # the half-width, rounded
    names = ["x", "y", "z"]
    games = ratings.canonical(votes)
    start = ratings.fit(ratings.tally(games), names)
    assert ratings.bootstrap(games, names, names, start) == ratings.bootstrap(games, names, names, start)
    assert ratings.bootstrap(games, names, names, start, seed=1) != ratings.bootstrap(games, names, names, start)


def test_blind_votes_are_chosen_when_there_are_enough():
    some_blind = runs(("x", "y", "a", 8), ("x", "y", "b", 4)) + runs(("x", "y", "b", 3), blind=True)
    auto = ratings.leaderboard(some_blind)
    assert auto["blind_only"] is False and auto["auto"] and auto["votes"] == 15
    assert (auto["blind_votes"], auto["all_votes"]) == (3, 15) and auto["ready"]
    forced = ratings.leaderboard(some_blind, blind_only=True)
    assert forced["blind_only"] and not forced["auto"] and not forced["ready"] and forced["votes_needed"] == 7
    many_blind = some_blind + runs(("x", "y", "a", 9), blind=True)
    chosen = ratings.leaderboard(many_blind)
    assert chosen["blind_only"] and chosen["votes"] == 12 and chosen["ready"]
    assert ratings.leaderboard(many_blind, blind_only=False)["votes"] == 24


def test_the_result_is_cached_until_a_vote_changes(tmp_path, monkeypatch):
    store = ArenaVotes(tmp_path / "votes.sqlite3")
    assert ratings.cached(store)["votes"] == 0 and not store.path.exists()             # reading creates no file
    for i in range(12):
        store.save_run(f"r{i}", "x", "y", blind=False, metrics={})
        store.vote(f"r{i}", "a" if i % 3 else "b")
    computed = []
    real = ratings.leaderboard
    monkeypatch.setattr(ratings, "leaderboard", lambda *a, **k: computed.append(1) or real(*a, **k))
    first = ratings.cached(store)
    first["models"].clear()                                                             # a caller's change stays its own
    second = ratings.cached(store)
    assert len(computed) == 1 and second["ready"] and len(second["models"]) == 2
    ratings.cached(store, blind_only=False)
    assert len(computed) == 2                                                           # another choice, another entry
    store.vote("r0", "a")                                                               # a vote replaced
    assert ratings.cached(store)["models"][0]["wins"] == 9 and len(computed) == 3
    assert store.voted_runs()[0] == ("x", "y", "a", False) and store.signature()[0] == 12
