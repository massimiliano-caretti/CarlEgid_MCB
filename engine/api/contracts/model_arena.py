"""Answers of the Model Arena's routes (engine/api/routes/system/model_arena.py, UNS-6): the fields the page reads."""

from __future__ import annotations

from engine.api.contracts import Contract


class ArenaWins(Contract):
    """The voted runs per model pair (whichever was A) and per model, the most voted pair and the best model first."""

    pairs: list[dict]
    models: list[dict]


class ArenaCatalog(Contract):
    """The local models the arena offers, its defaults and limits, the win table, and whether a run is going."""

    models: list[dict]
    defaults: dict
    wins: ArenaWins
    running: bool


class ArenaVote(Contract):
    """A recorded vote: the names and the measurements of both models (revealed now in blind mode), the new wins."""

    run_id: str
    vote: str
    models: dict
    blind: bool
    metrics: dict
    wins: ArenaWins


class ArenaRatings(Contract):
    """The leaderboard (engine/llm/model_arena/ratings.py): Bradley-Terry ratings on the Elo scale with their 95%
    interval, or (ready false) the votes still needed; which votes were counted (blind only or all)."""

    ready: bool
    votes: int
    votes_needed: int
    blind_only: bool
    auto: bool
    blind_votes: int
    all_votes: int
    min_votes: int
    min_votes_per_model: int
    models: list[dict]
