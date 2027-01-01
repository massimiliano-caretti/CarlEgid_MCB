"""
Agent review I181 (Home Assistant, medium findings): a configuration write that acts on a lock, a heater or a gate
says so in its confirmation dialog.
"""

from __future__ import annotations

from tests.unit.domains.everyday.homeassistant.test_homeassistant_tools import (  # noqa: F401 (fixtures)
    dialogs,
    fake_ha,
    ha,
    make_context,
    run_tool,
    tool,
)


def test_config_entities_finds_ids_in_any_shape():
    from engine.domains.everyday.homeassistant import safety

    config = {"alias": "x", "actions": [{"action": "lock.unlock", "target": {"entity_id": ["lock.front_door"]}},
                                        {"action": "switch.turn_on", "target": {"entity_id": "switch.stufa, light.a"}}]}
    found = safety.config_entities(config)
    assert {"lock.front_door", "switch.stufa", "light.a"} <= set(found)
    reason = safety.config_reason(config, {})
    assert "lock.front_door is a lock" in reason and "stufa" in reason
    assert safety.config_reason({"actions": [{"target": {"entity_id": "light.kitchen"}}]}, {}) == ""


def test_config_write_dialog_names_the_critical_entities(ha, fake_ha):
    context, events = make_context(ha)
    text = ("alias: Unlock at dawn\ntriggers:\n  - trigger: sun\n    event: sunrise\nactions:\n"
            "  - action: lock.unlock\n    target:\n      entity_id: lock.front_door\n")
    result = run_tool(tool("ha_config_write"), {"action": "save", "kind": "automation", "yaml": text}, context,
                      events, ha, "deny")
    assert not result.ok
    dialog = dialogs(events)[0].data
    assert "lock.front_door" in str(dialog.get("warning") or "") + str(dialog.get("summary") or "")
    assert "security- or safety-relevant" in str(dialog)


def test_read_back_waits_for_a_cover_and_shows_a_thermostat_target():
    """An immediate read-back said 'closed -> closed' for a cover that was opening; a target change was invisible."""
    import asyncio
    from types import SimpleNamespace

    from engine.domains.everyday.homeassistant.tools.control import read_back

    reads = {"cover.garage": iter([{"state": "closed"}, {"state": "opening"}, {"state": "open"}]),
             "climate.living": iter([{"state": "heat", "attributes": {"temperature": 21}}]),
             "light.desk": iter([{"state": "on"}])}

    class Client:
        async def state(self, entity_id):
            return next(reads[entity_id])

    entity = lambda state, **attributes: SimpleNamespace(state=state, attributes=attributes)  # noqa: E731
    home = SimpleNamespace(entities={"cover.garage": entity("closed"), "climate.living": entity("heat", temperature=19),
                                     "light.desk": entity("off")})
    lines = asyncio.run(read_back(Client(), home, ["cover.garage", "climate.living", "light.desk"],
                                  settle_s=1.0, step_s=0.01))
    assert lines == ["- cover.garage: closed -> open", "- climate.living: heat -> heat (temperature 19 -> 21)",
                     "- light.desk: off -> on"]

    reads["cover.garage"] = iter([{"state": "opening"}] * 50)
    lines = asyncio.run(read_back(Client(), home, ["cover.garage"], settle_s=0.05, step_s=0.01))
    assert lines == ["- cover.garage: closed -> opening (still moving: the final state comes later)"]
