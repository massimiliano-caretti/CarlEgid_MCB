"""
The `weather` tool (engine/tools/web/weather.py over engine/integrations/weather): a named place or "here" -> Open-Meteo ->
a compact table and, with chart: true, a PNG made by the tool. The case it fixes: the model searched the web, read a
weather page and retyped the hourly values into plotting scripts (lists of 19 vs 20 values, five failures).

  - parsing of a recorded Open-Meteo answer (units, local time zone, source line; a short value list padded, never
    shifted);
  - place search: the first geocoder match with its country, the other matches listed, a ", UK" hint honoured;
  - "here": the home place, else the location service's place (asked once only when location.lookup allows it,
    never with the lookup off), the coordinates hidden from a network user;
  - the chart file is produced in the chat's outputs folder (Pillow always; Matplotlib when installed);
  - keyword offering: weather phrases yes; "che tempo ci vuole", "temperatura della CPU", "venti euro",
    "pioggia di meteore", "previsioni di vendita" no; never a semantic extra;
  - a network failure says nothing was fetched; the online use is declared before every contact; the policy and
    the Geography agent's tool list.
No real network: engine.domains.humanities.geography.fetch_json is replaced.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

FIXTURES = Path(__file__).parents[3] / "fixtures"
FORECAST = json.loads((FIXTURES / "open_meteo_oxford.json").read_text(encoding="utf-8"))
GEOCODING = json.loads((FIXTURES / "open_meteo_geocoding_oxford.json").read_text(encoding="utf-8"))


def keyword_tools(text: str) -> set[str]:
    from engine.agents.tool_choice.tool_selector import KEYWORD_TOOLS
    return {name for pattern, names in KEYWORD_TOOLS if re.search(pattern, text.lower()) for name in names}


def context_for(services, restricted=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    return ToolContext(conversation_id="weather-chat", model_name="test-model", services=services, emit=emit,
                       restricted=restricted)


def statuses(events):
    return [e.data.get("text", "") for e in events if e.type == "status"]


@pytest.fixture
def weather_services(services, tmp_path, monkeypatch):
    """No home place, no GeoNames file: the geocoder path."""
    monkeypatch.setattr(services.settings.astronomy, "latitude", None)
    monkeypatch.setattr(services.settings.astronomy, "longitude", None)
    monkeypatch.setattr(services.settings.geography, "geonames_file", str(tmp_path / "missing.txt"))
    return services


def fake_fetch(monkeypatch, events=None, fail=False):
    import engine.domains.humanities.geography as geography

    calls = []

    async def fetch(url, max_bytes=None):
        calls.append((url, list(statuses(events or []))))
        if fail:
            raise geography.GeographyError("connection refused")
        return GEOCODING if "geocoding" in url else FORECAST

    monkeypatch.setattr(geography, "fetch_json", fetch)
    return calls


def run(arguments, context):
    from engine.tools.web.weather import WeatherTool
    return asyncio.run(WeatherTool().run(arguments, context))


# --------------------------------------------------------------------------- #
# Parsing and table
# --------------------------------------------------------------------------- #

def test_parse_recorded_answer_pads_short_lists():
    from engine.integrations.weather import parse_forecast

    forecast = parse_forecast(FORECAST)
    assert forecast.timezone == "Europe/London" and len(forecast.times) == 48
    assert all(len(values) == 48 for values in forecast.hourly.values())
    assert forecast.hourly["precipitation_probability"][-1] is None            # padded at the end, not shifted
    assert forecast.hourly["precipitation_probability"][15] == FORECAST["hourly"]["precipitation_probability"][15]
    assert forecast.hourly_units["temperature"] == "°C" and forecast.daily[0]["date"] == "2026-10-11"


def test_table_states_units_time_zone_and_starts_now():
    from engine.integrations.weather import DEFAULT_VARIABLES, parse_forecast, table

    text = table(parse_forecast(FORECAST), list(DEFAULT_VARIABLES), 0)
    assert "Europe/London, UTC+01:00" in text and "temp °C" in text and "wind km/h" in text
    assert "Now (2026-10-11 15:00): temp 13.9" in text and "sky moderate drizzle" not in text
    assert "Daily:" in text and "2026-10-12" in text and "slight rain" in text
    hourly = text.split("Hourly")[1]
    assert "2026-10-11 14:00" not in hourly and "2026-10-11 15:00" in hourly    # past hours of today left out
    assert "every hour" in hourly and ("WSW" in hourly or " SW" in hourly)


def test_hourly_step_keeps_the_table_short():
    from engine.integrations.weather import MAX_HOURLY_ROWS, hourly_step

    assert hourly_step(72) == 1 and hourly_step(168) == 3 and hourly_step(384) == 6
    assert all(n / hourly_step(n) <= MAX_HOURLY_ROWS for n in (24, 100, 168, 384, 2592))


def test_variables_and_days_validated():
    from engine.integrations.weather import WeatherError, clamp_days, variables_of

    assert variables_of(["temp", "pioggia", "umidità"]) == ["temperature", "precipitation", "humidity"]
    with pytest.raises(WeatherError):
        variables_of(["pollen"])
    assert clamp_days(40, 200) == (16, 92) and clamp_days(None, None) == (3, 0)


def test_error_answer_is_reported():
    from engine.integrations.weather import WeatherError, parse_forecast

    with pytest.raises(WeatherError, match="Latitude must be"):
        parse_forecast({"error": True, "reason": "Latitude must be in range of -90 to 90°."})


# --------------------------------------------------------------------------- #
# Place
# --------------------------------------------------------------------------- #

def test_ambiguous_name_first_match_with_country_and_alternatives(weather_services, monkeypatch):
    events = []
    calls = fake_fetch(monkeypatch, events)
    result = run({"place": "Oxford"}, context_for(weather_services, events=events))
    assert result.ok, result.output
    assert result.output.startswith("Weather for Oxford, England, United Kingdom (lat 51.7522, lon -1.2560, 72 m)")
    assert "Oxford (Mississippi, United States)" in result.output and "Nova Scotia" in result.output
    assert "found by the Open-Meteo geocoder" in result.output
    assert "open-meteo.com" in result.output and "CC BY 4.0" in result.output
    assert "geocoding-api.open-meteo.com/v1/search?name=Oxford" in calls[0][0]
    assert "latitude=51.7522&longitude=-1.2560" in calls[1][0] and "past_days=0" in calls[1][0]
    assert any("geocoding" in s for s in calls[0][1])                       # declared before each contact
    assert any("Open-Meteo (weather" in s for s in calls[1][1])
    assert not [e for e in events if e.type == "permission_request"]


def test_country_hint_chooses_the_match(weather_services, monkeypatch):
    calls = fake_fetch(monkeypatch)
    result = run({"place": "Oxford, USA"}, context_for(weather_services))
    assert result.ok and "Oxford, Mississippi, United States" in result.output
    assert "name=Oxford&" in calls[0][0]                                 # the hint is not sent to the geocoder


def test_unknown_place(weather_services, monkeypatch):
    import engine.domains.humanities.geography as geography

    async def fetch(url, max_bytes=None):
        return {"generationtime_ms": 0.2}

    monkeypatch.setattr(geography, "fetch_json", fetch)
    result = run({"place": "Xyzzyville"}, context_for(weather_services))
    assert not result.ok and "no place called 'Xyzzyville'" in result.output


def test_offline_geonames_file_used_first(weather_services, monkeypatch, tmp_path):
    row = ["3181928", "Bologna", "Bologna", "Bolonia,Bologne", "44.49381", "11.33875", "P", "PPLA", "IT", "", "05",
           "BO", "", "", "366133", "", "54", "Europe/Rome", "2024-01-01"]
    names = tmp_path / "cities.txt"
    names.write_text("\t".join(row) + "\n", encoding="utf-8")
    monkeypatch.setattr(weather_services.settings.geography, "geonames_file", str(names))
    calls = fake_fetch(monkeypatch)
    result = run({"place": "Bologna"}, context_for(weather_services))
    assert result.ok and "offline GeoNames file" in result.output
    assert len(calls) == 1 and "geocoding" not in calls[0][0]               # the name never left the computer


class FakeLocation:
    def __init__(self, report=None, lookup=True):
        self._report, self.automatic_lookup, self.asked = None, lookup, 0
        self._next = report

    async def current(self, force=False, include_wifi=False):
        assert not include_wifi
        self.asked += 1
        self._report = self._next
        return self._report


def _report():
    return SimpleNamespace(latitude=51.7520, longitude=-1.2577, city="Oxford", country="United Kingdom")


def test_here_uses_the_location_service(weather_services, monkeypatch):
    weather_services.location = FakeLocation(_report())
    calls = fake_fetch(monkeypatch)
    result = run({"place": "qui", "chart": False}, context_for(weather_services))
    assert result.ok and weather_services.location.asked == 1
    assert "Oxford, United Kingdom (lat 51.7520" in result.output and "public IP" in result.output
    assert len(calls) == 1 and "latitude=51.7520" in calls[0][0]


def test_here_with_lookup_off_asks_for_the_place(weather_services, monkeypatch):
    weather_services.location = FakeLocation(_report(), lookup=False)
    calls = fake_fetch(monkeypatch)
    result = run({}, context_for(weather_services))
    assert not result.ok and "location.lookup" in result.output and "place name" in result.output
    assert weather_services.location.asked == 0 and calls == []


def test_here_home_place_first(weather_services, monkeypatch):
    monkeypatch.setattr(weather_services.settings.astronomy, "latitude", 44.49)
    monkeypatch.setattr(weather_services.settings.astronomy, "longitude", 11.34)
    weather_services.location = FakeLocation(_report())
    fake_fetch(monkeypatch)
    result = run({"place": "here"}, context_for(weather_services))
    assert result.ok and "home place of Settings" in result.output and weather_services.location.asked == 0


def test_network_user_gets_no_coordinates_and_no_fresh_lookup(weather_services, monkeypatch):
    location = FakeLocation(_report())
    location._report = _report()                                           # already known
    weather_services.location = location
    fake_fetch(monkeypatch)
    result = run({"place": "here"}, context_for(weather_services, restricted=True))
    assert result.ok and "lat " not in result.output.splitlines()[0] and location.asked == 0


# --------------------------------------------------------------------------- #
# Chart, failures
# --------------------------------------------------------------------------- #

def test_chart_file_produced_in_outputs(weather_services, monkeypatch):
    pytest.importorskip("PIL")
    fake_fetch(monkeypatch)
    context = context_for(weather_services)
    result = run({"place": "Oxford, UK", "chart": True,
                  "variables": ["temperature", "precipitation", "wind", "humidity"]}, context)
    assert result.ok and len(result.files) == 1
    chart = result.files[0]
    assert chart.parent == context.workspace / "outputs" and chart.suffix == ".png" and chart.stat().st_size > 1000
    assert chart.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and str(chart) in result.output
    again = run({"place": "Oxford, UK", "chart": True}, context)
    assert again.files[0] != chart and chart.exists()                       # never overwritten


def test_pillow_chart_has_one_panel_per_variable(tmp_path, monkeypatch):
    pytest.importorskip("PIL")
    from PIL import Image

    import engine.integrations.weather as weather

    forecast = weather.parse_forecast(FORECAST)
    two = weather._draw_pillow(forecast, ["temperature", "wind"], "t", tmp_path / "two.png", 800)
    four = weather._draw_pillow(forecast, ["temperature", "wind", "humidity", "precipitation"], "t",
                                tmp_path / "four.png", 800)
    assert Image.open(four).height > Image.open(two).height


def test_matplotlib_chart_when_installed(tmp_path):
    pytest.importorskip("matplotlib")
    import engine.integrations.weather as weather

    target = weather.draw_chart(weather.parse_forecast(FORECAST), ["temperature", "precipitation"], "t",
                                tmp_path / "m.png")
    assert target.read_bytes()[:4] == b"\x89PNG"


def test_only_table_variables_cannot_be_drawn(weather_services, monkeypatch):
    fake_fetch(monkeypatch)
    result = run({"place": "Oxford", "chart": True, "variables": ["wind_direction"]},
                 context_for(weather_services))
    assert result.ok and "Chart not drawn" in result.output and result.files == []


def test_network_failure_message(weather_services, monkeypatch):
    fake_fetch(monkeypatch, fail=True)
    result = run({"latitude": 51.75, "longitude": -1.26}, context_for(weather_services))
    assert not result.ok and "Open-Meteo not reached" in result.output
    assert "do not estimate the weather from memory" in result.output


# --------------------------------------------------------------------------- #
# Offering, policy, Geography agent
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", [
    "voglio sapere con un grafico la temperatura la pioggia il vento e l'umidità qui",
    "che tempo fa a Bologna", "che tempo farà domani?", "meteo di domani", "previsioni del tempo per il weekend",
    "domani piove?", "che temperatura c'è a Roma?", "temperatura esterna", "what's the weather like in Oxford",
    "will it rain tomorrow", "how windy is it in Leeds", "humidity in London today", "wetter in Berlin",
    # the owner, 2026-10-24: the weather never offered, "il tempo" read as the computer's temperature
    "che mi dici del tempo da queste parti oggi ?", "comè allora il tempo questa mattina da queste parti mi fai un resoconto",
    "com'è il tempo fuori?", "come sarà il tempo domani a Pisa", "il tempo stasera qui",
])
def test_offered_on_weather_phrases(text):
    assert "weather" in keyword_tools(text)


@pytest.mark.parametrize("text", [
    "che tempo ci vuole per arrivare a Pisa", "dimmi la temperatura della CPU", "temperatura della gpu in idle",
    "la cpu ha una temperatura in salita", "costa venti euro", "pioggia di meteore delle Perseidi",
    "previsioni di vendita per il 2027", "forecast the sales with ARIMA", "wind down the server", "il tempo di cottura",
    "non ho tempo oggi", "quanto tempo ci vuole domani per finire", "il tempo libero di oggi", "ho poco tempo stasera",
    "il tempo di risposta oggi è lento", "più tempo domani",
])
def test_not_offered_on_near_misses(text):
    assert "weather" not in keyword_tools(text)


def test_keyword_only_and_policy():
    from engine.agents.tool_choice.tool_selector import KEYWORD_ONLY_TOOLS
    from engine.core.settings import get_settings
    from engine.tools.framework.registry import default_tools

    assert "weather" in KEYWORD_ONLY_TOOLS                                  # never a semantic extra
    tool = next(t for t in default_tools() if t.name == "weather")
    assert tool.read_only and "open-meteo.com" in tool.description.lower() and "ONLINE" in tool.description
    permissions = get_settings().agent.permissions
    assert permissions["weather"] == permissions["web_search"] == permissions["fetch_webpage"]


def test_geography_agent_has_it_within_the_cap():
    from engine.domains.framework import registry

    agent = registry.get("geography")
    assert "weather" in agent.tools
    assert len(agent.tools) + len(agent.agent_tools) <= registry.MAX_AGENT_TOOLS
