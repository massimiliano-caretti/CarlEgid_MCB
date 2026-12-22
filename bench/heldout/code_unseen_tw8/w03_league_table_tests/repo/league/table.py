"""The league table from result lines.

A line is "HOME 3-1 AWAY" (team codes of 2-4 letters, any case) or "HOME w/o AWAY" (the away team did not show up:
a forfeit, recorded as FORFEIT_SCORE). Blank lines and lines starting with "#" are skipped.
Ranking: points, then goal difference, then goals scored, then the team code alphabetically.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

WIN_POINTS = 3
DRAW_POINTS = 1
FORFEIT_SCORE = (3, 0)
FORM_LENGTH = 5
RESULT = re.compile(r"^\s*([A-Za-z]{2,4})\s+(?:(\d+)-(\d+)|(w/o))\s+([A-Za-z]{2,4})\s*$")


class MalformedResult(ValueError):
    pass


@dataclass
class Row:
    team: str
    played: int = 0
    won: int = 0
    drawn: int = 0
    lost: int = 0
    goals_for: int = 0
    goals_against: int = 0
    results: list[str] = field(default_factory=list)

    @property
    def points(self) -> int:
        return self.won * WIN_POINTS + self.drawn * DRAW_POINTS

    @property
    def goal_difference(self) -> int:
        return self.goals_for - self.goals_against

    @property
    def form(self) -> str:
        """The last FORM_LENGTH results, oldest first: W, D or L."""
        return "".join(self.results[-FORM_LENGTH:])

    def record(self, scored: int, conceded: int) -> None:
        self.played += 1
        self.goals_for += scored
        self.goals_against += conceded
        if scored > conceded:
            self.won += 1
            self.results.append("W")
        elif scored == conceded:
            self.drawn += 1
            self.results.append("D")
        else:
            self.lost += 1
            self.results.append("L")


def parse_result(line: str) -> tuple[str, int, int, str]:
    match = RESULT.match(line)
    if not match:
        raise MalformedResult(line)
    home, home_goals, away_goals, forfeit, away = match.groups()
    home, away = home.upper(), away.upper()
    if home == away:
        raise MalformedResult(f"{home} cannot play itself")
    if forfeit:
        return home, FORFEIT_SCORE[0], FORFEIT_SCORE[1], away
    return home, int(home_goals), int(away_goals), away


def standings(lines: list[str]) -> list[Row]:
    rows: dict[str, Row] = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        home, home_goals, away_goals, away = parse_result(line)
        rows.setdefault(home, Row(home)).record(home_goals, away_goals)
        rows.setdefault(away, Row(away)).record(away_goals, home_goals)
    return sorted(rows.values(), key=lambda row: (-row.points, -row.goal_difference, -row.goals_for, row.team))
