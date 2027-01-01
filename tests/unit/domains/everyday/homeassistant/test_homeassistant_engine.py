"""
The Home Assistant package without a server (engine/domains/everyday/homeassistant): name resolution, safety classes, YAML with Home
Assistant's tags, diffs and backups, the history / statistics / energy computations (expected values computed by
hand), the local file readers (configuration, automations, blueprints, ESPHome, .storage, backup .tar, CSV export),
the connection settings and the token store.
"""

from __future__ import annotations

import io
import json
import os
import stat
import tarfile
from types import SimpleNamespace

import pytest

from engine.domains.everyday.homeassistant import analysis, config, files, safety, yaml_io
from engine.domains.everyday.homeassistant.home import Home


def _home():
    states = [
        {"entity_id": "light.living_room_ceiling", "state": "on", "attributes": {"friendly_name": "Ceiling"}},
        {"entity_id": "light.floor_lamp", "state": "on", "attributes": {"friendly_name": "Floor Lamp"}},
        {"entity_id": "light.kitchen", "state": "off", "attributes": {"friendly_name": "Kitchen Light"}},
        {"entity_id": "light.kitchen_spots", "state": "off", "attributes": {"friendly_name": "Kitchen Spots"}},
        {"entity_id": "climate.bedroom", "state": "heat", "attributes": {"friendly_name": "Bedroom Thermostat"}},
        {"entity_id": "cover.tapparella_studio", "state": "open", "attributes": {"friendly_name": "Tapparella Studio"}},
        {"entity_id": "sensor.kitchen_humidity", "state": "unavailable", "attributes": {"friendly_name": "Humidity"}},
    ]
    areas = [{"area_id": "living_room", "name": "Living Room", "aliases": ["Soggiorno"]},
             {"area_id": "kitchen", "name": "Kitchen", "aliases": ["Cucina"]},
             {"area_id": "bedroom", "name": "Bedroom", "aliases": []}]
    devices = [{"id": "d1", "area_id": "living_room", "name": "Ceiling device"}]
    registry = [{"entity_id": "light.living_room_ceiling", "device_id": "d1"},
                {"entity_id": "light.floor_lamp", "area_id": "living_room"},
                {"entity_id": "light.kitchen", "area_id": "kitchen"},
                {"entity_id": "light.kitchen_spots", "area_id": "kitchen"},
                {"entity_id": "climate.bedroom", "area_id": "bedroom"},
                {"entity_id": "sensor.kitchen_humidity", "area_id": "kitchen"}]
    return Home.build(states, areas, devices, registry)


# --------------------------------------------------------------------------- #
# Names
# --------------------------------------------------------------------------- #

def test_resolution_by_area_alias_domain_words_and_names():
    home = _home()
    assert home.entities["light.living_room_ceiling"].area == "Living Room"          # through its device
    ids = lambda result: [e.entity_id for e in result.entities]                     # noqa: E731
    assert ids(home.resolve("luci del soggiorno")) == ["light.floor_lamp", "light.living_room_ceiling"]
    assert ids(home.resolve("living room lights")) == ["light.floor_lamp", "light.living_room_ceiling"]
    assert ids(home.resolve("the kitchen spots")) == ["light.kitchen_spots"]
    assert ids(home.resolve("termostato", area="bedroom")) == ["climate.bedroom"]
    assert ids(home.resolve("tapparelle")) == ["cover.tapparella_studio"]
    assert ids(home.resolve("light.kitchen")) == ["light.kitchen"]
    assert home.resolve("garage door").unknown
    ambiguous = home.resolve("kitch", "light")                                      # two different kitchen lights
    assert ambiguous.entities and len(ambiguous.entities) == 2
    found, problems = home.resolve_many(["kitchen spots", "pool pump"])
    assert [e.entity_id for e in found] == ["light.kitchen_spots"] and "pool pump" in problems[0]
    assert [e.entity_id for e in home.unavailable()] == ["sensor.kitchen_humidity"]


def test_a_partial_name_match_is_asked_not_guessed():
    home = _home()
    # "bedroom heater": only the bedroom thermostat shares a word; acting on it would be a guess
    guess = home.resolve("bedroom heater")
    assert guess.ambiguous and [e.entity_id for e in guess.entities] == ["climate.bedroom"]
    found, problems = home.resolve_many(["bedroom heater"])
    assert found == [] and "ambiguous" in problems[0]
    assert not home.resolve("bedroom thermostat").ambiguous


def test_visible_keeps_only_allowed_areas_and_entities():
    home = _home()
    access = config.UserAccess(areas=("Cucina",), entities=("climate.bedroom",))     # an alias names the area too
    visible = home.visible(access)
    assert set(visible.entities) == {"light.kitchen", "light.kitchen_spots", "sensor.kitchen_humidity",
                                     "climate.bedroom"}
    assert visible.resolve("living room lights").unknown
    assert home.visible(None) is home


# --------------------------------------------------------------------------- #
# Safety
# --------------------------------------------------------------------------- #

def test_safety_classes():
    states = {"cover.garage": {"attributes": {"device_class": "garage"}},
              "cover.blinds": {"attributes": {"device_class": "shade"}},
              "switch.plug_1": {"attributes": {"friendly_name": "Stufa bagno"}},
              "scene.away": {"attributes": {"entity_id": ["alarm_control_panel.home", "light.x"]}}}
    assert "a lock" in safety.critical_reason("lock", "unlock", ["lock.front"], states)
    assert "garage door" in safety.critical_reason("cover", "open_cover", ["cover.garage"], states)
    assert safety.critical_reason("cover", "open_cover", ["cover.blinds"], states) == ""
    assert "stufa" in safety.critical_reason("switch", "turn_on", ["switch.plug_1"], states)
    assert "valve" in safety.critical_reason("switch", "turn_on", ["switch.garden_valve"], {})
    assert "alarm panel" in safety.critical_reason("scene", "turn_on", ["scene.away"], states)
    assert safety.critical_reason("homeassistant", "restart", [], {}) == "restarting Home Assistant"
    assert "Supervisor" in safety.critical_reason("hassio", "addon_stop", [], {})
    assert safety.critical_reason("light", "turn_on", ["light.kitchen"], {}) == ""
    assert "your list" in safety.critical_reason("light", "turn_on", ["light.kitchen"], {}, ["light.kitchen"])
    assert safety.critical_reason("switch", "turn_on", ["switch.gateway_led"], {}) == ""   # "gate" as a whole word
    assert safety.unattended_allowed(["lock.front:lock"], "lock", "lock", ["lock.front"])
    assert not safety.unattended_allowed(["lock.front:lock"], "lock", "unlock", ["lock.front"])
    assert not safety.unattended_allowed(["lock.front:lock"], "lock", "lock", ["lock.front", "lock.back"])


# --------------------------------------------------------------------------- #
# YAML, diff, backups
# --------------------------------------------------------------------------- #

CONFIGURATION = """
homeassistant:
  name: Casa
  packages: !include_dir_named packages
default_config:
automation: !include automations.yaml
mqtt:
  password: !secret mqtt_password
"""


def test_yaml_tags_round_trip_and_diff(tmp_path):
    data = yaml_io.loads(CONFIGURATION)
    assert data["automation"] == yaml_io.Tagged("!include", "automations.yaml")
    text = yaml_io.dumps(data)
    assert "!include 'automations.yaml'" in text and "!secret 'mqtt_password'" in text    # quoted: still valid
    assert yaml_io.loads(text) == data
    assert yaml_io.includes(data) == ["!include_dir_named packages", "!include automations.yaml"]
    assert yaml_io.secrets_named(data) == ["mqtt_password"]
    diff = yaml_io.diff({"alias": "a", "mode": "single"}, {"alias": "b", "mode": "single"}, "automation 1")
    assert "-alias: a" in diff and "+alias: b" in diff and " mode: single" in diff
    assert yaml_io.diff({"a": 1}, {"a": 1}) == ""
    first = yaml_io.backup_version(tmp_path, "automation", "../1", {"alias": "one"})
    second = yaml_io.backup_version(tmp_path, "automation", "../1", {"alias": "two"})
    assert first != second and first.parent == second.parent and ".." not in str(first.relative_to(tmp_path))
    assert [p.read_text() for p in yaml_io.backups_of(tmp_path, "automation", "../1")][::-1] == ["alias: one\n",
                                                                                                "alias: two\n"]


# --------------------------------------------------------------------------- #
# History, statistics, energy
# --------------------------------------------------------------------------- #

def _t(text):
    return analysis.parse_time(text + "+00:00")


def test_history_summary_by_hand():
    items = [{"state": "off", "last_changed": "2026-03-01T22:00:00+00:00"},       # before the start: clipped
             {"state": "on", "last_changed": "2026-03-01T23:30:00+00:00"},
             {"state": "off", "last_changed": "2026-03-02T01:00:00+00:00"},
             {"state": "on", "last_changed": "2026-03-02T10:00:00+00:00"}]
    start, end = _t("2026-03-01T23:00:00"), _t("2026-03-02T12:00:00")
    summary = analysis.summarize_history("light.x", items, start, end)
    assert summary.active_seconds == 1.5 * 3600 + 2 * 3600                         # 23:30-01:00 + 10:00-12:00
    assert summary.active_by_day == {"2026-03-01": 1800.0, "2026-03-02": 3 * 3600.0}
    assert summary.seconds_by_state["off"] == 0.5 * 3600 + 9 * 3600 and summary.changes == 3
    rome = analysis.zone("Europe/Rome")                                            # days in HA's time zone
    assert analysis.summarize_history("light.x", items, start, end, rome).active_by_day == {"2026-03-02": 3.5 * 3600}
    climate = [{"state": "heat", "last_changed": "2026-03-01T00:00:00+00:00", "attributes": {"hvac_action": "idle"}},
               {"state": "heat", "last_changed": "2026-03-01T01:00:00+00:00", "attributes": {"hvac_action": "heating"}},
               {"state": "heat", "last_changed": "2026-03-01T01:45:00+00:00", "attributes": {"hvac_action": "idle"}}]
    heating = analysis.summarize_history("climate.x", climate, _t("2026-03-01T00:00:00"), _t("2026-03-01T03:00:00"))
    assert heating.active_rule == "hvac_action" and heating.active_seconds == 45 * 60
    numbers = [{"state": "10", "last_changed": "2026-03-01T00:00:00+00:00"},
               {"state": "unavailable", "last_changed": "2026-03-01T01:00:00+00:00"},
               {"state": "40", "last_changed": "2026-03-01T02:00:00+00:00"}]
    numeric = analysis.summarize_history("sensor.t", numbers, _t("2026-03-01T00:00:00"), _t("2026-03-01T04:00:00"))
    assert numeric.numeric == {"min": 10.0, "max": 40.0, "first": 10.0, "last": 40.0, "mean": (10 * 1 + 40 * 2) / 3}
    # values before the state at the start and after the end are not part of the period
    wider = [{"state": "99", "last_changed": "2026-02-28T00:00:00+00:00"}, *numbers,
             {"state": "-5", "last_changed": "2026-03-01T05:00:00+00:00"}]
    inside = analysis.summarize_history("sensor.t", wider, _t("2026-03-01T00:00:00"), _t("2026-03-01T04:00:00"))
    assert inside.numeric == numeric.numeric and inside.changes == 2


def test_statistics_and_energy_by_hand():
    day = 86400
    stats = {"sensor.grid_in": [{"start": 1_759_276_800_000, "change": 4.0}, {"start": 1_759_276_800_000 + day * 1000,
                                                                             "change": 6.0}],
             "sensor.grid_out": [{"start": 1_759_276_800, "change": 2.0}],
             "sensor.battery_out": [{"start": "2025-10-01T00:00:00+00:00", "change": 1.0}],
             "sensor.battery_in": [{"start": "2025-10-01T00:00:00+00:00", "change": 1.5}],
             "sensor.pv": [{"start": "2025-10-01T00:00:00Z", "change": 5.0}],
             "sensor.temp": [{"start": "2025-10-01T00:00:00Z", "mean": 20.0, "min": 18, "max": 23},
                             {"start": "2025-10-02T00:00:00Z", "mean": 22.0, "min": 17, "max": 25}]}
    rows = analysis.statistics_rows(stats)
    assert rows[0]["start"] == "2025-10-01T00:00:00+00:00"                          # ms epoch understood
    totals = analysis.statistics_totals(rows)
    assert totals["sensor.grid_in"] == {"periods": 2, "change": 10.0}
    assert totals["sensor.temp"] == {"periods": 2, "mean": 21.0, "min": 17, "max": 25}
    prefs = {"energy_sources": [{"type": "grid", "flow_from": [{"stat_energy_from": "sensor.grid_in"}],
                                 "flow_to": [{"stat_energy_to": "sensor.grid_out"}]},
                                {"type": "solar", "stat_energy_from": "sensor.pv"},
                                {"type": "battery", "stat_energy_from": "sensor.battery_out",
                                 "stat_energy_to": "sensor.battery_in"}]}
    report = "\n".join(analysis.energy_report(prefs, totals, {"sensor.grid_in": "kWh"}))
    assert "grid import: sensor.grid_in: 10.000 kWh" in report
    assert "home consumption (grid import + solar - export + battery out - battery in): 12.500" in report  # 10+5-2+1-1.5
    assert "solar self-consumption: 60.0 %" in report                                # (5 - 2) / 5


def test_charts_and_csv_never_overwrite(tmp_path):
    first = analysis.bar_chart(["2026-10-01", "2026-10-02"], [2.0, 1.5], "hours",
                               analysis.new_path(tmp_path, "chart", ".png"), "t")
    second = analysis.new_path(tmp_path, "chart", ".png")
    assert first.name == "chart.png" and second.name == "chart-2.png" and first.read_bytes()[:4] == b"\x89PNG"
    line = analysis.line_chart({"sensor.t": [(0.0, 1.0), (3600.0, 2.0)]}, {"sensor.t": "C"},
                               tmp_path / "line.png", "t")
    assert line.stat().st_size > 500
    target = analysis.write_csv([{"a": 1}, {"a": 2, "b": 3}], tmp_path / "x.csv")
    assert target.read_text().splitlines() == ["a,b", "1,", "2,3"]


# --------------------------------------------------------------------------- #
# Local files
# --------------------------------------------------------------------------- #

def test_configuration_automations_blueprint_esphome_lovelace(tmp_path):
    (tmp_path / "configuration.yaml").write_text(CONFIGURATION, encoding="utf-8")
    text = files.inspect(tmp_path / "configuration.yaml")
    assert "includes: !include_dir_named packages, !include automations.yaml" in text
    assert "secrets referenced (names only, values never read): mqtt_password" in text
    (tmp_path / "automations.yaml").write_text(
        "- id: '1'\n  alias: Sunset\n  triggers:\n    - trigger: sun\n      event: sunset\n  actions:\n"
        "    - action: cover.close_cover\n      target:\n        entity_id: cover.blinds\n", encoding="utf-8")
    text = files.inspect(tmp_path / "automations.yaml")
    assert "1 automations" in text and "triggers sun x1; services cover.close_cover" in text
    assert "entities referenced (1): cover.blinds" in text
    (tmp_path / "motion.yaml").write_text("blueprint:\n  name: Motion light\n  domain: automation\n  input:\n"
                                          "    motion_entity: {}\n    light_target: {}\n", encoding="utf-8")
    assert "blueprint \"Motion light\" for automation" in files.inspect(tmp_path / "motion.yaml")
    (tmp_path / "node.yaml").write_text("esphome:\n  name: kitchen-node\nesp32:\n  board: esp32dev\nwifi:\n"
                                        "  password: !secret wifi_password\nsensor:\n  - platform: dht\n",
                                        encoding="utf-8")
    text = files.inspect(tmp_path / "node.yaml")
    assert "ESPHome configuration of node \"kitchen-node\" (platform esp32)" in text and "wifi_password" in text
    (tmp_path / "ui-lovelace.yaml").write_text("title: Home\nviews:\n  - title: Main\n    cards:\n"
                                               "      - type: entities\n      - type: entities\n      - type: glance\n",
                                               encoding="utf-8")
    assert "- view \"Main\": 3 cards entities x2, glance x1" in files.inspect(tmp_path / "ui-lovelace.yaml")
    (tmp_path / "secrets.yaml").write_text("mqtt_password: hunter2\n", encoding="utf-8")
    with pytest.raises(files.FileProblem):
        files.inspect(tmp_path / "secrets.yaml")


def test_storage_backup_and_csv(tmp_path):
    storage = tmp_path / ".storage"
    storage.mkdir()
    (storage / "core.config_entries").write_text(json.dumps({"key": "core.config_entries", "version": 1, "data": {
        "entries": [{"domain": "mqtt", "data": {"broker": "x", "password": "hunter2"}},
                    {"domain": "esphome", "data": {"host": "node.local", "noise_psk": "c2VjcmV0",
                                                   "encryption_key": "ek-123", "webhook_id": "wh-456"}}]}}),
        encoding="utf-8")
    text = files.inspect(storage / "core.config_entries")
    assert "key core.config_entries, version 1" in text and "- entries: 2 items" in text
    assert "hunter2" not in text and '"password": "***"' in text
    assert not any(secret in text for secret in ("c2VjcmV0", "ek-123", "wh-456")) and "node.local" in text
    (storage / "auth").write_text("{}", encoding="utf-8")
    with pytest.raises(files.FileProblem):
        files.inspect(storage / "auth")
    archive = tmp_path / "abc123.tar"
    meta = {"slug": "abc123", "name": "Nightly", "date": "2026-10-01T03:00:00+00:00", "type": "full",
            "protected": False, "compressed": True, "homeassistant": {"version": "2026.10.0"},
            "addons": [{"slug": "core_mosquitto", "name": "Mosquitto broker", "version": "6.4.1"}], "folders": ["share"]}
    with tarfile.open(archive, "w") as tar:
        for name, data in (("./backup.json", json.dumps(meta).encode()), ("./homeassistant.tar.gz", b"x" * 4096)):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    text = files.inspect(archive)
    assert "name \"Nightly\", date 2026-10-01T03:00:00+00:00, type full" in text
    assert "Home Assistant 2026.10.0" in text and "Mosquitto broker 6.4.1" in text and "members (2)" in text
    assert sorted(p.name for p in tmp_path.iterdir()) == [".storage", "abc123.tar"]      # nothing extracted
    export = tmp_path / "history.csv"
    export.write_text("entity_id,state,last_changed\nlight.a,on,2026-10-01T00:00:00Z\nlight.a,off,2026-10-01T02:00:00Z\n"
                      "light.a,on,2026-10-01T03:00:00Z\nlight.a,off,2026-10-01T04:00:00Z\n", encoding="utf-8")
    text = files.inspect(export)
    assert "4 rows, 1 entities" in text and "active (on/open/heat...): 3.00 h" in text


# --------------------------------------------------------------------------- #
# Connection settings and token
# --------------------------------------------------------------------------- #

def test_urls():
    assert config.normalize_url(" http://homeassistant.local:8123/api/ ") == "http://homeassistant.local:8123"
    for bad in ("ftp://x", "homeassistant.local", "http://user:pw@ha:8123", "http://ha?x=1"):
        with pytest.raises(ValueError):
            config.normalize_url(bad)
    local = ["http://192.168.1.10:8123", "http://homeassistant.local:8123", "http://ha:8123", "https://[fe80::1]",
             "http://127.0.0.1:8123", "http://ha.home.arpa"]
    remote = ["https://abc.ui.nabu.casa", "https://myhome.duckdns.org", "http://8.8.8.8:8123"]
    assert all(config.is_local_url(u) for u in local) and not any(config.is_local_url(u) for u in remote)


def test_saved_connection_wins_and_token_is_a_private_secret(tmp_path, monkeypatch):
    from engine.core.settings import HomeAssistantSettings

    monkeypatch.delenv("CARLEGID_HA_TOKEN", raising=False)
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path),
                               homeassistant=HomeAssistantSettings(url="http://yaml-ha:8123",
                                                                   network_users={"u1": {"areas": ["kitchen"]}}))
    assert config.load(settings).url == "http://yaml-ha:8123" and config.network_access(settings, "u1")
    config.save(settings, url="http://192.168.1.5:8123/", network_users={})
    loaded = config.load(settings)
    assert loaded.url == "http://192.168.1.5:8123" and loaded.local and loaded.network_users == {}
    assert not config.network_access(settings, "u1") and not config.network_access(settings, None)
    config.save(settings, network_users={"u2": {"areas": [], "entities": []}})                # nothing allowed: closed
    assert not config.network_access(settings, "u2")
    store = config.token_store(settings)
    with pytest.raises(ValueError):
        store.save("short")
    store.save("abc.def-ghi_jkl0123456789")
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600 and store.token() == "abc.def-ghi_jkl0123456789"
    assert "abc.def" not in (tmp_path / "homeassistant" / "connection.json").read_text()
    monkeypatch.setenv("CARLEGID_HA_TOKEN", "from-the-environment-0123456789")
    assert store.token() == "from-the-environment-0123456789" and store.source() == "env"
