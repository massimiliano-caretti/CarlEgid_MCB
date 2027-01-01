"""
The Home Assistant domain agent in CarlEgid (engine/domains/everyday/homeassistant/agent.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file names (attached or
    written) and "@homeassistant", never on near-miss sentences with common words;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to domain agents off; a home turn offers the agent with
    the same enum and turn note in every request; the next unrelated turn is identical again;
  - a delegated run: its tools (no delegation), the playbook, a state read from the FAKE Home Assistant, and an action
    whose dialog the loop leaves to the tool (the dialog lists the resolved entities);
  - dependencies: the missing message of each one for Linux / Windows / macOS, ESPHome missing / present;
  - access: owner only unless the owner opened it to a network user (then offered and run, limited to their areas);
    the main-loop ha_state is keyword-only and refused to network users;
  - Settings routes: owner only, the token never returned, the connection test against the fake server.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.support.fakes.ha_fake_server import TOKEN, running_fake_ha
from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture()
def fake_ha():
    with running_fake_ha() as fake:
        yield fake


def _connect(services, fake, monkeypatch):
    from engine.domains.everyday.homeassistant import config

    monkeypatch.delenv("CARLEGID_HA_TOKEN", raising=False)
    config.save(services.settings, url=fake.url)
    config.token_store(services.settings).save(TOKEN)


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = registry.get("homeassistant")
    assert "engine.domains.everyday.homeassistant.agent" in registry.BUILTIN_MODULES
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert {"ha_control", "ha_config_write", "ha_backup"}.isdisjoint(agent.auto_tools)     # never automatic
    from engine.domains.everyday.homeassistant.tools import AGENT_TOOLS
    names = {cls.name for cls in AGENT_TOOLS}
    assert set(agent.auto_tools) <= names | {"ha_state"}
    assert all(cls().read_only for cls in AGENT_TOOLS if cls.name in agent.auto_tools)


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    async def broken(model, texts):
        raise RuntimeError("no embeddings in this test: deterministic matches only")

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]),
                               memory=SimpleNamespace(embedding_model="emb"))
    services = SimpleNamespace(settings=settings, ollama=SimpleNamespace(embed=broken))
    candidates = [c for c in registry.candidates(settings, False) if c.name == "homeassistant"]
    decision = asyncio.run(decide(services, candidates, text, files or []))
    return decision.offered[0].reason if decision.offered else ""


@pytest.mark.parametrize("text", [
    "spegni le luci del soggiorno", "accendi il riscaldamento", "abbassa le tapparelle della cucina",
    "metti il termostato a 20 gradi", "turn off the living-room lights", "turn off the kitchen lights please",
    "set the thermostat to 20", "is my Home Assistant up to date?", "my zigbee plug is unavailable",
    "add a card to the lovelace dashboard", "show the energy dashboard of this month", "domotica: cosa è acceso?",
    "how do I flash this ESPHome node?", "kitchen lights at 30%",
])
def test_offered_on_triggers(text):
    assert _decide(text) == "trigger"


@pytest.mark.parametrize("text", [
    "describe the lighting of this painting", "la scena del film era bellissima", "the energy of a photon",
    "automate my git workflow", "what is the temperature on Mars?", "lock the database row before the update",
    "scrivi una mail a Marco", "turn the page and read the next chapter", "the light of the stars",
])
def test_near_misses_not_offered(text):
    assert _decide(text) == ""


def test_offered_on_files_and_mention():
    assert _decide("what does this do?", files=["automations.yaml"]) == "file"
    assert _decide("check scripts.yaml for mistakes") == "file"
    assert _decide("look at ui-lovelace.yaml") == "file"
    assert _decide("read config.yaml") == ""
    assert _decide("@homeassistant what is on?") == "mention"


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_home_turns_offered(services, tmp_path, monkeypatch):
    # The small window dropped the past notes mid-turn once each note gained its Calendar line (window._notes_need_room,
    # by design): this test is about the offer, not that pressure, so only that trigger is off here
    monkeypatch.setattr("engine.llm.context.context_builder.window.TURN_NOTES_MAX_SHARE", 1.0)
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    from engine.domains.framework import registry
    # The other built-in agents stay out: with the test embeddings their similarity to any sentence is noise
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"homeassistant"})
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "homeassistant" not in _enum(plain) and "ha_state" not in plain["schemas"]

    for message, reason in (("spegni le luci del soggiorno", "trigger"), ("check automations.yaml please", "file"),
                            ("@homeassistant what is on?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert all(_enum(r)[-1] == "homeassistant" for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- homeassistant: domain agent (Home Assistant): controls and explains" in everything
        notes = {json.dumps(r["messages"][:2], ensure_ascii=False) for r in requests}
        assert len(notes) == 1                                       # same prompt and turn note in every request
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_offered_only_when_opened(services, tmp_path, monkeypatch):
    from engine.domains.everyday.homeassistant import config

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "spegni le luci della cucina", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "homeassistant" not in json.dumps(request["messages"]) and "homeassistant" not in request["schemas"]
    config.save(services.settings, network_users={"lan-user": {"areas": ["kitchen"]}})
    start = len(seen)
    _turn(runner, fake, conversation, "spegni le luci della cucina", user_id="lan-user", restricted=True,
          computer_access=False)
    assert _enum(first_request(seen, start))[-1] == "homeassistant"


# --------------------------------------------------------------------------- #
# Delegated runs
# --------------------------------------------------------------------------- #

def _context(services, restricted=False, user_id=None, interactive=True):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL, user_id=user_id)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, user_id=user_id, interactive=interactive,
                          computer_access=not restricted)
    return context, events


def _run(services, context, events, task, decision="allow_once"):
    from engine.agents.specialists.specialist_runner import run_specialist

    async def scenario():
        job = asyncio.create_task(run_specialist("homeassistant", task, context))
        while not job.done():
            await asyncio.sleep(0.01)
            for event in events:
                if event.type == "permission_request" and not event.data.get("_answered"):
                    event.data["_answered"] = True
                    services.permissions.resolve(event.data["request_id"], decision)
        return await job
    return asyncio.run(scenario())


def test_delegated_run_reads_states_from_the_fake_server(services, fake_ha, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _connect(services, fake_ha, monkeypatch)
    context, events = _context(services)
    start = len(seen)
    fake.scripts = [call("ha_state", names=["front door"], domain="lock"),
                    {"message": {"content": "The front door is locked."}, "done": True}]
    report, _ = _run(services, context, events, "is the front door locked?")
    assert report == "The front door is locked."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    from engine.domains.everyday.homeassistant.tools import AGENT_TOOLS
    assert set(first["tools"]) == {"ha_state", "read_file"} | {cls.name for cls in AGENT_TOOLS}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Home Assistant" agent' in system and "## Method (Home Assistant)" in system
    assert "Home Assistant (your server)" in system and "File formats of your field" in system
    assert "lock.front_door \\\"Front Door\\\" [Living Room]: locked" in json.dumps(second["messages"])
    assert not [e for e in events if e.type == "permission_request"]             # a read: no dialog


def test_delegated_action_dialog_lists_the_entities(services, fake_ha, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _connect(services, fake_ha, monkeypatch)
    context, events = _context(services)
    fake.scripts = [call("ha_control", service="turn_on", targets=["coffee machine"]),
                    {"message": {"content": "Done."}, "done": True}]
    _run(services, context, events, "turn on the coffee machine")
    asked = [e for e in events if e.type == "permission_request"]
    assert len(asked) == 1 and "switch.coffee_machine \"Coffee Machine\" [Kitchen]: off" in asked[0].data["summary"]
    assert fake_ha.calls == [{"domain": "switch", "service": "turn_on", "data": {"entity_id": ["switch.coffee_machine"]}}]


def test_delegated_unlock_always_asks_even_with_full_access(services, fake_ha, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _connect(services, fake_ha, monkeypatch)
    context, events = _context(services)
    services.permissions.set_full_access(context.conversation_id, True)
    fake.scripts = [call("ha_control", service="lock.unlock", targets=["front door"]),
                    {"message": {"content": "Not unlocked."}, "done": True}]
    _run(services, context, events, "unlock the front door", decision="deny")
    asked = [e for e in events if e.type == "permission_request"]
    assert len(asked) == 1 and "a lock" in asked[0].data["warning"] and fake_ha.calls == []


def test_network_user_runs_only_when_opened(services, fake_ha, tmp_path, monkeypatch):
    from engine.domains.framework.registry import domain_run
    from engine.domains.everyday.homeassistant import config

    setup(services, tmp_path, monkeypatch)
    _connect(services, fake_ha, monkeypatch)
    context, events = _context(services, restricted=True, user_id="lan-user")
    assert domain_run("homeassistant", context) is None
    config.save(services.settings, network_users={"lan-user": {"areas": ["kitchen"], "control": True}})
    run = domain_run("homeassistant", context)
    assert run is not None and "ha_control" in {t.name for t in run.extra_tools}


# --------------------------------------------------------------------------- #
# Main-loop tool
# --------------------------------------------------------------------------- #

def test_main_loop_ha_state_keyword_only_and_owner_only(services):
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.tools.framework.base import ToolContext

    tool = services.tools.get("ha_state")
    assert tool is not None and tool.keyword_only and tool.owner_only
    selector = services.tool_selector
    assert selector._optional_keyword_tools("is the front door locked?") == ["ha_state"]
    assert selector._optional_keyword_tools("la tapparella della cucina è chiusa?") == ["ha_state"]
    assert selector._optional_keyword_tools("what is the weather in rome?") == []
    assert services.permissions.policy_for("ha_state") == "auto"
    assert services.permissions.policy_for("ha_control") == "ask"

    async def emit(event):
        return None

    network = ToolContext(conversation_id="c", model_name=MODEL, services=services, emit=emit, restricted=True,
                          computer_access=False)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {}, network))


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_for_every_os():
    from engine.domains.framework import dependencies
    from engine.domains.everyday.homeassistant.agent import AGENT

    for dep in AGENT.dependencies:
        for os_name, label in (("linux", "Linux"), ("windows", "Windows"), ("macos", "macOS")):
            text = dependencies.missing_message(dep, os_name)
            assert f"{dep.label} is not installed" in text and f"On {label}: `" in text and dep.licence in text
    esphome = next(d for d in AGENT.dependencies if d.key == "esphome")
    assert dependencies.install_command(esphome, "macos") == "brew install esphome"


def test_esphome_check_missing_then_present(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.homeassistant.tools import HAESPHomeCheckTool

    node = tmp_path / "node.yaml"
    node.write_text("esphome:\n  name: n\n", encoding="utf-8")
    context, _ = _context(services)
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    result = asyncio.run(HAESPHomeCheckTool().run({"path": str(node)}, context))
    assert not result.ok and "ESPHome is not installed: ask the user to install it" in result.output
    program = tmp_path / "esphome"
    program.write_text("#!/bin/sh\necho 'INFO Reading configuration'\necho 'INFO Configuration is valid!'\n",
                       encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IEXEC)
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: str(program))
    result = asyncio.run(HAESPHomeCheckTool().run({"path": str(node)}, context))
    assert result.ok and "VALID" in result.output and str(program) in result.output
    dependencies.clear_cache()


# --------------------------------------------------------------------------- #
# Settings routes
# --------------------------------------------------------------------------- #

def test_settings_routes_owner_only_and_token_never_returned(isolated_settings, fake_ha, monkeypatch):
    from engine.main import create_app

    monkeypatch.delenv("CARLEGID_HA_TOKEN", raising=False)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        network = TestClient(app, client=("192.168.1.50", 50000))
        assert network.get("/api/homeassistant").status_code in (401, 403)
        assert network.put("/api/homeassistant/token", json={"token": TOKEN}).status_code in (401, 403)
        assert local.post("/api/homeassistant/test").status_code == 409
        assert local.put("/api/homeassistant", json={"url": "ftp://x"}).status_code == 400
        state = local.put("/api/homeassistant", json={"url": fake_ha.url + "/api"}).json()
        assert state["url"] == fake_ha.url and state["local"] is True and state["token_set"] is False
        assert local.put("/api/homeassistant/token", json={"token": "x"}).status_code == 400
        state = local.put("/api/homeassistant/token", json={"token": TOKEN}).json()
        assert state["token_set"] and state["token_source"] == "file" and TOKEN not in json.dumps(state)
        secret = app.state.services.settings.paths.data_dir / "secrets" / "homeassistant_token"
        assert stat.S_IMODE(os.stat(secret).st_mode) == 0o600
        assert local.post("/api/homeassistant/test").json() == {"ok": True, "version": "2026.10.0",
                                                               "location_name": "Casa Test", "local": True}
        users = local.put("/api/homeassistant", json={"network_users": {"u1": {"areas": ["kitchen"]}}}).json()
        assert users["network_users"] == {"u1": {"areas": ["kitchen"], "entities": [], "control": True}}
        assert TOKEN not in json.dumps(local.get("/api/homeassistant").json())
        assert local.delete("/api/homeassistant/token").json()["token_set"] is False
