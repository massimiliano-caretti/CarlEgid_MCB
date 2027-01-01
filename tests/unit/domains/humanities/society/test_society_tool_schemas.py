"""
The Society & Culture tools' schemas are their real contract under strict argument validation
(engine/domains/humanities/society/tool_schemas.py): the call shapes the tools accept pass (a list may come as one
comma-separated string, the action defaults as in run()), each action's catalogue names what it requires, wrong
shapes are refused before the tool runs.
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.society.tools import (
    MediaCheckTool, NewsArticleTool, NewsCompareTool, NewsDigestTool, NewsHeadlinesTool, NewsPersonalTool,
    NewsShareTool, NewsSourcesTool, StrikesCalendarTool)
from engine.tools.framework.arguments import tool_argument_check


def _violations(tool, arguments) -> list[str]:
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (NewsDigestTool(), {}),
    (NewsDigestTool(), {"topics": "politica, economia", "save": ["md", "spoken"], "hours": 12}),
    (NewsDigestTool(), {"period": "week", "local_only": True}),
    (NewsCompareTool(), {"query": "Nobel pace"}),
    (NewsCompareTool(), {"story": 2}),
    (NewsArticleTool(), {"url": "https://example.org/a", "save": True}),
    (NewsSourcesTool(), {}),
    (NewsSourcesTool(), {"action": "add", "name": "Local", "url": "https://example.org/rss", "local": True}),
    (NewsSourcesTool(), {"action": "import_opml", "path": "feeds.opml"}),
    (NewsPersonalTool(), {"action": "follow", "value": "economia"}),
    (NewsPersonalTool(), {"action": "save", "url": "https://example.org/a", "title": "A"}),
    (NewsPersonalTool(), {"action": "clear_history"}),
    (StrikesCalendarTool(), {"region": "Lombardia", "days": "14", "save_ics": True}),
    (MediaCheckTool(), {"kind": "URL", "text": "http://examp1e.org"}),
    (MediaCheckTool(), {"text": "Your parcel is waiting: pay 1 EUR at http://x.co"}),
    (NewsShareTool(), {"channel": "telegram", "text": "digest"}),
    (NewsHeadlinesTool(), {"source": "ANSA", "limit": 5}),
])
def test_real_call_shapes_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [
    (NewsArticleTool(), {}, "url"),
    (NewsSourcesTool(), {"action": "add", "name": "x"}, "url"),
    (NewsSourcesTool(), {"action": "remove"}, "name"),
    (NewsPersonalTool(), {"action": "mute"}, "value"),
    (NewsDigestTool(), {"save": ["pdf"]}, "save"),
    (NewsShareTool(), {"channel": "whatsapp", "text": "x"}, "channel"),
    (MediaCheckTool(), {"kind": "url"}, "text"),
])
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    problems = _violations(tool, arguments)
    assert problems and any(field in problem for problem in problems)


def test_annotations_state_the_network_and_the_deletions():
    assert MediaCheckTool().definition().annotations.open_world_hint is False
    assert NewsHeadlinesTool().definition().annotations.open_world_hint is True
    assert NewsPersonalTool().definition().annotations.destructive_hint is True        # clear_history, unsave
    assert NewsArticleTool().definition().annotations.read_only_hint is False          # reading history, save
