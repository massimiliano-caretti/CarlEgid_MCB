"""
Tools of the Home Assistant agent against the FAKE Home Assistant of tests/support/fakes/ha_fake_server.py (127.0.0.1, never a real
server):

  - not configured: nothing contacted, the user is told where to set it; a remote chat model is refused;
  - states by natural-language names (area aliases, Italian domain words), overview, unavailable entities;
  - control: resolved names, ambiguous names stop the call, unknown services refused, the read-back states, the
    audit log; locks / garage doors / heaters / scenes with a lock ALWAYS ask (full access too) and are refused in an
    unattended run unless the exact rule exists; mass changes show the preview; a denial does nothing;
  - history (heating hours per day, kitchen light hours, the time-weighted mean), logbook, statistics, energy, with
    the PNG chart and the CSV in the outputs folder; the expected numbers are computed by hand from the fixture;
  - automations: draft (HA validation + diff, nothing written), save (diff confirmed, backup kept, config check),
    invalid YAML refused, a failing config check reported, restore of the backup, delete with a backup;
  - troubleshooting, templates, system / Supervisor, backups (create; restore only when explicitly asked),
    dashboards drafts, the cameras hook;
  - a remote URL asks the online consent before any contact; a network user sees only their areas.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.support.fakes.ha_fake_server import TOKEN, running_fake_ha

START, END = "2026-10-01T00:00:00+00:00", "2026-10-03T00:00:00+00:00"


@pytest.fixture()
def fake_ha():
    with running_fake_ha() as fake:
        yield fake


@pytest.fixture()
def ha(services, fake_ha, monkeypatch):
    """Services connected to the fake server (URL + token as the owner sets them in Settings)."""
    from engine.domains.everyday.homeassistant import config

    monkeypatch.delenv("CARLEGID_HA_TOKEN", raising=False)
    config.save(services.settings, url=fake_ha.url)
    config.token_store(services.settings).save(TOKEN)
    return services


def make_context(services, interactive=True, restricted=False, user_id=None, model_name="qwen3:8b",
                 conversation_id="ha-chat"):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    context = ToolContext(conversation_id=conversation_id, model_name=model_name, services=services, emit=emit,
                          interactive=interactive, restricted=restricted, user_id=user_id,
                          computer_access=not restricted)
    return context, events


def dialogs(events):
    return [e for e in events if e.type == "permission_request"]


def run_tool(tool, arguments, context, events, services, decision="allow_once"):
    """Runs the tool, answering every dialog with `decision` (None = a dialog fails the test)."""
    async def scenario():
        task = asyncio.create_task(tool.run(arguments, context))
        while not task.done():
            await asyncio.sleep(0.005)
            for event in dialogs(events):
                if not event.data.get("_answered"):
                    event.data["_answered"] = True
                    assert decision is not None, f"unexpected dialog: {event.data.get('summary')}"
                    services.permissions.resolve(event.data["request_id"], decision)
        return await task
    return asyncio.run(scenario())


def tool(name):
    from engine.domains.everyday.homeassistant import tools

    return {cls.name: cls for cls in (*tools.AGENT_TOOLS, tools.HAStateTool)}[name]()


# --------------------------------------------------------------------------- #
# Configuration, refusals
# --------------------------------------------------------------------------- #

def test_not_configured_contacts_nothing(services, fake_ha, monkeypatch):
    monkeypatch.delenv("CARLEGID_HA_TOKEN", raising=False)
    context, events = make_context(services)
    result = run_tool(tool("ha_state"), {"names": ["front door"]}, context, events, services, None)
    assert not result.ok and "Settings > Integrations > Home Assistant" in result.output
    assert fake_ha.requests == []


def test_remote_chat_model_refused(ha, fake_ha):
    context, events = make_context(ha, model_name="gpt-oss:120b-cloud")
    result = run_tool(tool("ha_state"), {"names": ["front door"]}, context, events, ha, None)
    assert not result.ok and "Home data stays on this computer" in result.output
    assert fake_ha.requests == []


def test_bad_token_is_explained(ha, fake_ha):
    from engine.domains.everyday.homeassistant import config

    config.token_store(ha.settings).save("wrong-token-0123456789abcdef")
    context, events = make_context(ha)
    result = run_tool(tool("ha_state"), {"names": ["front door"]}, context, events, ha, None)
    assert not result.ok and "refused the access token" in result.output and "wrong-token" not in result.output


# --------------------------------------------------------------------------- #
# States
# --------------------------------------------------------------------------- #

def test_states_by_natural_language(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_state"), {"names": ["luci del soggiorno"]}, context, events, ha, None)
    assert result.ok
    assert "light.living_room_ceiling" in result.output and "light.living_room_floor_lamp" in result.output
    assert "light.kitchen" not in result.output
    result = run_tool(tool("ha_state"), {"names": ["front door"], "domain": "lock"}, context, events, ha, None)
    assert "lock.front_door \"Front Door\" [Living Room]: locked" in result.output
    result = run_tool(tool("ha_state"), {"names": ["bedroom thermostat"], "details": True}, context, events, ha, None)
    assert "climate.bedroom" in result.output and "hvac_action=heating" in result.output
    result = run_tool(tool("ha_state"), {}, context, events, ha, None)
    assert "Living Room (living_room):" in result.output and "4 light" not in result.output
    result = run_tool(tool("ha_state"), {"names": ["the swimming pool pump"]}, context, events, ha, None)
    assert not result.ok


def test_overview_lists_areas_unavailable_and_services(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_overview"), {"services_of": "cover"}, context, events, ha, None)
    assert "Home Assistant 2026.10.0" in result.output and "Bedroom (bedroom): 1 climate, 1 light" in result.output
    assert "sensor.zigbee_plug_power" in result.output and "cover.set_cover_position" in result.output


# --------------------------------------------------------------------------- #
# Control and safety
# --------------------------------------------------------------------------- #

def _audit(services, tool_name="homeassistant:ha_control"):
    return services.audit.list(None, tool=tool_name)


def test_control_lights_reads_back_and_audits(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_control"), {"service": "turn_off", "targets": ["living room lights"]}, context,
                      events, ha, "allow_once")
    assert result.ok, result.output
    assert len(dialogs(events)) == 1                       # D64: every control asks
    assert fake_ha.calls == [{"domain": "light", "service": "turn_off",
                              "data": {"entity_id": ["light.living_room_ceiling", "light.living_room_floor_lamp"]}}]
    assert "light.living_room_ceiling: on -> off" in result.output
    entries = _audit(ha)
    assert entries and entries[0]["outcome"] == "ok" and "light.living_room_ceiling" in entries[0]["arguments"]


def test_set_temperature_by_italian_name(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_control"), {"service": "climate.set_temperature", "targets": ["termostato camera da letto"],
                                           "data": {"temperature": 20}}, context, events, ha, "allow_once")
    assert result.ok, result.output
    assert fake_ha.calls[-1]["data"] == {"temperature": 20, "entity_id": ["climate.bedroom"]}
    assert fake_ha.states["climate.bedroom"]["attributes"]["temperature"] == 20


def test_ambiguous_unknown_and_missing_service_do_nothing(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_control"), {"service": "turn_on", "targets": ["lamp"], "domain": "light",
                                           "area": "kitchen"}, context, events, ha, None)
    assert not result.ok and "Nothing was done" in result.output
    result = run_tool(tool("ha_control"), {"service": "light.blink", "targets": ["kitchen light"]}, context, events,
                      ha, None)
    assert not result.ok and "does not exist" in result.output and "turn_on" in result.output
    result = run_tool(tool("ha_control"), {"service": "turn_on", "targets": ["xyzzy"], "data": {}}, context, events,
                      ha, None)
    assert not result.ok
    assert fake_ha.calls == []


@pytest.mark.parametrize("arguments, needle", [
    ({"service": "lock.unlock", "targets": ["front door"]}, "a lock"),
    ({"service": "cover.open_cover", "targets": ["garage door"]}, "a garage door"),
    ({"service": "turn_on", "targets": ["bathroom heater"]}, "heater"),
    ({"service": "scene.turn_on", "targets": ["goodnight"]}, "the scene scene.goodnight sets lock.front_door"),
])
def test_security_relevant_actions_always_ask(ha, fake_ha, arguments, needle):
    ha.permissions.set_full_access("ha-chat", True)                  # full access never answers it
    ha.permissions.set_policy("ha_control", "auto")
    context, events = make_context(ha)
    result = run_tool(tool("ha_control"), arguments, context, events, ha, "deny")
    asked = dialogs(events)
    assert len(asked) == 1 and needle in asked[0].data["warning"]
    assert asked[0].data["homeassistant"]["critical"]
    assert not result.ok and "did NOT confirm" in result.output and fake_ha.calls == []
    assert _audit(ha)[0]["outcome"] == "denied"
    events.clear()
    result = run_tool(tool("ha_control"), arguments, context, events, ha, "allow_once")
    assert result.ok and len(fake_ha.calls) == 1


def test_unlock_refused_unattended_unless_exact_rule(ha, fake_ha):
    context, events = make_context(ha, interactive=False)
    arguments = {"service": "lock.unlock", "targets": ["front door"]}
    result = run_tool(tool("ha_control"), arguments, context, events, ha, None)
    assert not result.ok and "nobody can confirm" in result.output and fake_ha.calls == []
    ha.settings.homeassistant.unattended_rules = ["lock.front_door:lock"]           # another service: still refused
    assert not run_tool(tool("ha_control"), arguments, context, events, ha, None).ok
    ha.settings.homeassistant.unattended_rules = ["lock.front_door:unlock"]
    result = run_tool(tool("ha_control"), arguments, context, events, ha, None)
    assert result.ok and fake_ha.states["lock.front_door"]["state"] == "unlocked" and not dialogs(events)


def test_scripts_are_checked_through_what_they_act_on(ha, fake_ha):
    # a script that only switches lights: the normal permission flow
    context, events = make_context(ha)
    result = run_tool(tool("ha_control"), {"service": "script.morning_routine"}, context, events, ha, "allow_once")
    assert result.ok and fake_ha.calls[-1]["domain"] == "script"
    assert not any(e.data.get("homeassistant", {}).get("critical") for e in dialogs(events))
    # the same script reaching the front door lock: refused in a run nobody can confirm
    fake_ha.related["script.morning_routine"] = {"entity": ["light.kitchen", "lock.front_door"]}
    calls = len(fake_ha.calls)
    context, events = make_context(ha, interactive=False)
    result = run_tool(tool("ha_control"), {"service": "script.morning_routine"}, context, events, ha, None)
    assert not result.ok and "script.morning_routine acts on lock.front_door" in result.output
    assert len(fake_ha.calls) == calls
    # a server that cannot say what a script does: the script counts as security relevant (fail closed)
    fake_ha.related = None
    result = run_tool(tool("ha_control"), {"service": "turn_on", "targets": ["morning routine"], "domain": "script"},
                      context, events, ha, None)
    assert not result.ok and "could not be checked" in result.output and len(fake_ha.calls) == calls


def test_services_that_run_code_on_the_server_are_critical():
    from engine.domains.everyday.homeassistant import safety

    assert "command" in safety.critical_reason("shell_command", "backup_now", [], {})
    assert "Python" in safety.critical_reason("python_script", "x", [], {})
    assert safety.critical_reason("script", "turn_off", ["script.alarm_off"], {}) == ""     # stopping a script
    # calendars and forecasts are read through ha_control's response data, never as a critical change (I181)
    assert safety.critical_reason("calendar", "get_events", ["calendar.family"], {}) == ""
    assert safety.critical_reason("weather", "get_forecasts", ["weather.home"], {}) == ""
    assert safety.run_targets("script", "goodnight", []) == ["script.goodnight"]
    assert safety.run_targets("automation", "turn_off", ["automation.a"]) == []


def test_mass_change_shows_the_preview(ha, fake_ha):
    ha.settings.homeassistant.mass_change_threshold = 1
    ha.permissions.set_policy("ha_control", "auto")
    context, events = make_context(ha)
    result = run_tool(tool("ha_control"), {"service": "light.turn_off", "area": "living room"}, context, events, ha,
                      "deny")
    asked = dialogs(events)
    assert len(asked) == 1 and "Mass change: 2 entities" in asked[0].data["warning"]
    assert "light.living_room_ceiling" in asked[0].data["summary"] and "light.living_room_floor_lamp" in asked[0].data["summary"]
    assert not result.ok and fake_ha.calls == []


def test_unattended_mass_change_is_refused_at_once(ha, fake_ha):
    """The owner's rule (2026-12-16): no dialog left waiting, and no unattended rule opens a mass change."""
    ha.settings.homeassistant.mass_change_threshold = 1
    ha.settings.homeassistant.unattended_rules = ["light.living_room_ceiling:turn_off",
                                                  "light.living_room_floor_lamp:turn_off"]
    context, events = make_context(ha, interactive=False)
    result = run_tool(tool("ha_control"), {"service": "light.turn_off", "area": "living room"}, context, events, ha,
                      "allow_once")
    assert not result.ok and "mass change of 2 entities" in result.output and "nobody can confirm" in result.output
    assert fake_ha.calls == [] and not dialogs(events)


def test_normal_action_dialog_left_to_the_tool_lists_entities(ha, fake_ha):
    """When the loop defers the dialog (confirms_itself), the tool shows it with the resolved entities."""
    from engine.domains.everyday.homeassistant.tools import HAControlTool

    control = HAControlTool()
    arguments = {"service": "turn_on", "targets": ["coffee machine"]}
    context, events = make_context(ha)

    async def scenario():
        plan = control.permission_plan(arguments, context)
        assert plan.confirms_itself
        allowed = await ha.permissions.request("ha-chat", control.name, arguments, "x", context.emit,
                                               defer_to_tool=True)
        assert allowed and not dialogs(events)                       # left to the tool
        task = asyncio.create_task(control.run(arguments, context))
        while not task.done():
            await asyncio.sleep(0.005)
            for event in dialogs(events):
                if not event.data.get("_answered"):
                    event.data["_answered"] = True
                    assert "switch.coffee_machine \"Coffee Machine\" [Kitchen]: off" in event.data["summary"]
                    ha.permissions.resolve(event.data["request_id"], "deny")
        return await task

    result = asyncio.run(scenario())
    assert not result.ok and fake_ha.calls == [] and len(dialogs(events)) == 1


def test_notification_service_without_targets(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_control"), {"service": "notify.mobile_app_phone",
                                           "data": {"message": "Washing done"}}, context, events, ha, "allow_once")
    assert result.ok and fake_ha.calls == [{"domain": "notify", "service": "mobile_app_phone",
                                            "data": {"message": "Washing done"}}]


# --------------------------------------------------------------------------- #
# History, statistics, energy
# --------------------------------------------------------------------------- #

def test_history_heating_hours_light_hours_and_mean(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_history"), {"names": ["bedroom thermostat", "kitchen light", "living room temperature"],
                                           "start": START, "end": END, "csv": True}, context, events, ha, None)
    assert result.ok, result.output
    text = result.output
    assert "heating/cooling (hvac_action): 3.50 h" in text                 # 2 h + 1.5 h
    assert "per day: 2026-10-01 2.00 h, 2026-10-02 1.50 h" in text
    assert "active (on/open/heat...): 6.00 h" in text                      # kitchen light 2 h + 4 h
    assert "time-weighted mean 21.00" in text                              # (20*12 + 22*12 + 21*24) / 48
    pngs = [f for f in result.files if f.suffix == ".png"]
    csvs = [f for f in result.files if f.suffix == ".csv"]
    assert len(pngs) == 3 and all(f.parent.name == "outputs" and f.stat().st_size > 500 for f in pngs)
    assert csvs and "light.kitchen,on,2026-10-01T18:00:00+00:00" in csvs[0].read_text(encoding="utf-8")
    again = run_tool(tool("ha_history"), {"names": ["kitchen light"], "start": START, "end": END}, context, events,
                     ha, None)
    assert again.files[0] != [f for f in pngs if "light_kitchen" in f.name][0]          # never overwritten


def test_logbook_and_period_limit(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_history"), {"kind": "logbook", "names": ["front door"], "domain": "lock", "days": 2},
                      context, events, ha, None)
    assert "1 logbook entries" in result.output and "was unlocked" in result.output
    result = run_tool(tool("ha_history"), {"names": ["kitchen light"], "days": 400}, context, events, ha, None)
    assert not result.ok and "at most 92 days" in result.output


def test_statistics_and_energy(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_history"), {"kind": "energy", "start": START, "end": END, "period": "day", "csv": True},
                      context, events, ha, None)
    assert result.ok, result.output
    text = result.output
    assert "grid import: sensor.energy_import: 12.500 kWh" in text
    assert "grid export: sensor.energy_export: 2.500 kWh" in text and "solar: sensor.solar_energy: 7.000 kWh" in text
    assert "home consumption (grid import + solar - export + battery out - battery in): 17.000" in text
    assert "solar self-consumption: 64.3 %" in text                         # (7 - 2.5) / 7
    assert "device: sensor.fridge_energy: no statistics in the period" in text
    assert any(f.suffix == ".png" for f in result.files) and any(f.suffix == ".csv" for f in result.files)
    ha.states_entity = None
    result = run_tool(tool("ha_history"), {"kind": "statistics", "names": ["sensor.energy_import"], "start": START,
                                           "end": END, "period": "day"}, context, events, ha, None)
    assert "sensor.energy_import (kWh): 2 periods, change 12.500" in result.output


# --------------------------------------------------------------------------- #
# Automations, scripts, scenes
# --------------------------------------------------------------------------- #

NEW_AUTOMATION = """
alias: Lights off at midnight
triggers:
  - trigger: time
    at: "00:00:00"
actions:
  - action: light.turn_off
    target:
      area_id: living_room
"""


def test_config_list_get_and_draft_write_nothing(ha, fake_ha):
    context, events = make_context(ha)
    listing = run_tool(tool("ha_config"), {"action": "list", "kind": "automation"}, context, events, ha, None)
    assert "automation.blinds_at_sunset \"Blinds at sunset\" id=1700000000001" in listing.output
    got = run_tool(tool("ha_config"), {"action": "get", "kind": "automation", "item": "blinds at sunset"}, context,
                   events, ha, None)
    assert "cover.close_cover" in got.output and "trigger: sun" in got.output
    edited = NEW_AUTOMATION.replace("Lights off at midnight", "Blinds at sunset")
    draft = run_tool(tool("ha_config"), {"action": "draft", "kind": "automation", "item": "1700000000001",
                                         "yaml": edited}, context, events, ha, None)
    assert "VALID for Home Assistant" in draft.output and "-  - trigger: sun" in draft.output
    assert "+  - trigger: time" in draft.output and fake_ha.written == {}
    bad = run_tool(tool("ha_config"), {"action": "draft", "kind": "automation",
                                       "yaml": "alias: x\ntriggers:\n  - at: '1'\nactions:\n  - action: light.turn_on"},
                   context, events, ha, None)
    assert "NOT VALID" in bad.output and "trigger" in bad.output


def test_save_confirms_the_diff_backs_up_and_checks(ha, fake_ha):
    from engine.domains.everyday.homeassistant import yaml_io

    ha.permissions.set_full_access("ha-chat", True)
    context, events = make_context(ha)
    edited = NEW_AUTOMATION.replace("Lights off at midnight", "Blinds at sunset")
    denied = run_tool(tool("ha_config_write"), {"action": "save", "kind": "automation", "item": "1700000000001",
                                                "yaml": edited}, context, events, ha, "deny")
    assert not denied.ok and fake_ha.written == {}
    assert "+  - trigger: time" in dialogs(events)[0].data["summary"]
    events.clear()
    saved = run_tool(tool("ha_config_write"), {"action": "save", "kind": "automation", "item": "1700000000001",
                                               "yaml": edited}, context, events, ha, "allow_once")
    assert saved.ok, saved.output
    assert fake_ha.written["automation/1700000000001"]["triggers"] == [{"trigger": "time", "at": "00:00:00"}]
    assert "Home Assistant config check: valid" in saved.output
    backups = yaml_io.backups_of(ha.settings.paths.data_dir, "automation", "1700000000001")
    assert len(backups) == 1 and "trigger: sun" in backups[0].read_text(encoding="utf-8")
    events.clear()
    restored = run_tool(tool("ha_config_write"), {"action": "restore", "kind": "automation", "item": "1700000000001"},
                        context, events, ha, "allow_once")
    assert restored.ok and fake_ha.configs["automation"]["1700000000001"]["triggers"][0]["trigger"] == "sun"
    assert len(yaml_io.backups_of(ha.settings.paths.data_dir, "automation", "1700000000001")) == 2


def test_new_invalid_and_failing_check(ha, fake_ha):
    context, events = make_context(ha)
    invalid = run_tool(tool("ha_config_write"), {"action": "save", "kind": "automation",
                                                 "yaml": "alias: x\ntriggers: []\nactions: []"}, context, events, ha,
                       None)
    assert not invalid.ok and "Nothing was written" in invalid.output
    created = run_tool(tool("ha_config_write"), {"action": "save", "kind": "automation",
                                                 "yaml": NEW_AUTOMATION.replace("midnight", "midnight BREAK_CHECK")},
                       context, events, ha, "allow_once")
    assert created.ok and "config check FAILED" in created.output and "restore" in created.output
    assert any(key.startswith("automation/") for key in fake_ha.written)


def test_a_new_item_with_an_existing_id_is_shown_as_a_replacement_and_backed_up(ha, fake_ha):
    from engine.domains.everyday.homeassistant import yaml_io

    context, events = make_context(ha)
    # "new" script (no item) whose alias gives the id of the existing morning_routine
    text = "alias: Morning Routine\nsequence:\n  - action: light.turn_off\n    target:\n      entity_id: light.kitchen\n"
    result = run_tool(tool("ha_config_write"), {"action": "save", "kind": "script", "yaml": text}, context, events, ha,
                      "allow_once")
    assert result.ok and "Backup of the previous version" in result.output
    summary = dialogs(events)[0].data["summary"]
    assert "-  - action: light.turn_on" in summary and "/dev/null" not in summary
    backups = yaml_io.backups_of(ha.settings.paths.data_dir, "script", "morning_routine")
    assert len(backups) == 1 and "light.turn_on" in backups[0].read_text(encoding="utf-8")


def test_unattended_config_write_refused_and_delete_backs_up(ha, fake_ha):
    from engine.domains.everyday.homeassistant import yaml_io

    context, events = make_context(ha, interactive=False)
    result = run_tool(tool("ha_config_write"), {"action": "delete", "kind": "scene", "item": "movie night"}, context,
                      events, ha, None)
    assert not result.ok and fake_ha.written == {}
    context, events = make_context(ha)
    result = run_tool(tool("ha_config_write"), {"action": "delete", "kind": "scene", "item": "movie night"}, context,
                      events, ha, "allow_once")
    assert result.ok and "deleted:scene/1001" in fake_ha.written
    assert yaml_io.backups_of(ha.settings.paths.data_dir, "scene", "1001")


# --------------------------------------------------------------------------- #
# Troubleshooting, templates, system, backups, dashboards, cameras
# --------------------------------------------------------------------------- #

def test_troubleshoot_and_template(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_troubleshoot"), {}, context, events, ha, None)
    text = result.output
    assert "Log: 2 errors / warnings" in text and "Device 0x1234 did not respond" in text
    assert "Automation runs that failed: 1" in text and "cover.living_room_blinds unavailable" in text
    assert "Repair issues: 1" in text and "sensor.zigbee_plug_power" in text and "Config check" in text
    only = run_tool(tool("ha_troubleshoot"), {"topic": "logs", "integration": "zha"}, context, events, ha, None)
    assert "Log: 1 errors / warnings about zha" in only.output
    rendered = run_tool(tool("ha_template"), {"template": "{{ states('sensor.living_room_temperature') }} C"},
                        context, events, ha, None)
    assert rendered.output == "21.5 C"


def test_system_supervisor_and_backups(ha, fake_ha):
    context, events = make_context(ha)
    result = run_tool(tool("ha_system"), {}, context, events, ha, None)
    assert "No Supervisor" in result.output and "Backups (2):" in result.output and "50.0 MB" in result.output
    fake_ha.supervised = True
    result = run_tool(tool("ha_system"), {"part": "all"}, context, events, ha, None)
    assert "Supervisor /core/info" in result.output and "Mosquitto broker 6.4.1 [started] UPDATE AVAILABLE" in result.output


def test_backup_create_and_restore_only_when_asked(ha, fake_ha):
    context, events = make_context(ha)
    created = run_tool(tool("ha_backup"), {"action": "create"}, context, events, ha, None)
    assert created.ok and fake_ha.calls[-1]["service"] == "backup/generate_with_automatic_settings"
    refused = run_tool(tool("ha_backup"), {"action": "restore", "backup_id": "abc123"}, context, events, ha, None)
    assert not refused.ok and "explicitly asked" in refused.output
    ha.permissions.set_full_access("ha-chat", True)
    denied = run_tool(tool("ha_backup"), {"action": "restore", "backup_id": "abc123", "user_asked_restore": True},
                      context, events, ha, "deny")
    assert not denied.ok and len(dialogs(events)) == 1
    events.clear()
    done = run_tool(tool("ha_backup"), {"action": "restore", "backup_id": "abc123", "user_asked_restore": True},
                    context, events, ha, "allow_once")
    assert done.ok and fake_ha.calls[-1]["data"]["agent_id"] == "backup.local"


def test_backup_tool_always_requires_confirmation():
    from engine.domains.everyday.homeassistant.tools import HABackupTool

    assert HABackupTool().requires_confirmation({"action": "create"}, None)


def test_dashboard_get_and_draft(ha, fake_ha):
    context, events = make_context(ha)
    got = run_tool(tool("ha_dashboard"), {"action": "get"}, context, events, ha, None)
    assert "Lovelace dashboard \"Home\" with 1 views" in got.output
    auto = run_tool(tool("ha_dashboard"), {"action": "get", "dashboard": "missing"}, context, events, ha, None)
    assert "auto-generated" in auto.output
    draft = "views:\n  - title: Night\n    cards:\n      - type: entities\n        entities: [light.bedroom, light.attic]\n      - entity: x\n"
    result = run_tool(tool("ha_dashboard"), {"action": "draft", "yaml": draft}, context, events, ha, None)
    assert "light.attic" in result.output.split("do not exist")[1] and "a card without type" in result.output
    assert result.files and result.files[0].read_text(encoding="utf-8").startswith("views:")


def test_cameras_hook(ha, fake_ha, tmp_path):
    from engine.domains.everyday.homeassistant import cameras

    context, events = make_context(ha)
    found, problem = asyncio.run(cameras.list_cameras(context))
    assert problem == "" and found == [{"id": "camera.front_door", "name": "Front Door Camera", "area": "Living Room",
                                        "state": "idle", "brand": "Reolink", "model": "", "motion_detection": None}]
    path, problem = asyncio.run(cameras.snapshot(context, "camera.front_door", tmp_path))
    assert problem == "" and path.suffix == ".png" and path.read_bytes().startswith(b"\x89PNG")
    second, _ = asyncio.run(cameras.snapshot(context, "camera.front_door", tmp_path))
    assert second != path
    url, problem = asyncio.run(cameras.stream_url(context, "camera.front_door"))
    assert url == fake_ha.url + "/api/hls/abc/master_playlist.m3u8"
    assert asyncio.run(cameras.snapshot(context, "light.kitchen", tmp_path))[1] == "light.kitchen is not a camera"
    assert cameras.MODULE.key == "homeassistant"


def test_home_assistant_cameras_reach_the_cameras_agent(ha, fake_ha):
    """The module is registered by the agent: camera_snapshot takes a Home Assistant camera by name or entity id."""
    import engine.domains.everyday.homeassistant.agent  # noqa: F401  (registers the module)
    from engine.domains.everyday.cameras import modules
    from engine.domains.everyday.cameras.tools import CameraSnapshotTool

    module = modules.get_module("homeassistant")
    assert module is not None and module.available(ha) and module.snapshot is not None
    context, _ = make_context(ha)
    listed = asyncio.run(module.list_cameras(context))
    assert [(c["id"], c["source"]) for c in listed] == [("camera.front_door", "homeassistant")]
    for name in ("Front Door Camera", "camera.front_door"):
        result = asyncio.run(CameraSnapshotTool().run({"camera": name}, context))
        assert result.ok and "(Home Assistant) saved [id" in result.output, result.output
        assert result.files and result.files[0].read_bytes().startswith(b"\x89PNG")
    unknown = asyncio.run(CameraSnapshotTool().run({"camera": "Back Garden"}, context))
    assert not unknown.ok and "(Home Assistant)" not in unknown.output
    remote, _ = make_context(ha, model_name="gpt-oss:120b-cloud")      # home data never reaches an online model
    refused = asyncio.run(CameraSnapshotTool().run({"camera": "camera.front_door"}, remote))
    assert not refused.ok and "Home Assistant: Home data stays on this computer" in refused.output


def test_home_assistant_camera_module_is_unavailable_until_configured(services):
    from engine.domains.everyday.homeassistant import cameras

    assert cameras.MODULE.available(services) is False


# --------------------------------------------------------------------------- #
# Online consent (remote URL) and network users
# --------------------------------------------------------------------------- #

def test_remote_url_asks_consent_before_any_contact(ha, fake_ha, monkeypatch):
    from engine.domains.everyday.homeassistant import access, config

    monkeypatch.setattr(config, "is_local_url", lambda url: False)
    context, events = make_context(ha)
    result = run_tool(tool("ha_state"), {"names": ["front door"]}, context, events, ha, "deny")
    assert not result.ok and "did not allow" in result.output and fake_ha.requests == []
    assert dialogs(events)[0].data["tool"] == "online:homeassistant_remote"
    unattended, unattended_events = make_context(ha, interactive=False)
    result = run_tool(tool("ha_state"), {"names": ["front door"]}, unattended, unattended_events, ha, None)
    assert "has not allowed it yet" in result.output and fake_ha.requests == []
    events.clear()
    result = run_tool(tool("ha_state"), {"names": ["front door"]}, context, events, ha, "allow_always")
    assert result.ok and fake_ha.requests
    assert access.REMOTE_SERVICE.consent and not access.LOCAL_SERVICE.consent


def test_local_url_is_declared_without_dialog(ha, fake_ha):
    context, events = make_context(ha)
    run_tool(tool("ha_state"), {"names": ["front door"]}, context, events, ha, None)
    assert any(e.type == "status" and "Home Assistant (your server)" in json.dumps(e.data) for e in events)


def test_network_user_sees_only_allowed_areas(ha, fake_ha):
    from engine.domains.everyday.homeassistant import config

    context, events = make_context(ha, restricted=True, user_id="u-guest")
    refused = run_tool(tool("ha_state"), {"names": ["kitchen light"]}, context, events, ha, None)
    assert not refused.ok and "reserved to the owner" in refused.output and fake_ha.requests == []
    config.save(ha.settings, network_users={"u-guest": {"areas": ["Kitchen"], "control": True}})
    listed = run_tool(tool("ha_state"), {"domain": "light"}, context, events, ha, None)
    assert "light.kitchen" in listed.output and "living_room" not in listed.output
    hidden = run_tool(tool("ha_control"), {"service": "unlock", "targets": ["front door"]}, context, events, ha, None)
    assert not hidden.ok and fake_ha.calls == []
    done = run_tool(tool("ha_control"), {"service": "turn_on", "targets": ["coffee machine"]}, context, events, ha,
                    "allow_once")
    assert done.ok and fake_ha.calls[-1]["data"]["entity_id"] == ["switch.coffee_machine"]
    for name, arguments in (("ha_config", {"action": "list"}), ("ha_troubleshoot", {}), ("ha_system", {}),
                            ("ha_template", {"template": "x"})):
        assert "reserved to the owner" in run_tool(tool(name), arguments, context, events, ha, None).output
    config.save(ha.settings, network_users={"u-guest": {"areas": ["Kitchen"], "control": False}})
    read_only = run_tool(tool("ha_control"), {"service": "turn_off", "targets": ["coffee machine"]}, context, events,
                         ha, None)
    assert not read_only.ok and "not control" in read_only.output


def test_d64_control_asks_even_with_full_access_and_always_allow(ha, fake_ha):
    """D64: Home Assistant control always shows its dialog: full access and "always allow" never approve it."""
    context, events = make_context(ha)
    ha.permissions.set_full_access(context.conversation_id, True)
    control = tool("ha_control")
    assert control.always_confirm({"service": "turn_off"}, context)
    first = run_tool(control, {"service": "turn_off", "targets": ["kitchen light"]}, context, events, ha,
                     "allow_always")
    assert first.ok and len(dialogs(events)) == 1
    second = run_tool(control, {"service": "turn_on", "targets": ["kitchen light"]}, context, events, ha,
                      "allow_once")
    assert second.ok and len(dialogs(events)) == 2         # asked again: "always allow" did not stick
