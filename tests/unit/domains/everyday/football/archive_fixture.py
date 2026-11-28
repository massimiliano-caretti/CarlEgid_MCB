"""
A season archive with the shapes the real football-data files have (the old header with BbAv, the 2019+ header with
closing and per-book prices, two- and four-digit years, Latin-1 names, unplayed and broken rows, blank and odd
cells), deterministic, for the tests that compare the parsed values bit for bit.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

OLD = ("Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HST,AST,B365H,B365D,B365A,BbAvH,BbAvD,BbAvA,BbAv>2.5,BbAv<2.5,"
       "PSH,PSD,PSA,BbMxH")
NEW = ("Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HS,AS,HST,AST,B365H,B365D,B365A,PSH,PSD,PSA,MaxH,MaxD,MaxA,"
       "AvgH,AvgD,AvgA,BFEH,BFED,BFEA,B365>2.5,B365<2.5,P>2.5,P<2.5,Max>2.5,Max<2.5,Avg>2.5,Avg<2.5,BFE>2.5,BFE<2.5,"
       "B365CH,B365CD,B365CA,PSCH,PSCD,PSCA,AvgCH,AvgCD,AvgCA,AvgC>2.5,AvgC<2.5")
TEAMS = ("Inter", "Milan", "Roma", "Lazio", "Empoli", "Lecce", "Cesena", "Bénévent")
ODD_CELLS = ("", " 2.10 ", "nan", "1.0", "0.95", "abc", "1e1")


def _price(rng: random.Random) -> str:
    roll = rng.random()
    if roll < 0.06:
        return rng.choice(ODD_CELLS)
    return f"{rng.uniform(1.05, 9.0):.2f}" if roll < 0.9 else str(rng.choice((2, 3, 4)))


def _row(rng: random.Random, header: str, league: str, day: date, home: str, away: str, short_year: bool) -> str:
    cells = []
    for name in header.split(","):
        if name == "Div":
            cells.append(league)
        elif name == "Date":
            cells.append(f"{day:%d/%m/%y}" if short_year else f"{day:%d/%m/%Y}")
        elif name == "Time":
            cells.append("15:00")
        elif name == "HomeTeam":
            cells.append(home)
        elif name == "AwayTeam":
            cells.append(away)
        elif name in ("FTHG", "FTAG"):
            cells.append(str(rng.choice((0, 0, 1, 1, 1, 2, 2, 3, 4))))
        elif name in ("HS", "AS", "HST", "AST"):
            cells.append(rng.choice(("", str(rng.randint(0, 12)), str(rng.randint(0, 12)))))
        elif name == "FTR":
            cells.append("X")
        else:
            cells.append(_price(rng))
    return ",".join(cells)


def _season(rng: random.Random, header: str, league: str, start: date, short_year: bool) -> list[str]:
    rows, day = [header], start
    for leg in range(2):
        for i, home in enumerate(TEAMS):
            for away in TEAMS[i + 1:]:
                h, a = (home, away) if leg == 0 else (away, home)
                rows.append(_row(rng, header, league, day, h, a, short_year))
                day += timedelta(days=rng.choice((0, 1, 1, 2)))
    rows.append(f"{league},{day:%d/%m/%Y},Roma,Lazio" + "," * (header.count(",") - 3))     # not played yet
    rows.append(f"{league},31/02/2020,Roma,Lazio,1,0")                                    # a broken date, short row
    rows.append("")
    return rows


def write(folder: Path, seasons: int = 6, seed: int = 11) -> Path:
    """Serie A and B, `seasons` seasons ending 2025/26; the older half in the old header and Latin-1."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    for n, year in enumerate(range(2026 - seasons, 2026)):
        old = n < seasons // 2
        code = f"{year % 100:02d}{(year + 1) % 100:02d}"
        for league in ("I1", "I2"):
            text = "\n".join(_season(rng, OLD if old else NEW, league, date(year, 8, 20), short_year=old and n % 2 == 0))
            data = text.encode("latin-1") if old else ("﻿" + text).encode("utf-8")
            (folder / f"{league}_{code}.csv").write_bytes(data)
    return folder


__all__ = ["write"]
