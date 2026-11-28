"""
The home-safety tools (engine/tools/home_safety, HS10): registered only with home_safety.enabled (off, the registry
and the keyword offers are unchanged), keyword-only, owner only (a network user and a non-owner account are refused),
canonical definitions with schemas and annotations; arming asks every time; the test alert sends nothing.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.assistant.home_safety import alerts, monitor
from engine.core.settings.home_safety import HomeSafetySettings
from engine.tools.framework.base import ToolContext
from engine.tools.home_safety import register

NAMES = ["home_safety_status", "home_safety_arm", "home_safety_disarm", "home_safety_events", "home_safety_test_alert"]


class Registry:
    def __init__(self):
        self.tools = {}

    def get(self, name):
        return self.tools.get(name)

    def register(self, tool):
        self.tools[tool.name] = tool


class Selector:
    def __init__(self):
        self.added = []

    def add_keyword_tools(self, pattern, names):
        self.added.append((pattern, names))


class Users:
    def __init__(self, role):
        self.role = role

    def get(self, user_id):
        return {"id": user_id, "role": self.role}


def services(tmp_path, enabled=True, role="admin"):
    settings = SimpleNamespace(home_safety=HomeSafetySettings(enabled=enabled, sense_sounds=True),
                               personality=SimpleNamespace(), paths=SimpleNamespace(data_dir=tmp_path))
    return SimpleNamespace(settings=settings, tools=Registry(), tool_selector=Selector(), users=Users(role))


def context(svc, restricted=False, user_id="u1") -> ToolContext:
    async def emit(event):
        return None

    return ToolContext(conversation_id="c1", model_name="m", services=svc, emit=emit, user_id=user_id,
                       restricted=restricted)


def run(tool_name, svc, arguments=None, **more):
    return asyncio.run(svc.tools.get(tool_name).run(arguments or {}, context(svc, **more)))


def test_off_nothing_is_registered_or_offered(tmp_path):
    svc = services(tmp_path, enabled=False)
    assert register.register_home_safety_tools(svc) is False
    assert svc.tools.tools == {} and svc.tool_selector.added == []


def test_on_five_keyword_owner_only_tools_with_canonical_definitions(tmp_path):
    svc = services(tmp_path)
    assert register.register_home_safety_tools(svc) is True
    assert list(svc.tools.tools) == NAMES
    assert svc.tool_selector.added == [(register.KEYWORDS, tuple(NAMES))]
    import re

    pattern = re.compile(register.KEYWORDS)
    assert pattern.search("arma la sicurezza di casa") and pattern.search("home safety status")
    assert not pattern.search("make my code safe")
    for tool in svc.tools.tools.values():
        definition = tool.definition()
        assert tool.keyword_only and tool.owner_only and tool.group == "home_safety"
        assert definition.input_schema["type"] == "object" and definition.annotations.open_world_hint is False
        assert "home safety" in tool.description.lower() or "home-safety" in tool.description.lower()
    arm, disarm = svc.tools.get("home_safety_arm"), svc.tools.get("home_safety_disarm")
    assert arm.always_confirm({}, None) and disarm.always_confirm({}, None)
    assert svc.tools.get("home_safety_status").read_only and svc.tools.get("home_safety_events").read_only


def test_arm_events_test_alert_and_disarm(tmp_path):
    monitor.forget()
    svc = services(tmp_path)
    register.register_home_safety_tools(svc)
    assert "disarmed" in run("home_safety_status", svc).output
    assert "Armed." in run("home_safety_arm", svc).output
    tested = run("home_safety_test_alert", svc)
    assert tested.ok and alerts.NOT_CONFIGURED_TEXT in tested.output and "Nothing was sent" in tested.output
    events = run("home_safety_events", svc, {"decision": "test_alert"})
    assert "test_alert" in events.output and "alert not_configured" in events.output
    assert "Disarmed." in run("home_safety_disarm", svc).output
    assert "not a medical" in run("home_safety_status", svc).output.lower()


def test_only_the_owner_may_use_them(tmp_path):
    svc = services(tmp_path)
    register.register_home_safety_tools(svc)
    for name in NAMES:
        refused = run(name, svc, restricted=True)
        assert not refused.ok and "reserved to the owner" in refused.output
    other = services(tmp_path, role="user")
    register.register_home_safety_tools(other)
    assert not run("home_safety_arm", other).ok


def test_arming_is_refused_while_off(tmp_path):
    svc = services(tmp_path)
    register.register_home_safety_tools(svc)
    svc.settings.home_safety.enabled = False
    assert not run("home_safety_arm", svc).ok and not run("home_safety_test_alert", svc).ok
