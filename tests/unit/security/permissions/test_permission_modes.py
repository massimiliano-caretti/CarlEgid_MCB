"""
The named permission modes of a chat and the permission profiles (engine/security/permissions/permission_modes.py):
the turn's mode from the request or the older switches, what a network user and a project preset allow, the profile
of the chat or its project layered into the rules, the toolbox that keeps the chosen profile, the typed route.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.security.permissions import permission_modes as modes
from engine.security.permissions import rule_sources


@pytest.fixture(autouse=True)
def _fresh_file_cache():
    rule_sources.reset_cache()
    yield
    rule_sources.reset_cache()


def request(**fields):
    base = {"permission_mode": None, "plan_mode": False, "full_access": False, "restricted": False}
    return SimpleNamespace(**{**base, **fields})


# --------------------------------------------------------------------------- #
# The turn's mode
# --------------------------------------------------------------------------- #

def test_names_as_claude_code_writes_them():
    assert modes.normalise("acceptEdits") == modes.ACCEPT_EDITS and modes.normalise("default") == modes.ASK
    assert modes.normalise("bypassPermissions") == modes.FULL and modes.normalise("plan") == modes.PLAN
    assert modes.normalise("yolo") is None and modes.normalise(None) is None


def test_turn_mode_from_the_request_and_from_the_older_switches():
    chat = {"permission_mode": "accept_edits", "plan_mode": False}
    mode = modes.turn_mode(request(permission_mode="plan"), chat, False, None, False)
    assert (mode.mode, mode.plan_mode, mode.full_access, mode.accept_edits, mode.stored) == ("plan", True, False, False,
                                                                                           "accept_edits")
    # An older client sends only its two switches: they decide, the stored accept_edits holds under them
    assert modes.turn_mode(request(plan_mode=True), chat, False, None, False).mode == "plan"
    assert modes.turn_mode(request(full_access=True), chat, False, None, False).mode == "full"
    legacy = modes.turn_mode(request(), chat, False, None, False)
    assert legacy.mode == "accept_edits" and legacy.accept_edits and legacy.stored == "accept_edits"
    assert modes.turn_mode(request(), {"plan_mode": True}, False, None, False).mode == "ask"   # plan off, as before
    # "full" is never remembered: the stored mode stays the one under it
    assert modes.turn_mode(request(permission_mode="full"), chat, False, None, False).stored == "accept_edits"
    assert modes.turn_mode(request(permission_mode="ask"), chat, False, None, False).stored == "ask"


def test_a_network_user_and_a_project_preset_never_widen():
    for wanted in ("full", "accept_edits"):
        assert modes.turn_mode(request(permission_mode=wanted, restricted=True), {}, False, None, False).mode == "ask"
        assert modes.turn_mode(request(permission_mode=wanted), {}, False, None, True).mode == "ask"
    assert modes.turn_mode(request(permission_mode="plan", restricted=True), {}, False, None, False).mode == "plan"


def test_a_new_chat_starts_in_its_profiles_mode_unless_another_was_chosen():
    profile = modes.PermissionProfile("reviewer", modes.ACCEPT_EDITS)
    assert modes.turn_mode(request(permission_mode="ask"), {}, True, profile, False).mode == "accept_edits"
    assert modes.turn_mode(request(permission_mode="plan"), {}, True, profile, False).mode == "plan"
    assert modes.turn_mode(request(permission_mode="ask"), {}, False, profile, False).mode == "ask"   # an old chat


def test_public_mode_and_inside():
    assert modes.public_mode({"plan_mode": True, "permission_mode": "accept_edits"}) == "plan"
    assert modes.public_mode({"permission_mode": "accept_edits"}) == "accept_edits"
    assert modes.public_mode({"permission_mode": "full"}) == "ask" and modes.public_mode(None) == "ask"


def test_inside_the_project(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj-other").mkdir()
    assert modes.inside(tmp_path / "proj" / "a.py", tmp_path / "proj")
    assert not modes.inside(tmp_path / "proj-other" / "a.py", tmp_path / "proj")
    assert not modes.inside(tmp_path / "proj" / ".." / "x", tmp_path / "proj")


# --------------------------------------------------------------------------- #
# Profiles
# --------------------------------------------------------------------------- #

def profile_settings(**profiles):
    return SimpleNamespace(agent=SimpleNamespace(permission_profiles=profiles, permission_rules={}))


def test_profiles_are_read_and_full_is_never_a_profiles_mode():
    problems: list[str] = []
    found = modes.profiles(profile_settings(
        reviewer={"mode": "acceptEdits", "allow": ["Bash(npm test:*)"], "deny": ["Bash(git push:*)"]},
        reckless={"mode": "full"}, broken="not a mapping"), problems)
    assert set(found) == {"reviewer", "reckless"}
    assert found["reviewer"].mode == "accept_edits" and found["reviewer"].rules["deny"] == ["Bash(git push:*)"]
    assert found["reckless"].mode == "ask" and any("reckless" in p for p in problems)


def test_toolbox_keeps_the_profile_and_with_profile_sets_and_clears_it():
    raw = modes.with_profile(json.dumps({"deny": ["email"]}), "reviewer")
    assert modes.toolbox_profile(raw) == "reviewer" and json.loads(raw)["deny"] == ["email"]
    assert modes.toolbox_profile(modes.with_profile(raw, "")) == ""
    assert modes.with_profile(None, "") == ""
    from engine.agents.tool_choice.toolbox import validate_toolbox
    kept = validate_toolbox({"allow": [], "deny": ["email"]}, ["email"], previous=raw)   # the groups dialog
    assert modes.toolbox_profile(kept) == "reviewer"
    only = validate_toolbox({"permission_profile": "reviewer"}, [])
    assert json.loads(only) == {"allow": [], "deny": [], "permission_profile": "reviewer"}


def test_the_chats_profile_wins_over_its_projects_and_its_rules_are_layered(services):
    services.settings.agent.permission_profiles = {
        "careful": {"mode": "ask", "ask": ["Bash(git commit:*)"]},
        "reviewer": {"mode": "accept_edits", "deny": ["WebFetch"], "allow": ["Bash(npm test:*)"]}}
    services.settings.agent.permission_rules = {"deny": ["Bash(git push:*)"]}
    project = services.projects.create(None, "Shop")
    services.projects.update(project["id"], toolbox=modes.with_profile(None, "careful"))
    chat = services.conversations.create_conversation(project_id=project["id"])
    assert modes.chosen_profile(services, chat) == ("careful", "project")
    sources = {(r.text, r.source) for r in rule_sources.rules_for_conversation(services, chat, None).rules}
    assert sources == {("Bash(git push:*)", "settings"), ("Bash(git commit:*)", "profile careful")}
    chat = services.conversations.update_conversation(chat["id"], toolbox=modes.with_profile(None, "reviewer"))
    assert modes.chosen_profile(services, chat) == ("reviewer", "chat")
    ruleset = rule_sources.rules_for_conversation(services, chat, None)
    assert {(r.text, r.source) for r in ruleset.rules} == {
        ("Bash(git push:*)", "settings"), ("WebFetch", "profile reviewer"), ("Bash(npm test:*)", "profile reviewer")}
    # A network user's turn: the profile's allow rules never widen what they can do
    restricted = rule_sources.rules_for_conversation(services, chat, None, restricted=True)
    assert {r.text for r in restricted.rules} == {"Bash(git push:*)", "WebFetch"}
    # A name the settings no longer define: no profile
    services.settings.agent.permission_profiles = {}
    assert modes.profile_for(services, chat) is None


# --------------------------------------------------------------------------- #
# The typed route
# --------------------------------------------------------------------------- #

def test_the_mode_route_reads_switches_and_refuses_full(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:     # the owner, from this computer
        services = client.app.state.services
        services.settings.agent.permission_profiles = {"reviewer": {"mode": "accept_edits", "deny": ["WebFetch"]}}
        chat = services.conversations.create_conversation()
        state = client.get("/api/permission-modes", params={"conversation_id": chat["id"]}).json()
        assert state["mode"] == "ask" and state["modes"] == ["ask", "accept_edits", "plan", "full"]
        assert state["profile"] == "" and state["guardian"] == "off"
        assert [p["name"] for p in state["profiles"]] == ["reviewer"]

        answer = client.put("/api/permission-modes", json={"conversation_id": chat["id"], "mode": "accept_edits"})
        assert answer.status_code == 200 and answer.json()["mode"] == "accept_edits"
        assert services.conversations.get_conversation(chat["id"])["permission_mode"] == "accept_edits"
        assert services.permissions.accepts_edits(chat["id"])
        assert client.put("/api/permission-modes", json={"conversation_id": chat["id"], "mode": "plan"}).json()["mode"] == "plan"
        stored = services.conversations.get_conversation(chat["id"])
        assert stored["plan_mode"] and stored["permission_mode"] == "accept_edits"   # the mode under plan is kept
        assert not services.permissions.accepts_edits(chat["id"])

        refused = client.put("/api/permission-modes", json={"conversation_id": chat["id"], "mode": "full"})
        assert refused.status_code == 400 and "never remembered" in refused.json()["detail"]
        assert client.put("/api/permission-modes", json={"conversation_id": chat["id"], "mode": "nope"}).status_code == 400

        # Choosing a profile sets its mode; "" removes it
        chosen = client.put("/api/permission-modes", json={"conversation_id": chat["id"], "profile": "reviewer"}).json()
        assert chosen["profile"] == "reviewer" and chosen["profile_source"] == "chat" and chosen["mode"] == "accept_edits"
        missing = client.put("/api/permission-modes", json={"conversation_id": chat["id"], "profile": "ghost"})
        assert missing.status_code == 404
        cleared = client.put("/api/permission-modes", json={"conversation_id": chat["id"], "profile": ""}).json()
        assert cleared["profile"] == "" and cleared["mode"] == "accept_edits"
        assert client.get("/api/permission-modes", params={"conversation_id": "0" * 32}).status_code == 404


# --------------------------------------------------------------------------- #
# Auto mode (agent.auto_mode, off by default): Claude Code's Auto, the guardian at level auto for one chat
# --------------------------------------------------------------------------- #

def test_auto_mode_runs_only_when_it_is_switched_on():
    off, on = SimpleNamespace(agent=SimpleNamespace(auto_mode=False)), SimpleNamespace(agent=SimpleNamespace(auto_mode=True))
    assert not modes.auto_enabled(SimpleNamespace()) and not modes.auto_enabled(off) and modes.auto_enabled(on)
    assert modes.offered(off) == ["ask", "accept_edits", "plan", "full"]
    assert modes.offered(on) == ["ask", "accept_edits", "plan", "full", "auto"]           # Claude Code's order: last
    # On: a request for auto runs and is remembered with the chat
    chosen = modes.turn_mode(request(permission_mode="auto"), {}, False, None, False, auto_on=True)
    assert chosen.mode == "auto" and chosen.auto and chosen.stored == "auto" and not chosen.accept_edits
    # Off: asked for or left in a chat, it runs as ask
    assert modes.turn_mode(request(permission_mode="auto"), {}, False, None, False).mode == "ask"
    left = modes.turn_mode(request(), {"permission_mode": "auto"}, False, None, False)
    assert left.mode == "ask" and not left.auto and left.stored == "ask"
    # A network user and a project preset that ignores "approve all": never auto
    assert modes.turn_mode(request(permission_mode="auto", restricted=True), {}, False, None, False, auto_on=True).mode == "ask"
    assert modes.turn_mode(request(permission_mode="auto"), {}, False, None, True, auto_on=True).mode == "ask"
    assert modes.public_mode({"permission_mode": "auto"}) == "auto"
    assert modes.public_mode({"permission_mode": "auto"}, auto_on=False) == "ask"


def test_a_chat_in_auto_runs_the_guardian_at_level_auto_only_for_itself():
    from engine.agents.loop import mode_check
    from engine.security.permissions import guardian
    from engine.security.permissions.permission_manager import PermissionManager

    manager = PermissionManager({})
    settings = SimpleNamespace(agent=SimpleNamespace(permission_guardian="off", auto_mode=True))

    def loop_of(conversation):
        return SimpleNamespace(_services=SimpleNamespace(settings=settings, permissions=manager),
                               _ctx=SimpleNamespace(conversation_id=conversation))

    tool = SimpleNamespace(name="edit_file")
    assert mode_check.guardian_for(loop_of("c1"), tool, {}, None, None, "") is None      # guardian off, chat in ask
    manager.set_auto_mode("c1", True)
    assert manager.auto_mode("c1") and not manager.auto_mode("c2")
    assert mode_check.guardian_for(loop_of("c1"), tool, {}, None, None, "") is not None  # the chat in auto
    assert mode_check.guardian_for(loop_of("c2"), tool, {}, None, None, "") is None      # another chat: as before
    manager.set_auto_mode("c1", False)
    assert mode_check.guardian_for(loop_of("c1"), tool, {}, None, None, "") is None
    assert guardian.AUTO == "auto"


def test_the_mode_route_offers_and_accepts_auto_only_when_it_is_on(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        chat = services.conversations.create_conversation()
        refused = client.put("/api/permission-modes", json={"conversation_id": chat["id"], "mode": "auto"})
        assert refused.status_code == 400 and "agent.auto_mode" in refused.json()["detail"]
        assert "auto_mode" not in client.get("/api/editor/capabilities").json()["features"]

        services.settings.agent.auto_mode = True
        state = client.get("/api/permission-modes", params={"conversation_id": chat["id"]}).json()
        assert state["modes"][-1] == "auto"
        chosen = client.put("/api/permission-modes", json={"conversation_id": chat["id"], "mode": "auto"})
        assert chosen.status_code == 200 and chosen.json()["mode"] == "auto"
        assert services.permissions.auto_mode(chat["id"])
        assert services.conversations.get_conversation(chat["id"])["permission_mode"] == "auto"
        assert "auto_mode" in client.get("/api/editor/capabilities").json()["features"]
        client.put("/api/permission-modes", json={"conversation_id": chat["id"], "mode": "ask"})
        assert not services.permissions.auto_mode(chat["id"])
