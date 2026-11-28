"""
The variables of a match that the archive itself can rebuild for any past date, so each one is MEASURED by the
backtest before it is used (beyond_market.py): only what is known before the kick-off.

  rest_days      days since each team's previous league match (cup and European games are not in the archive: the
                 live analysis adds them from the news)
  derby          the city derbies (Milan-Inter, Roma-Lazio, Juventus-Torino, Genoa-Sampdoria, Verona-Chievo...)
  table          the league table before the match: position, points, matches left, and the stakes of each team: what
                 it can still reach or must avoid (title, Champions League places, Europe, relegation; Serie B:
                 promotion, play-off, relegation), and "nothing to play for" when neither is possible any more
  form           points of the last five league matches
  promoted       a team new to its league this season
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from engine.domains.everyday.football.matches import Match

DERBIES = [frozenset(pair) for pair in (("Milan", "Inter"), ("Roma", "Lazio"), ("Juventus", "Torino"),
                                         ("Genoa", "Sampdoria"), ("Verona", "Chievo"), ("Palermo", "Catania"),
                                         ("Napoli", "Salernitana"), ("Bologna", "Spal"), ("Parma", "Reggiana"),
                                         ("Cremonese", "Brescia"), ("Pisa", "Livorno"), ("Bari", "Lecce"))]
# league -> (places that count from the top, from the bottom): each a zone a team can still reach or must avoid
ZONES = {"I1": {"title": 1, "champions": 4, "europe": 7, "relegation": 3},
         "I2": {"title": 2, "champions": 2, "europe": 8, "relegation": 4}}     # B: 2 promoted, 3-8 play-off, 4 down
SEASON_GAMES = {"I1": 38, "I2": 38}


@dataclass(frozen=True)
class TeamState:
    position: int
    points: int
    played: int
    left: int
    rest_days: int | None
    form_points: int | None                  # last five matches
    promoted: bool
    chasing: bool                            # can still reach a zone above it
    threatened: bool                         # can still fall into the relegation zone (or is in it and can leave)
    dead: bool                               # nothing to play for: neither (late season only)


class Archive:
    """Fast as-of lookups over the archive (indexes built once)."""

    def __init__(self, matches: list[Match]):
        self.matches = matches
        self.by_team: dict[str, list[Match]] = defaultdict(list)
        self.by_season: dict[tuple[str, str], list[Match]] = defaultdict(list)
        for m in matches:
            self.by_team[m.home].append(m)
            self.by_team[m.away].append(m)
            self.by_season[(m.league, m.season)].append(m)
        self.seasons_of: dict[tuple[str, str], set[str]] = {
            key: {t for m in ms for t in (m.home, m.away)} for key, ms in self.by_season.items()}

    def previous(self, team: str, day: date) -> list[Match]:
        return [m for m in self.by_team.get(team, []) if m.day < day]

    def table(self, league: str, season: str, day: date) -> dict[str, tuple[int, int, int]]:
        """team -> (points, goal difference, played) before `day`."""
        rows: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
        for m in self.by_season.get((league, season), []):
            if m.day >= day:
                break
            for team, scored, conceded in ((m.home, m.home_goals, m.away_goals), (m.away, m.away_goals, m.home_goals)):
                row = rows[team]
                row[0] += 3 if scored > conceded else 1 if scored == conceded else 0
                row[1] += scored - conceded
                row[2] += 1
        for team in self.seasons_of.get((league, season), set()):
            rows[team]
        return {team: (r[0], r[1], r[2]) for team, r in rows.items()}

    def promoted(self, team: str, league: str, season: str) -> bool:
        earlier = sorted(s for (lg, s) in self.by_season if lg == league and s < season)
        return bool(earlier) and team not in self.seasons_of.get((league, earlier[-1]), set())

    def state(self, team: str, match: Match) -> TeamState:
        table = self.table(match.league, match.season, match.day)
        order = sorted(table, key=lambda t: (-table[t][0], -table[t][1], t))
        size = max(len(order), 2)
        points, _, played = table.get(team, (0, 0, 0))
        position = order.index(team) + 1 if team in order else size
        games = 2 * (size - 1) if size > 2 else SEASON_GAMES.get(match.league, 38)
        left = max(0, games - played)
        zones = ZONES.get(match.league, ZONES["I1"])
        reach = 3 * left
        points_at = lambda place: table[order[place - 1]][0] if 0 < place <= len(order) else 0   # noqa: E731
        above = [zones["title"], zones["champions"], zones["europe"]]
        chasing = any(position > place and points + reach >= points_at(place) for place in above)
        safe_place = size - zones["relegation"]                       # the last place that stays up
        threatened = position > safe_place or points <= points_at(safe_place + 1) + reach
        dead = left <= 8 and not chasing and not threatened
        before = self.previous(team, match.day)
        same = [m for m in before if m.league == match.league]
        rest = (match.day - before[-1].day).days if before else None
        last5 = same[-5:]
        form = sum(3 if (m.home == team and m.home_goals > m.away_goals) or (m.away == team and m.away_goals > m.home_goals)
                   else 1 if m.home_goals == m.away_goals else 0 for m in last5) if len(last5) == 5 else None
        return TeamState(position, points, played, left, rest, form, self.promoted(team, match.league, match.season),
                         chasing, threatened, dead)


def derby(home: str, away: str) -> bool:
    return frozenset((home, away)) in DERBIES


__all__ = ["Archive", "DERBIES", "TeamState", "derby"]
