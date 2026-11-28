"""
Regression (live, 2026-10-06): in a chat that still had a smoke-test project folder open, "generate an image of a
paraglider" ran in coding mode, generate_image was not offered and the model answered "I cannot generate images";
it also applied "white background, red circles" preferences that the smoke tests had saved through `remember`.
"""

import asyncio
from pathlib import Path

import pytest

from engine.agents.tool_choice.tool_selector import ToolSelector
from engine.coding.turn.task_detection import is_coding_request, is_media_request
from engine.tools.framework.base import ToolContext
from engine.tools.personal.memory import RememberTool
from engine.tools.personal.skills import SaveSkillTool

# Italian and English sample inputs on purpose: they simulate what users type
MEDIA = [
    "voglio che mi generi l'immagine di un parapendio che vola in montagna sopra un prato a bassa quota",
    "adesso vorrei una foto delle montagne",
    "fammi un video di un gatto che salta",
    "generate an image of a dog on the beach",
    "draw a portrait of a sailor",
]
STILL_CODING = [
    "fix the bug in app.py",
    "aggiungi il test per la funzione main",
    "genera le icone PNG con uno script Python",
    "carica l'immagine nel README",
    "create a logo component in React",
]


@pytest.mark.parametrize("text", MEDIA)
def test_media_requests_are_not_coding_even_with_a_project_open(text):
    assert is_media_request(text)
    assert not is_coding_request(text, project_open=True)


@pytest.mark.parametrize("text", STILL_CODING)
def test_code_requests_in_a_project_stay_coding(text):
    assert is_coding_request(text, project_open=True)


def test_image_request_in_coding_mode_still_offers_generate_image(services):
    selector = ToolSelector(services.tools, services.ollama, "missing-model")
    tools = asyncio.run(selector.select("crea una foto di un parapendio sopra una montagna", True,
                                        conversation_id="c1", coding=True))
    assert "generate_image" in [t.name for t in tools]


def context(services, learn: bool) -> ToolContext:
    async def emit(event):
        return None

    ctx = ToolContext(conversation_id="c-smoke", model_name="m", services=services, emit=emit)
    ctx.learn = learn
    return ctx


def test_remember_saves_nothing_in_a_turn_that_must_not_learn(services):
    result = asyncio.run(RememberTool().run(
        {"type": "user", "description": "Visual preferences", "content": "White background and red circles"},
        context(services, learn=False)))
    assert "Not saved" in result.output
    assert services.long_term_memory.list_all(None) == []
    saved = asyncio.run(RememberTool().run(
        {"type": "user", "description": "Name", "content": "The user is called Max"}, context(services, learn=True)))
    assert "Memory saved" in saved.output and len(services.long_term_memory.list_all(None)) == 1


def test_forget_deletes_nothing_in_a_turn_that_must_not_learn(services):
    from engine.tools.personal.memory import ForgetTool

    asyncio.run(RememberTool().run({"type": "user", "name": "name", "description": "Name", "content": "Max"},
                                   context(services, learn=True)))
    refused = asyncio.run(ForgetTool().run({"name": "name"}, context(services, learn=False)))
    assert not refused.ok and "Not deleted" in refused.output
    assert len(services.long_term_memory.list_all(None)) == 1
    assert asyncio.run(ForgetTool().run({"name": "name"}, context(services, learn=True))).ok


def test_save_skill_saves_nothing_in_a_turn_that_must_not_learn(services):
    result = asyncio.run(SaveSkillTool().run(
        {"name": "red_circle", "description": "draws a red circle", "code": "print('circle')"},
        context(services, learn=False)))
    assert "Not saved" in result.output


class FakeTransport:
    """In-memory engine API: just enough for the smoke script's sweep of leftover chats."""

    def __init__(self, rows):
        self.rows = rows
        self.deleted = []

    def call(self, method, path, body=None):
        if method == "GET" and path == "/api/conversations":
            return 200, self.rows
        if method == "DELETE":
            self.deleted.append(path.rsplit("/", 1)[-1])
            return 200, {"ok": True}
        return 404, {}


def test_smoke_sweep_removes_only_leftover_test_chats(tmp_path):
    import json
    import sys
    from tests.support.script_folders import add_script_folders
    add_script_folders("release")
    import smoke_live
    from smoke_live import SMOKE_TITLE, LogWatch, Smoke, SmokeOptions

    # Only the chats the script recorded as its own (by id) are leftovers: a user's chat with the smoke title
    # or a smoke-like folder name is never deleted
    ledger = tmp_path / "smoke.json"
    ledger.write_text(json.dumps(["a", "b"]), encoding="utf-8")
    transport = FakeTransport([
        {"id": "a", "title": SMOKE_TITLE, "code_folder": None},
        {"id": "b", "title": "Notizie di cronaca su Bologna", "code_folder": "/tmp/carlegid-smoke-x1"},
        {"id": "c", "title": "My real chat", "code_folder": "/home/me/project"},
        {"id": "d", "title": SMOKE_TITLE, "code_folder": None},
    ])
    smoke = Smoke(transport, SmokeOptions(model="m"), LogWatch(Path("/nonexistent.log")), smoke_live.ChatLedger(ledger))
    assert smoke.sweep_leftovers() == 2
    assert transport.deleted == ["a", "b"]
