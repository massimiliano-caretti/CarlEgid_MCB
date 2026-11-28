"""
Regression tests of the everyday defects fixed in the review of 2026-10-29: soil reports with Italian decimals and
units, the Italian "camera" (a room) in Home Assistant names, an unknown area in ha_state, the wind column of a
station export, legal zeros in agri_compute, Pl@ntNet in the chat's language.
"""

from __future__ import annotations

import pytest

from tests.unit.domains.everyday.agriculture.test_agriculture_agent import context_for, run
from tests.unit.domains.everyday.homeassistant.test_homeassistant_tools import (  # noqa: F401  (fixtures)
    fake_ha, ha, make_context, run_tool, tool)


def test_soil_report_italian_decimals_and_units_not_labels():
    from engine.domains.everyday.agriculture.soil import read_report

    found = read_report(text="pH 7,8\nSostanza organica 2,1 %\nCalcio scambiabile 2500 mg/kg\nSodio 30 mg/kg\n"
                             "Magnesio scambiabile 150 mg/kg\n")
    assert found["ph"]["value"] == 7.8 and found["organic_matter_pct"]["value"] == 2.1
    assert found["ca"]["value"] == 2500 and found["na"]["value"] == 30 and found["mg"]["value"] == 150
    csv = read_report(text="parametro;valore;unità\npH;7,8;\nCalcio scambiabile (mg/kg);2500;\nSodio;30;mg/kg\n")
    assert csv["ph"]["value"] == 7.8 and "mg" not in csv and csv["ca"]["value"] == 2500
    comma = read_report(text="parameter,value,unit\npH,7,8,\nSand,40,%\n")
    assert comma["ph"]["value"] == 7.8 and comma["sand_pct"]["value"] == 40


def test_italian_camera_is_a_room_when_a_device_word_is_there():
    from engine.domains.everyday.homeassistant.home import Home

    home = Home.build([{"entity_id": "light.camera", "state": "off", "attributes": {"friendly_name": "Luce camera"}},
                       {"entity_id": "camera.ingresso", "state": "idle", "attributes": {"friendly_name": "Ingresso"}}])
    result = home.resolve("la luce della camera")
    assert [e.entity_id for e in result.entities] == ["light.camera"] and not result.ambiguous
    assert home.find_domain("mostra la camera")[0] == "camera" and home.find_domain("telecamera")[0] == "camera"


def test_ha_state_unknown_area_is_not_the_whole_home(ha, fake_ha):  # noqa: F811
    context, events = make_context(ha)
    result = run_tool(tool("ha_state"), {"area": "Swimming Pool"}, context, events, ha, None)
    assert not result.ok and "nothing matches" in result.output
    known = run_tool(tool("ha_state"), {"area": "Living Room"}, context, events, ha, None)
    assert known.ok and "light.living_room_ceiling" in known.output and "light.kitchen" not in known.output
    by_domain = run_tool(tool("ha_state"), {"domain": "lock"}, context, events, ha, None)
    assert by_domain.ok and "lock.front_door" in by_domain.output


def test_station_wind_column_is_the_speed(tmp_path):
    from engine.domains.everyday.agriculture import weather

    lines = ["Date;Time;Temp (C);Wind Chill (C);Wind;Speed (m/s)"]
    lines += [f"2026-10-01;{h:02d}:00;{10 + h % 5};{8 + h % 5};NNW;3" for h in range(24)]
    path = tmp_path / "station.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = weather.read_station(path)
    assert result["columns"]["wind"].startswith("Speed (m/s)")
    chill = tmp_path / "chill.csv"
    chill.write_text("Date;Time;Temp (C);Wind Chill (C);Wind Speed (m/s)\n"
                     + "".join(f"2026-10-01;{h:02d}:00;10;8;2\n" for h in range(24)), encoding="utf-8")
    assert weather.read_station(chill)["columns"]["wind"].startswith("Wind Speed")


def test_compute_keeps_legal_zeros(services, monkeypatch, tmp_path):
    from engine.domains.everyday.agriculture import et0, water, wine
    from engine.domains.everyday.agriculture.tools.compute import _compute

    seen = {}
    monkeypatch.setattr(et0, "soil_heat_flux_monthly", lambda tmean, prev, nxt: seen.setdefault("tmean", tmean) * 0)
    monkeypatch.setattr(water, "water_balance", lambda *a, **k: seen.setdefault("trigger", a[8]) and {})
    context = context_for(services)
    _compute("et0", {"tmax": 6, "tmin": -2, "tmean": 0, "latitude": 45, "t_previous_month": 1, "date": "2026-01-15"},
             context, tmp_path)
    assert seen["tmean"] == 0
    _compute("water_balance", {"days": [], "crop": "vine", "trigger_fraction_of_raw": 0}, context, tmp_path)
    assert seen["trigger"] == 0
    must, _ = _compute("must", {"brix": 20, "non_sugar_brix": 0}, context, tmp_path)
    assert must == wine.must(20.0, non_sugar_brix=0.0) and must != wine.must(20.0)


@pytest.mark.parametrize("language, expected", [("it", "it"), ("fr-FR", "fr"), ("", "en")])
def test_plantnet_names_in_the_chat_language(services, monkeypatch, tmp_path, language, expected):
    from PIL import Image

    import engine.domains.everyday.agriculture.identify as identify
    from engine.domains.everyday.agriculture.tools import AgriPlantNetTool

    photo = tmp_path / "leaf.jpg"
    Image.new("RGB", (16, 16)).save(photo)
    asked = []

    async def fake_plantnet(path, key, organ, project, lang, top_k, timeout=60.0, url_template=""):
        asked.append(lang)
        return [{"label": "Olea europaea", "confidence": 0.9}]

    monkeypatch.setattr(identify, "plantnet", fake_plantnet)
    monkeypatch.setenv("PLANTNET_API_KEY", "test-key")
    events = []
    context = context_for(services, f"agri-lang-{expected}", events=events)
    context.language = language
    result = run(AgriPlantNetTool(), {"path": str(photo)}, context, events, services, "allow_once")
    assert result.ok and asked == [expected]
