"""Parse match results from a plain-text file and build the league table.

One match per line, date first, then the score line:

    # round 1
    2026-03-02; Lions 3-1 Tigers
    2026-03-02; Sharks 0-0 Wolves

Blank lines and lines starting with '#' are ignored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Iterable

SCORE_RE = re.compile(
    r"^(?P<home>[A-Za-z][A-Za-z .'-]*?)\s+(?P<hg>\d{1,2})-(?P<ag>\d{1,2})\s+(?P<away>[A-Za-z][A-Za-z .'-]*)$"
)


@dataclass(frozen=True)
class MatchResult:
    played_on: date
    home: str
    away: str
    home_goals: int
    away_goals: int


@dataclass
class Row:
    team: str
    played: int = 0
    won: int = 0
    drawn: int = 0
    lost: int = 0
    goals_for: int = 0
    goals_against: int = 0
    points: int = 0

    @property
    def goal_diff(self) -> int:
        return self.goals_for - self.goals_against


def parse_line(line: str) -> MatchResult:
    """Parse one non-empty, non-comment line; raise ValueError if malformed."""
    if ";" not in line:
        raise ValueError(f"missing ';' separator: {line!r}")
    day_text, score_text = line.split(";", 1)
    try:
        played_on = date.fromisoformat(day_text.strip())
    except ValueError:
        raise ValueError(f"bad date: {day_text.strip()!r}") from None
    match = SCORE_RE.match(score_text.strip())
    if match is None:
        raise ValueError(f"bad score line: {score_text.strip()!r}")
    home = match.group("home").strip()
    away = match.group("away").strip()
    if home.lower() == away.lower():
        raise ValueError(f"{home} cannot play against itself")
    return MatchResult(played_on, home, away, int(match.group("hg")), int(match.group("ag")))


def parse_results(text: str) -> list[MatchResult]:
    """Parse a whole file; errors carry the 1-based line number."""
    results = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            results.append(parse_line(line))
        except ValueError as exc:
            raise ValueError(f"line {number}: {exc}") from None
    return results


def results_between(results: Iterable[MatchResult], start: date, end: date) -> list[MatchResult]:
    """Matches played from `start` to `end`, both included."""
    return [r for r in results if start <= r.played_on <= end]


def standings(
    results: Iterable[MatchResult],
    win_points: int = 3,
    draw_points: int = 1,
) -> list[Row]:
    """League table: points, then goal difference, then goals scored, then name."""
    rows: dict[str, Row] = {}
    for r in results:
        home = rows.setdefault(r.home, Row(r.home))
        away = rows.setdefault(r.away, Row(r.away))
        home.played += 1
        away.played += 1
        home.goals_for += r.home_goals
        home.goals_against += r.away_goals
        away.goals_for += r.away_goals
        away.goals_against += r.home_goals
        if r.home_goals > r.away_goals:
            home.won += 1
            away.lost += 1
            home.points += win_points
        elif r.home_goals < r.away_goals:
            away.won += 1
            home.lost += 1
            away.points += win_points
        else:
            home.drawn += 1
            away.drawn += 1
            home.points += draw_points
            away.points += draw_points
    return sorted(rows.values(), key=lambda row: (-row.points, -row.goal_diff, -row.goals_for, row.team))
