"""
The football archive's load (engine/domains/everyday/football/matches.py): 14 seasons of Serie A and B in the
2019+ football-data header (131 columns), written once to a temporary folder. Cold = nothing cached (a start-up or a
changed file), warm = the next tool call; status = football_data status (the load plus the fixtures).
"""

from __future__ import annotations

import random
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

PRICES = ("B365", "BFD", "BMGM", "BV", "BW", "CL", "LB", "PS", "Max", "Avg", "BFE")
STATS = ("HTHG", "HTAG", "HTR", "HS", "AS", "HST", "AST", "HF", "AF", "HC", "AC", "HY", "AY", "HR", "AR")
TEAMS = tuple(f"Team{n:02d}" for n in range(20))
_FOLDER: list[Path] = []


def _header() -> list[str]:
    head = ["Div", "Date", "Time", "HomeTeam", "AwayTeam", "FTHG", "FTAG", "FTR", *STATS]
    for close in ("", "C"):
        head += [f"{p}{close}{s}" for p in PRICES for s in "HDA"]
        head += [f"{p}{close}{g}2.5" for p in ("B365", "P", "Max", "Avg", "BFE") for g in "><"]
        head += [f"AH{close.lower() or ''}h"] + [f"{p}{close}AH{s}" for p in ("B365", "P", "Max", "Avg", "BFE")
                                                  for s in "HA"]
    return head


def _write(folder: Path) -> None:
    rng, head = random.Random(5), _header()
    for year in range(2013, 2027):
        code = f"{year % 100:02d}{(year + 1) % 100:02d}"
        for league in ("I1", "I2"):
            rows, day = [",".join(head)], date(year, 8, 20)
            for i, home in enumerate(TEAMS):
                for away in TEAMS[:i] + TEAMS[i + 1:]:
                    cells = [league, f"{day:%d/%m/%Y}", "15:00", home, away, str(rng.randint(0, 4)),
                             str(rng.randint(0, 4)), "D"]
                    cells += [str(rng.randint(0, 15)) for _ in STATS]
                    cells += [f"{rng.uniform(1.05, 9.0):.2f}" for _ in head[len(cells):]]
                    rows.append(",".join(cells))
                    day += timedelta(days=rng.choice((0, 0, 1)))
            (folder / f"{league}_{code}.csv").write_text("﻿" + "\n".join(rows) + "\n", encoding="utf-8")
    (folder / "fixtures.csv").write_text(",".join(h for h in head if h not in ("FTHG", "FTAG", "FTR")) + "\n")


def _folder() -> Path:
    if not _FOLDER:
        folder = Path(tempfile.mkdtemp(prefix="bench-football-"))
        _write(folder)
        _FOLDER.append(folder)
    return _FOLDER[0]


def _forget() -> None:
    from engine.domains.everyday.football import matches

    getattr(matches, "forget", lambda: None)()          # absent before the cache: every load is cold


def football_archive_cold() -> Callable[[], object]:
    from engine.domains.everyday.football import matches

    folder = _folder()

    def run():
        _forget()
        return matches.load(folder)
    return run


def football_archive_warm() -> Callable[[], object]:
    from engine.domains.everyday.football import matches

    folder = _folder()
    return lambda: matches.load(folder)


def football_status_warm() -> Callable[[], object]:
    from engine.domains.everyday.football import archive

    folder = _folder()
    return lambda: archive.status(folder, date(2026, 11, 22))


CASES: dict[str, Callable[[], Callable[[], object]]] = {
    "football_archive_cold": football_archive_cold, "football_archive_warm": football_archive_warm,
    "football_status_warm": football_status_warm}
