"""
Engine side of the "Football slip" agent (engine/domains/everyday/football/agent.py, its tools in tools/): Italian
football (Serie A, Serie B) match probabilities and the betting-slip analysis. Every number is computed here, never by
the model; the model gathers the live news (injuries, suspensions, coach, mood) with the web tools and passes them in.

  matches   the match archive: football-data.co.uk CSV files (results, shots, bookmaker odds before and at the close),
            kept in <data_dir>/football/football-data/, refreshed for the current season (declared online use)
  model     the goal model: a time-weighted Poisson regression of goals (attack, defence, home advantage per league;
            Serie A and B fitted together so a promoted team keeps what it showed), solved exactly by Newton's method,
            with the Dixon-Coles low-score correction
  scores    the score matrix of a match and every market from it: 1X2, double chance, Under/Over, Goal/NoGoal,
            exact scores
  market    bookmaker odds as probabilities without the margin (proportional, power, Shin), the margin itself
  metrics   ranked probability score, log loss, Brier score, calibration
  backtest  walk-forward evaluation: every match predicted only from what was known before it
  context   the five pillars beyond the statistics (rest and absences, motivation, environment, tactics), each a
            bounded factor on the expected goals with its source
  slip      the analysis of a whole slip: probabilities, fair odds, value against the bookmaker, the report

Probabilities, never stakes: the agent says what it estimates and how sure it is, and never how much to bet.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

LEAGUES = {"I1": "Serie A", "I2": "Serie B"}


class FootballError(ValueError):
    """A computation that cannot be made with the data given (the text says why, for the user)."""


def data_folder(settings: Any) -> Path:
    """<paths.data_dir>/football: the match archive and the fitted model."""
    base = getattr(getattr(settings, "paths", None), "data_dir", None) or Path("data")
    return Path(base) / "football"


def archive_folder(settings: Any) -> Path:
    return data_folder(settings) / "football-data"


__all__ = ["LEAGUES", "FootballError", "archive_folder", "data_folder"]
