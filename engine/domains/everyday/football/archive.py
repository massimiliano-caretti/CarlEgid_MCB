"""
The archive on this computer and its refresh (football-data.co.uk, free, no key): the season files of Serie A (I1)
and Serie B (I2) and fixtures.csv, the next matches of every league with the bookmakers' current prices (refreshed by
the site a few times a week).

  season_code(day)        "2627" for any day from July 2026 to June 2027
  update(folder, ...)     downloads the current season (and the missing past ones) and the fixtures; atomic writes
  status(folder)          what is there: seasons, the last match played, the fixtures and how old they are
  fixtures(folder, ...)   the next matches of Serie A / B with their prices (Fixture)
"""

from __future__ import annotations

import asyncio
import csv
import io
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import httpx

from engine.core.platform.http_client import make_client
from engine.domains.everyday.football import LEAGUES, FootballError
from engine.domains.everyday.football.matches import _books, _day, load

SEASON_URL = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
FIXTURES_URL = "https://www.football-data.co.uk/fixtures.csv"
FIXTURES_FILE = "fixtures.csv"
FIRST_SEASON = 2013                      # 2013/14: the archive's start (the model looks back 3 years at most)
TIMEOUT_S = 60.0
MAX_BYTES = 8 * 1024 * 1024
USER_AGENT = "CarlEgid/1.0 (local assistant; football agent)"
TRANSPORT: httpx.AsyncBaseTransport | None = None      # tests replace it (no real network in tests)


def season_code(day: date) -> str:
    start = day.year if day.month >= 7 else day.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


@dataclass(frozen=True)
class Fixture:
    league: str
    day: date
    kickoff: str
    home: str
    away: str
    books: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def season(self) -> str:
        return season_code(self.day)


def _write(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _prepare(folder: Path) -> set[str]:
    """Creates the folder; the names of the files already there."""
    folder.mkdir(parents=True, exist_ok=True)
    return {p.name for p in folder.iterdir()}


async def _get(client: httpx.AsyncClient, url: str) -> bytes | None:
    response = await client.get(url)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    if len(response.content) > MAX_BYTES:
        raise FootballError(f"{url}: larger than {MAX_BYTES // 1024 // 1024} MB, not saved")
    return response.content


async def update(folder: Path, today: date | None = None, past: bool = True) -> dict:
    """The current season of both leagues, the past ones still missing (past=True) and the fixtures."""
    today = today or date.today()
    current = season_code(today)
    wanted = [current]
    if past:
        start = int(current[:2]) + 2000
        wanted += [f"{y % 100:02d}{(y + 1) % 100:02d}" for y in range(FIRST_SEASON, start)]
    present = await asyncio.to_thread(_prepare, folder)         # every file operation runs off the event loop
    written, missing, failed = [], [], []
    options = {"transport": TRANSPORT} if TRANSPORT is not None else {}
    async with make_client("online", timeout=TIMEOUT_S, follow_redirects=True, headers={"User-Agent": USER_AGENT},
                           **options) as client:
        for season in wanted:
            for league in LEAGUES:
                path = folder / f"{league}_{season}.csv"
                if season != current and path.name in present:
                    continue                              # a finished season never changes
                try:
                    data = await _get(client, SEASON_URL.format(season=season, league=league))
                except (httpx.HTTPError, FootballError) as exc:
                    failed.append(f"{path.name}: {exc}")
                    continue
                if data is None:
                    missing.append(path.name)
                    continue
                await asyncio.to_thread(_write, path, data)
                written.append(path.name)
        try:
            data = await _get(client, FIXTURES_URL)
            if data:
                await asyncio.to_thread(_write, folder / FIXTURES_FILE, data)
                written.append(FIXTURES_FILE)
        except (httpx.HTTPError, FootballError) as exc:
            failed.append(f"{FIXTURES_FILE}: {exc}")
    summary = await asyncio.to_thread(status, folder, today)       # the archive's load: off the event loop
    return {"written": written, "missing": missing, "failed": failed, "status": summary}


# football-data's league codes of the fixtures file (the pools coupon has foreign matches too: priced, not modelled)
FIXTURE_LEAGUES = {"I1": "Serie A", "I2": "Serie B", "E0": "Premier League", "E1": "Championship", "SP1": "La Liga",
                   "SP2": "La Liga 2", "D1": "Bundesliga", "D2": "2. Bundesliga", "F1": "Ligue 1", "F2": "Ligue 2",
                   "N1": "Eredivisie", "P1": "Primeira Liga", "B1": "Jupiler League", "T1": "Super Lig",
                   "G1": "Super League Greece", "SC0": "Scottish Premiership"}


def fixtures(folder: Path, leagues: tuple[str, ...] | None = tuple(LEAGUES), since: date | None = None) -> list[Fixture]:
    """The fixtures of these leagues (None: every league of the file)."""
    path = folder / FIXTURES_FILE
    if not path.exists():
        return []
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    found = []
    for row in csv.DictReader(io.StringIO(text)):
        league = (row.get("Div") or "").strip()
        if not league or (leagues is not None and league not in leagues):
            continue
        try:
            day = _day(row.get("Date") or "")
        except FootballError:
            continue
        if since is not None and day < since:
            continue
        home, away = (row.get("HomeTeam") or "").strip(), (row.get("AwayTeam") or "").strip()
        if home and away:
            found.append(Fixture(league, day, (row.get("Time") or "").strip(), home, away, _books(row)))
    return sorted(found, key=lambda f: (f.day, f.kickoff, f.league, f.home))


def status(folder: Path, today: date | None = None) -> dict:
    today = today or date.today()
    files = sorted(p.name for p in folder.glob("I[12]_*.csv")) if folder.is_dir() else []
    out: dict = {"folder": str(folder), "season_files": len(files), "current_season": season_code(today)}
    try:
        matches = load(folder)
        out["matches"] = len(matches)
        if matches:
            out["last_match"] = max(m.day for m in matches).isoformat()
            out["seasons"] = sorted({m.season for m in matches})
    except FootballError as exc:
        out["problem"] = str(exc)
    path = folder / FIXTURES_FILE
    if path.exists():
        upcoming = fixtures(folder, since=today)
        out["fixtures"] = len(upcoming)
        out["fixtures_age_hours"] = round((time.time() - path.stat().st_mtime) / 3600, 1)
        out["fixtures_downloaded"] = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="minutes")
    else:
        out["fixtures"] = 0
    return out


__all__ = ["FIXTURES_FILE", "Fixture", "fixtures", "season_code", "status", "update"]
