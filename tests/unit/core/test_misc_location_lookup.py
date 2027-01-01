"""D5: `location.lookup: auto | off` — off = no automatic request to the IP-geolocation services."""

from __future__ import annotations

import asyncio

import pytest

from engine.core.awareness import location_awareness
from engine.core.settings import LocationSettings, _build_settings


def _counting_collect(calls):
    async def collect(include_wifi=True):
        calls.append(include_wifi)
        return location_awareness.LocationReport(city="Rome", country="Italy", city_agreement=True)
    return collect


def test_default_is_auto_and_yaml_documents_it():
    assert _build_settings({}).location.lookup == "auto"
    assert _build_settings({"location": {"lookup": "off"}}).location.lookup == "off"
    from engine.core.settings import DEFAULT_CONFIG_PATH
    import yaml
    raw = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    assert raw["location"]["lookup"] == "auto"


@pytest.mark.asyncio
async def test_auto_looks_up_in_the_background(monkeypatch):
    calls = []
    monkeypatch.setattr(location_awareness, "collect_location", _counting_collect(calls))
    for awareness in (location_awareness.LocationAwareness(), location_awareness.LocationAwareness(LocationSettings())):
        awareness.refresh_in_background()                     # what the start-up warm-up does
        await asyncio.wait_for(awareness._refresh_task, 1)
        assert (await awareness.current()).city == "Rome"
    assert calls == [False, False]


@pytest.mark.asyncio
async def test_off_never_asks_the_ip_services_automatically(monkeypatch):
    calls = []
    monkeypatch.setattr(location_awareness, "collect_location", _counting_collect(calls))
    awareness = location_awareness.LocationAwareness(LocationSettings(lookup="off"))
    awareness.refresh_in_background()                         # start-up
    report = await awareness.current()                        # each turn (stale cache)
    await asyncio.sleep(0)
    assert calls == [] and awareness._refresh_task is None
    assert report.short() == "unknown" and report.city == ""  # weather/local time without a city
    # The explicit locate_me tool (force) still asks them
    assert (await awareness.current(force=True)).city == "Rome"
    assert calls == [False]
