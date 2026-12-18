"""
Output styles (engine/assistant/style/output_styles.py), chosen next to the behaviour profile:

  - store: built-in styles fixed, custom styles per user (another user's style is invisible, cannot be changed or
    deleted, is ignored in a turn), saved and reloaded, removed with the account;
  - effective_profile: the style's directives after the persona's, before the spoken style; the default style, no
    style or an unknown one return the chat's profile itself (byte-identical prompt);
  - routes /api/output-styles: per user, from the network too, never another user's styles;
  - a multi-turn chat: the system prompt with the default style is byte-identical to the one without a style, and a
    chosen style reaches the prompt of its turn only.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from engine.assistant.style.behavior_profiles import BehaviorProfileStore
from engine.assistant.style.output_styles import BUILTIN_STYLES, DEFAULT_STYLE_ID, OutputStyleStore, style_directives
from engine.assistant.style.personas import COMPANION_GUARD_DIRECTIVES, SPOKEN_STYLE_DIRECTIVES, PersonaStore, effective_profile


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def test_builtin_styles_and_the_default_has_no_directives(tmp_path):
    store = OutputStyleStore(tmp_path / "styles.json")
    ids = [style.id for style in store.list(None)]
    assert ids[0] == DEFAULT_STYLE_ID and {"explanatory", "learning", "structured"} <= set(ids)
    assert store.get(DEFAULT_STYLE_ID, None).directives == ""
    assert all(style.directives for style in BUILTIN_STYLES if style.id != DEFAULT_STYLE_ID)
    with pytest.raises(ValueError):
        store.upsert({"id": "learning", "label": "Mine", "directives": "x"}, None)
    assert not store.delete("explanatory", None)


def test_custom_styles_belong_to_their_user(tmp_path):
    store = OutputStyleStore(tmp_path / "styles.json")
    mine = store.upsert({"label": "Lab notebook", "directives": "Numbered steps and a final checklist."}, "alice")
    assert mine.id == "lab-notebook" and mine.owner == "alice"
    assert store.get(mine.id, "bob") is None and mine.id not in {s.id for s in store.list("bob")}
    with pytest.raises(ValueError):
        store.upsert({"id": mine.id, "label": "Hijack", "directives": "x"}, "bob")
    assert not store.delete(mine.id, "bob")
    assert store.upsert({"label": "Lab notebook", "directives": "y"}, "alice").id == "lab-notebook-2"
    with pytest.raises(ValueError):
        store.upsert({"label": "Empty"}, "alice")              # a style without instructions is refused
    reloaded = OutputStyleStore(tmp_path / "styles.json")
    assert reloaded.get("lab-notebook", "alice").directives == "Numbered steps and a final checklist."
    assert reloaded.delete_user("alice") == 2
    assert [s.id for s in reloaded.list("alice")] == [s.id for s in BUILTIN_STYLES]


def test_a_corrupt_file_keeps_the_builtins(tmp_path):
    path = tmp_path / "styles.json"
    path.write_text("{not json", encoding="utf-8")
    assert [s.id for s in OutputStyleStore(path).list(None)] == [s.id for s in BUILTIN_STYLES]
    path.write_text('[{"id": "x"}, {"label": "no id"}, "text"]', encoding="utf-8")
    assert [s.id for s in OutputStyleStore(path).list(None)] == [s.id for s in BUILTIN_STYLES]


# --------------------------------------------------------------------------- #
# Composition with the profile and the persona
# --------------------------------------------------------------------------- #

def test_default_style_leaves_the_profile_unchanged(tmp_path):
    profiles = BehaviorProfileStore(tmp_path / "profiles.json")
    personas = PersonaStore(tmp_path / "personas.json")
    styles = OutputStyleStore(tmp_path / "styles.json")
    base = profiles.get("concise")
    for style_id in (None, "", DEFAULT_STYLE_ID, "unknown-style"):
        assert effective_profile(profiles, personas, "concise", None, None, styles=styles, style_id=style_id) is base
    # The same object as before output styles existed (no styles store at all)
    assert effective_profile(profiles, personas, "concise", None, None) is base
    assert style_directives(styles, DEFAULT_STYLE_ID, None) == ""


def test_style_comes_after_the_persona_and_before_the_spoken_style(tmp_path):
    profiles = BehaviorProfileStore(tmp_path / "profiles.json")
    personas = PersonaStore(tmp_path / "personas.json")
    styles = OutputStyleStore(tmp_path / "styles.json")
    turn = effective_profile(profiles, personas, "concise", "teacher", None, voice_mode=True, styles=styles, style_id="explanatory")
    text = turn.directives
    explanatory = styles.get("explanatory", None).directives
    assert text.index(COMPANION_GUARD_DIRECTIVES) < text.index(explanatory) < text.index(SPOKEN_STYLE_DIRECTIVES)
    assert 'Output style "Explanatory":' in text
    assert turn.options == profiles.get("precise").options            # the style never touches the sampling
    plain = effective_profile(profiles, personas, "balanced", None, None, styles=styles, style_id="structured")
    assert plain.directives == style_directives(styles, "structured", None)
    # Another user's custom style is ignored
    styles.upsert({"label": "Pirate", "directives": "Talk like a pirate."}, "alice")
    assert effective_profile(profiles, personas, "balanced", None, "bob", styles=styles, style_id="pirate") is profiles.get("balanced")
    assert "pirate" in effective_profile(profiles, personas, "balanced", None, "alice", styles=styles, style_id="pirate").directives


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@pytest.fixture()
def apps(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        mario = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        luigi = local.post("/api/auth/register", json={"username": "luigi", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        yield local, network, {"Authorization": f"Bearer {mario}"}, {"Authorization": f"Bearer {luigi}"}


def test_routes_are_per_user(apps):
    local, network, mario, luigi = apps
    created = network.post("/api/output-styles", json={"label": "Recipe card", "directives": "Ingredients, then steps."}, headers=mario)
    assert created.status_code == 200, created.text
    style_id = created.json()["id"]
    assert style_id in {s["id"] for s in network.get("/api/output-styles", headers=mario).json()}
    luigi_view = network.get("/api/output-styles", headers=luigi)
    assert luigi_view.status_code == 200 and style_id not in luigi_view.text and "Ingredients" not in luigi_view.text
    assert style_id not in local.get("/api/output-styles").text                   # nor the owner's own list
    # Luigi can neither change nor delete it
    assert network.post("/api/output-styles", json={"id": style_id, "label": "Mine", "directives": "x"}, headers=luigi).status_code == 400
    assert network.delete(f"/api/output-styles/{style_id}", headers=luigi).json() == {"deleted": False}
    assert network.post("/api/output-styles", json={"label": "", "directives": "x"}, headers=mario).status_code == 400
    assert network.post("/api/output-styles", json={"id": "learning", "label": "x", "directives": "x"}, headers=mario).status_code == 400
    assert network.delete(f"/api/output-styles/{style_id}", headers=mario).json() == {"deleted": True}


# --------------------------------------------------------------------------- #
# Multi-turn chat
# --------------------------------------------------------------------------- #

def test_chat_turns_default_style_is_byte_identical_and_a_style_reaches_its_turn(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    # No default style for the conversation turns (tests/unit/assistant/style/test_style_conversational.py covers it)
    services.settings.agent.default_output_style_conversation = ""
    explanatory =services.output_styles.get("explanatory", None).directives

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        events = []
        for style in (None, DEFAULT_STYLE_ID, "explanatory", None):
            fake.scripts = [{"message": {"content": "Hello there."}, "done": True}]
            events.append(await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation["id"], model=MODEL, language="en", message="Say hello", output_style=style))))
            await asyncio.gather(*runner._background, return_exceptions=True)
        return events

    events = asyncio.run(scenario())
    for turn in events:
        assert turn[-1]["type"] == "done" and not [e for e in turn if e["type"] == "error"]
    systems = [str(call[0]["content"]) for call in fake.calls if call and call[0].get("role") == "system"]
    assert len(systems) == 4
    assert systems[0] == systems[1]                          # default style: the very same bytes as no style
    assert explanatory in systems[2] and explanatory not in systems[0]
    assert systems[3] == systems[0]                          # the style does not stick to the chat
