"""
The History tools' schemas are their real contract under strict argument validation
(engine/domains/humanities/history/tool_schemas.py): the call shapes the tools and their tests use pass, each
action's catalogue names what it requires, wrong shapes are refused before the tool runs.
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.history.tools import (
    GenealogyTool, HistoryCalendarTool, HistoryDocumentTextTool, HistoryMapTool, HistoryOfflineWikiTool,
    HistorySourcesTool, HistoryTimelineTool, HistoryValueTool)
from engine.tools.framework.arguments import tool_argument_check
from tests.unit.domains.humanities.history.test_history_engine import TREE


def _violations(tool, arguments) -> list[str]:
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (HistoryCalendarTool(), {"date": "2000-01-01", "to": ["hebrew", "julian"]}),
    (HistoryCalendarTool(), {"date": "44-03-15 BC", "from_calendar": "julian", "to": "gregorian jdn", "state": "uk"}),
    (HistoryCalendarTool(), {"date": 2299161, "from_calendar": "jdn"}),
    (HistoryCalendarTool(), {"date": [5784, 7, 1], "from_calendar": "hebrew"}),
    (HistoryValueTool(), {"method": "istat", "amount": 1000, "from_year": 1960}),
    (HistoryValueTool(), {"method": "lira_euro", "amount": "1000", "direction": "to_lire"}),
    (HistoryTimelineTool(), {"title": "Risorgimento", "formats": ["png", "csv"], "events": [
        {"title": "Spedizione dei Mille", "start": "1860-05-05", "source": "https://it.wikipedia.org/x"},
        {"title": "Roma capitale", "start": 1871}, {"title": "x", "start": {"year": 1500, "month": 3}}]}),
    (HistoryTimelineTool(), {"path": "t.json", "formats": ["csv"]}),
    (HistoryMapTool(), {"action": "snapshots"}),
    (HistoryMapTool(), {"action": "at", "year": 100, "lat": 45, "lon": 20}),
    (HistoryMapTool(), {"action": "map", "year": -100, "bbox": [5, 35, 20, 48]}),
    (GenealogyTool(), {"action": "chart", "path": "t.ged", "person": "Giuseppe"}),
    (GenealogyTool(), {"action": "write", "tree": TREE, "filename": "verdi"}),
    (HistoryDocumentTextTool(), {"path": "scan.png", "engine": "kraken", "languages": ["lat"], "pages": [1, 2]}),
    (HistorySourcesTool(), {"source": "wikipedia", "query": "Cavour", "lang": "it"}),
    (HistoryOfflineWikiTool(), {"query": "Cavour"}),
])
def test_real_call_shapes_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [
    (HistoryCalendarTool(), {}, "date"),
    (HistoryMapTool(), {"action": "at", "year": 100}, "lat"),
    (HistoryMapTool(), {"action": "map"}, "year"),
    (HistoryMapTool(), {"action": "polities", "year": 1500, "bbox": [1, 2, 3]}, "bbox"),
    (GenealogyTool(), {"action": "chart", "path": "t.ged"}, "person"),
    (GenealogyTool(), {"action": "write"}, "tree"),
    (HistoryTimelineTool(), {"formats": ["pdf"]}, "formats"),
    (HistorySourcesTool(), {"source": "google", "query": "x"}, "source"),
])
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    problems = _violations(tool, arguments)
    assert problems and any(field in problem for problem in problems)


def test_annotations():
    assert HistorySourcesTool().definition().annotations.open_world_hint is True
    assert HistoryCalendarTool().definition().annotations.open_world_hint is False
    assert HistoryMapTool().definition().annotations.read_only_hint is False             # map writes a PNG
