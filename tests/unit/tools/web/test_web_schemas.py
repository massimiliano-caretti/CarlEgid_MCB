"""The web tools' schemas accept the calls models really make and refuse what run() cannot do."""

from __future__ import annotations

from engine.tools.framework.arguments import tool_argument_check
from engine.tools.web.browser import BrowserTool
from engine.tools.web.link_check import CheckLinksTool
from engine.tools.web.rss import ReadFeedTool
from engine.tools.web.science_databases import ScienceDbTool
from engine.tools.web.weather import WeatherTool
from engine.tools.web.web import DownloadFileTool, FetchWebpageTool, LookAtImageUrlTool, WebSearchTool


def violations(tool, arguments: dict) -> list[str]:
    return tool_argument_check(tool, arguments, True).violations


def test_recorded_calls_pass():
    assert violations(WebSearchTool(), {"query": "meteo Bologna", "kind": "news", "max_results": 10}) == []
    assert violations(FetchWebpageTool(), {"url": "https://example.org", "include_links": True}) == []
    assert violations(ReadFeedTool(), {"url": "https://example.org/feed", "limit": 5}) == []
    assert violations(WeatherTool(), {"place": "Oxford, UK", "days": 7, "chart": False,
                                      "variables": ["temperature", "precipitation", "precipitation_probability"]}) == []
    assert violations(LookAtImageUrlTool(), {"url": "https://example.org/cam.jpg", "question": "snow?"}) == []


def test_weather_accepts_the_variable_aliases_run_understands():
    # engine.integrations.weather.variables_of maps them; an enum on the items refused them
    assert violations(WeatherTool(), {"variables": ["rain", "temp", "clouds", "Wind"]}) == []
    assert violations(WeatherTool(), {}) == []                                       # "here", 3 days


def test_bounds_and_requirements():
    assert violations(CheckLinksTool(), {"urls": "https://example.org"}) == []      # one string -> a list
    assert violations(CheckLinksTool(), {}) != []
    assert violations(DownloadFileTool(), {}) != []
    assert violations(ScienceDbTool(), {"source": "simbad", "ra": 10.5, "dec": 41.2}) == []
    assert violations(ScienceDbTool(), {"source": "simbad", "ra": 400, "dec": 0}) != []   # run() refuses it too


def test_browser_catalogue_requires_each_actions_arguments():
    tool = BrowserTool()
    assert violations(tool, {"action": "open", "url": "example.org"}) == []
    assert violations(tool, {"action": "snapshot"}) == []
    assert violations(tool, {"action": "type", "ref": "e5", "text": "Bologna"}) == []
    assert any("url" in v for v in violations(tool, {"action": "open"}))
    assert any("ref" in v for v in violations(tool, {"action": "click"}))
    assert any("text" in v for v in violations(tool, {"action": "press"}))


def test_every_web_tool_declares_network_use():
    for tool_class in (WebSearchTool, FetchWebpageTool, DownloadFileTool, LookAtImageUrlTool, ReadFeedTool,
                       CheckLinksTool, ScienceDbTool, WeatherTool, BrowserTool):
        assert tool_class().definition().annotations.open_world_hint is True, tool_class.name
