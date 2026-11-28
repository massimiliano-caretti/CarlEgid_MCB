"""
The match archive: football-data.co.uk season files (one CSV per league and season, <league>_<yyYY>.csv, e.g.
I1_2526.csv = Serie A 2025/26). Read as they are: dates with two- or four-digit years, UTF-8 or Latin-1, rows without
a result skipped (a fixture not played yet).

  load(folder)           every match, oldest first; cached on the files' (name, mtime, size): the next call, and a
                         file that did not change, are not parsed again (forget() empties the cache)
  Odds                   the 1X2 prices before the match (the market average, else Bet365 / Pinnacle) and at the
                         close (the same, "C" columns, from 2019/20), and the Over/Under 2.5 prices
"""

from __future__ import annotations

import csv
import io
import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from engine.domains.everyday.football import LEAGUES, FootballError


@dataclass(frozen=True)
class Odds:
    home: float
    draw: float
    away: float

    def valid(self) -> bool:
        return all(price > 1.0 for price in (self.home, self.draw, self.away))


@dataclass(frozen=True)
class Match:
    league: str
    season: str                       # "2526"
    day: date
    home: str
    away: str
    home_goals: int
    away_goals: int
    home_shots_on: float | None = None
    away_shots_on: float | None = None
    odds: Odds | None = None          # before the match (the analysis's own moment)
    closing: Odds | None = None       # at the close (the market's best guess; evaluation only)
    over25: float | None = None       # price of Over 2.5 goals, before the match
    under25: float | None = None
    # the prices of each book before the match: "pinnacle" (the sharpest), "bet365", "best" (the highest of all the
    # books the archive follows) and "average"; each {"1", "X", "2", "over_2.5", "under_2.5"} as far as known
    books: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def result(self) -> int:
        """0 home win, 1 draw, 2 away win."""
        return 0 if self.home_goals > self.away_goals else 1 if self.home_goals == self.away_goals else 2


_DAYS: dict[str, date] = {}               # the date text -> its day (a season has ~200 distinct ones)
_VALUES: dict[str, float | None] = {}     # the cell text -> its price (None: not a price above 1.0)
MEMO_LIMIT = 200_000                      # emptied past this many texts (never reached by the real archive)


def _day(text: str) -> date:
    found = _DAYS.get(text)
    if found is not None:
        return found
    for pattern in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            found = datetime.strptime(text.strip(), pattern).date()
        except ValueError:
            continue
        if len(_DAYS) >= MEMO_LIMIT:
            _DAYS.clear()
        _DAYS[text] = found
        return found
    raise FootballError(f"date not understood: {text!r}")


def _value(text: str | None) -> float | None:
    """float(text) when it is above 1.0, else None; memoised (the same few hundred prices repeat all season)."""
    if not text:
        return None
    try:
        return _VALUES[text]
    except KeyError:
        pass
    try:
        value = float(text)
        found = value if value > 1.0 else None
    except ValueError:
        found = None
    if len(_VALUES) >= MEMO_LIMIT:
        _VALUES.clear()
    _VALUES[text] = found
    return found


def _price(row: dict, *names: str) -> float | None:
    get = row.get
    for name in names:
        value = _value(get(name))
        if value is not None:
            return value
    return None


def _columns(suffix: str) -> tuple[tuple[str, ...], ...]:
    return tuple((f"Avg{suffix}{side}", f"BbAv{side}" if not suffix else "", f"PS{suffix}{side}", f"B365{suffix}{side}")
                 for side in "HDA")


ODDS_COLUMNS = {"": _columns(""), "C": _columns("C")}


def _odds(row: dict, suffix: str = "") -> Odds | None:
    found = [_price(row, *names) for names in ODDS_COLUMNS[suffix]]
    return Odds(*found) if all(found) else None


# Pinnacle left the files in 2026: the Betfair exchange ("BFE", prices before its commission) is then the sharp one
BOOK_COLUMNS = {"pinnacle": ("PS", "P"), "exchange": ("BFE", "BFE"), "bet365": ("B365", "B365"), "best": ("Max", "Max"),
                "average": ("Avg", "Avg")}
# per book: (book, ((sign, column), ...)) in the order of BOOK_COLUMNS
_BOOK_SIGNS = tuple((book, ((("1", f"{prefix}H"), ("X", f"{prefix}D"), ("2", f"{prefix}A"),
                             ("over_2.5", f"{goals}>2.5"), ("under_2.5", f"{goals}<2.5"))))
                    for book, (prefix, goals) in BOOK_COLUMNS.items())


def _books(row: dict) -> dict:
    out = {}
    get = row.get
    for book, signs in _BOOK_SIGNS:
        prices = {}
        for sign, column in signs:
            value = _value(get(column))
            if value:
                prices[sign] = value
        if prices:
            out[book] = prices
    return out


def _number(row: dict, name: str) -> float | None:
    try:
        return float(row[name])
    except (KeyError, TypeError, ValueError):
        return None


OVER_COLUMNS = ("Avg>2.5", "BbAv>2.5", "P>2.5", "B365>2.5")
UNDER_COLUMNS = ("Avg<2.5", "BbAv<2.5", "P<2.5", "B365<2.5")
READ_COLUMNS = frozenset(("Date", "FTHG", "FTAG", "HomeTeam", "AwayTeam", "HST", "AST", *OVER_COLUMNS, *UNDER_COLUMNS,
                          *(name for names in ODDS_COLUMNS.values() for side in names for name in side),
                          *(column for _, signs in _BOOK_SIGNS for _, column in signs)))


def _rows(text: str):
    """The rows as csv.DictReader gives them, holding only the columns read (a full-width row skips the 131-key dict;
    any other row is zipped as DictReader does)."""
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header is None:
        return
    index = {name: i for i, name in enumerate(header)}             # a repeated name: the last one, as dict(zip())
    plan = tuple((name, i) for name, i in index.items() if name in READ_COLUMNS)
    width = len(header)
    for cells in reader:
        if not cells:
            continue                                                # DictReader skips blank lines too
        yield {name: cells[i] for name, i in plan} if len(cells) == width else dict(zip(header, cells))


def read_season(path: Path) -> list[Match]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    league, _, season = path.stem.partition("_")
    if league not in LEAGUES:
        raise FootballError(f"{path.name}: not a league of the archive ({', '.join(LEAGUES)})")
    matches = []
    for row in _rows(text):
        try:
            home_goals, away_goals = int(row["FTHG"]), int(row["FTAG"])
            day = _day(row["Date"])
        except (KeyError, TypeError, ValueError, FootballError):
            continue                                     # a fixture not played yet, or a broken row
        home, away = (row.get("HomeTeam") or "").strip(), (row.get("AwayTeam") or "").strip()
        if not home or not away:
            continue
        matches.append(Match(league, season, day, home, away, home_goals, away_goals,
                             _number(row, "HST"), _number(row, "AST"), _odds(row), _odds(row, "C"),
                             _price(row, *OVER_COLUMNS), _price(row, *UNDER_COLUMNS), _books(row)))
    return matches


_LOCK = threading.Lock()
_LOADED: dict[str, tuple[tuple, tuple[Match, ...], dict]] = {}   # folder -> (stamps, matches, {name: (stamp, rows)})
MAX_FOLDERS = 4


def forget() -> None:
    """Empty the load cache and the memos (the next load parses every file, as at the start)."""
    with _LOCK:
        _LOADED.clear()
        _DAYS.clear()
        _VALUES.clear()


def load(folder: Path) -> list[Match]:
    files = sorted(Path(folder).glob("I[12]_[0-9][0-9][0-9][0-9].csv"))
    if not files:
        raise FootballError(f"no match archive in {folder}: run football_data update first")
    stamps = tuple((path.name, (stat := path.stat()).st_mtime_ns, stat.st_size) for path in files)
    key = str(Path(folder).resolve())
    with _LOCK:
        cached = _LOADED.get(key)
        if cached is not None and cached[0] == stamps:
            return list(cached[1])
        known = cached[2] if cached is not None else {}
        seasons = {}
        for path, stamp in zip(files, stamps):
            hit = known.get(path.name)
            seasons[path.name] = hit if hit is not None and hit[0] == stamp else (stamp, tuple(read_season(path)))
        matches = tuple(sorted((m for _, rows in seasons.values() for m in rows),
                               key=lambda m: (m.day, m.league, m.home)))
        _LOADED.pop(key, None)
        while len(_LOADED) >= MAX_FOLDERS:
            _LOADED.pop(next(iter(_LOADED)))
        _LOADED[key] = (stamps, matches, seasons)
        return list(matches)


def teams(matches: list[Match], league: str | None = None, season: str | None = None) -> list[str]:
    return sorted({name for m in matches if (league is None or m.league == league)
                   and (season is None or m.season == season) for name in (m.home, m.away)})


__all__ = ["Match", "Odds", "forget", "load", "read_season", "teams"]
