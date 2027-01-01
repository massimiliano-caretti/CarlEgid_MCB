"""The football agent's tools inside a test CarlEgid: the archive status, the slip from fixtures and from matches."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from engine.domains.everyday.football import archive_folder
from engine.domains.everyday.football.tools import FootballDataTool, FootballSlipTool, _CACHE
from tests.unit.domains.everyday.football.test_football_engine import HEADER, _season


def _context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    chat = services.conversations.create_conversation()["id"]
    return ToolContext(conversation_id=chat, model_name="m", services=services, emit=emit, interactive=True)


def _archive(services):
    folder = archive_folder(services.settings)
    folder.mkdir(parents=True, exist_ok=True)
    this_year = date.today().year
    for n, year in enumerate(range(this_year - 4, this_year)):
        code = f"{year % 100:02d}{(year + 1) % 100:02d}"
        (folder / f"I1_{code}.csv").write_text("\n".join([HEADER, *_season("I1", date(year, 8, 20), n)]) + "\n")
    soon = date.today() + timedelta(days=2)
    (folder / "fixtures.csv").write_text(
        HEADER.replace(",FTHG,FTAG,FTR,HST,AST", "") + f"\nI1,{soon:%d/%m/%Y},20:45,Inter,Lecce,1.5,4.2,7.0,1.7,2.1,"
        "1.6,4.4,7.5,1.7,4.0,6.5\n" + f"I1,{soon:%d/%m/%Y},18:00,Milan,Inter,2.6,3.4,2.7,1.9,1.9,2.7,3.5,2.8,2.6,3.3,2.7\n")
    _CACHE.clear()
    return folder


def test_status_and_fixtures(services):
    _archive(services)
    context = _context(services)
    result = asyncio.run(FootballDataTool().run({"action": "status"}, context))
    assert result.ok and '"fixtures": 2' in result.output
    result = asyncio.run(FootballDataTool().run({"action": "fixtures", "league": "I1"}, context))
    assert result.ok and "Lecce" in result.output


def test_the_slip_of_the_next_fixtures_and_of_named_matches(services):
    _archive(services)
    context = _context(services)
    result = asyncio.run(FootballSlipTool().run({"league": "I1", "mode": "probability", "size": 2}, context))
    assert result.ok, result.output
    assert "Inter - Lecce" in result.output and "Milan - Inter" in result.output and "DISCLAIMER" in result.output
    assert result.output.startswith("Present THIS slip as it is")           # the model keeps the computed picks
    assert result.files and result.files[0].read_text().startswith("# Football slip analysis")   # and the chat shows it
    named = asyncio.run(FootballSlipTool().run({"matches": [
        {"home": "l'Inter", "away": "Lecce", "odds": {"mybook": {"1": 1.9, "X": 3.5, "2": 5.0}},
         "news": {"away": {"attack_missing": 0.3}, "news_after_prices": True}}], "mode": "value"}, context))
    assert named.ok, named.output
    assert "mybook" in named.output and "away attack missing" in named.output
    wrong = asyncio.run(FootballSlipTool().run({"matches": [{"home": "Real Madrid", "away": "Inter"}]}, context))
    assert not wrong.ok and "not in the archive" in wrong.output


def test_the_totocalcio_coupon(services):
    from engine.domains.everyday.football.tools import FootballPoolsTool

    _archive(services)
    context = _context(services)
    fixed = [{"home": "Inter", "away": "Lecce"}, {"home": "Milan", "away": "Inter"}]
    fixed += [{"home": f"H{i}", "away": f"A{i}", "odds": {"1": 2.0, "X": 3.3, "2": 3.8}} for i in range(6)]
    optional = [{"home": f"O{i}", "away": f"P{i}", "odds": {"1": 1.3 + 0.2 * i, "X": 4.5, "2": 8.0}} for i in range(8)]
    result = asyncio.run(FootballPoolsTool().run({"fixed": fixed, "optional": optional, "formula": "13"}, context))
    assert result.ok, result.output
    assert "13 of 13 right" in result.output and "Formula Tre" in result.output and result.files
    assert "| 9 | O0 - P0" in result.output and "| 16 |" not in result.output.split("## Every formula")[0]  # the 5 likeliest
    missing = asyncio.run(FootballPoolsTool().run({"fixed": [{"home": "X", "away": "Y"}] * 8,
                                                   "optional": optional}, context))
    assert not missing.ok and "web_search" in missing.output
