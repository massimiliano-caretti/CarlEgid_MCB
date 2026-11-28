"""
The archive's load is cached on the files' (name, mtime, size) and parsed fast, with the same values bit for bit: the
digests below were taken with the parser before the change (G:001.0445) on the fixture of archive_fixture.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import threading
from datetime import date

import httpx

from engine.domains.everyday.football import archive, learned, matches, model, slip
from engine.domains.everyday.football.features import Archive
from tests.unit.domains.everyday.football import archive_fixture

MATCHES_DIGEST = "243200b104f63533"
FORECAST_DIGEST = "6c5c3c3a91a3a4c9"


def _digest(value) -> str:
    return hashlib.sha256(repr(value).encode()).hexdigest()[:16]


def _matches(found) -> list:
    return [(m, sorted(m.books.items())) for m in found]


def _forecast(found) -> list:
    ratings = model.fit(found, date(2026, 6, 1), ridge=0.5)
    table = [ratings.base, sorted(ratings.home.items()), sorted(ratings.attack.items()),
             sorted(ratings.defence.items()), ratings.rho, ratings.matches]
    arch = Archive(found)
    for home, away in (("Inter", "Lecce"), ("Bénévent", "Milan"), ("Roma", "Cesena")):
        one = slip.analyse(arch, ratings, learned.DEFAULT, "I1", date(2026, 6, 1), home, away,
                           {"average": {"1": 2.1, "X": 3.3, "2": 3.6}})
        table.append((one.lam, one.mu, sorted(one.probabilities.items()), one.top_scores, one.offers))
    return table


def test_the_parsed_archive_and_the_forecasts_are_the_same_as_before(tmp_path):
    found = matches.load(archive_fixture.write(tmp_path))
    assert len(found) > 300
    assert _digest(_matches(found)) == MATCHES_DIGEST
    assert _digest(_forecast(found)) == FORECAST_DIGEST


def test_a_second_load_comes_from_the_cache_and_a_changed_file_is_read_again(tmp_path):
    folder = archive_fixture.write(tmp_path, seasons=2)
    first = matches.load(folder)
    again = matches.load(folder)
    assert again == first and again is not first and again[0] is first[0]      # same objects, a fresh list
    target = sorted(folder.glob("I1_*.csv"))[-1]
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    target.write_text("\n".join(lines[:-6]) + "\n", encoding="utf-8")         # fewer matches, maybe the same mtime
    stat = target.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    changed = matches.load(folder)
    assert len(changed) < len(first)
    (folder / "I2_2627.csv").write_text(lines[0] + "\n", encoding="utf-8")   # a new file
    assert len(matches.load(folder)) == len(changed)


def test_status_runs_off_the_event_loop(tmp_path, monkeypatch):
    from engine.domains.everyday.football import tools

    folder = archive_fixture.write(tmp_path, seasons=1)
    threads = []
    real = archive.status

    def spy(*args, **kwargs):
        threads.append(threading.current_thread() is threading.main_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(archive, "status", spy)
    monkeypatch.setattr(tools, "archive_folder", lambda settings: folder)
    monkeypatch.setattr(tools, "finish", lambda context, text, *rest: text)
    tool = tools.FootballDataTool()
    asyncio.run(tool.act({"action": "status"}, object.__new__(_Context)))
    asyncio.run(tool.act({"action": "fixtures"}, object.__new__(_Context)))
    assert threads == [False, False]


def test_the_update_does_its_file_work_off_the_event_loop(tmp_path, monkeypatch):
    threads = []
    for name in ("_prepare", "_write", "status"):
        real = getattr(archive, name)

        def spy(*args, _real=real, **kwargs):
            threads.append(threading.current_thread() is threading.main_thread())
            return _real(*args, **kwargs)

        monkeypatch.setattr(archive, name, spy)

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="Div,Date,HomeTeam,AwayTeam\n")

    monkeypatch.setattr(archive, "TRANSPORT", httpx.MockTransport(answer))
    (tmp_path / "I1_2425.csv").write_text("kept\n", encoding="utf-8")         # a finished season: not downloaded
    result = asyncio.run(archive.update(tmp_path, date(2026, 11, 8)))
    assert "I1_2425.csv" not in result["written"] and "I2_2425.csv" in result["written"]
    assert (tmp_path / "I1_2425.csv").read_text(encoding="utf-8") == "kept\n"
    assert len(threads) == len(result["written"]) + 2 and not any(threads)


class _Context:
    services = type("S", (), {"settings": None})()
