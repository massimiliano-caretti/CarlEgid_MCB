"""
"Remember where I put this" with a photo (memory.photo_memories, engine/memory/photo_memories.py,
engine/tools/personal/photo_memory.py):
  - the photo store: per-user folders under CarlEgid's data, ids validated, replace / remove;
  - the frame of the current message: newest full-size camera frame, never a screen frame, a thumbnail or an old one;
  - the place: only for requests made at this computer and with location.lookup allowed, never a new lookup;
  - remember_where: one vision call (mocked), a memory + a photo, a card; recall_where: the photo again (also without
    embeddings); forget refuses such a memory; the memory routes: photo_url, the photo for its owner only, deleting
    the memory removes its photo;
  - ChatRunner, multi-turn: save in one turn, recall in the next; off = tools not registered, selection unchanged.
"""

from __future__ import annotations

import asyncio
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from engine.memory import photo_memories
from engine.memory.photo_memories import PhotoMemories, approximate_place, latest_camera_frame
from engine.storage.camera_frames import compact_camera_frames, save_camera_frame
from engine.tools.framework.base import ToolContext
from engine.tools.personal.memory import ForgetTool
from engine.tools.personal.photo_memory import RecallWhereTool, RememberWhereTool, register_photo_memory_tools

USER = "a" * 32
OTHER = "b" * 32


def image_bytes(size=(1280, 720), colour=(20, 120, 200)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, colour).save(output, format="JPEG")
    return output.getvalue()


async def _emit(event):
    return None


def context(services, conversation_id, user_id=None, restricted=False, learn=True):
    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=_emit,
                       user_id=user_id, restricted=restricted, learn=learn)


@pytest.fixture()
def photo_services(services):
    """Services with the feature on, no embeddings (text search) and a mocked vision model."""
    services.settings.memory.photo_memories = True
    calls = []

    async def describe_path(path, question=""):
        calls.append((Path(path).name, question))
        return "On the wooden shelf next to the front door, left of the blue bowl."

    async def no_embedding(text):
        return None

    services.vision.describe_path = describe_path
    services.long_term_memory._embed = no_embedding
    services.vision_calls = calls
    register_photo_memory_tools(services)
    return services


# ---------------------------------------------------------------------------
# Photo store
# ---------------------------------------------------------------------------

def test_store_is_per_user_and_validates_ids(tmp_path):
    store = PhotoMemories(tmp_path / "memory_photos")
    store.save("m" * 32, USER, b"jpeg-1", {"item": "keys"})
    assert (tmp_path / "memory_photos" / USER / f"{'m' * 32}.jpg").read_bytes() == b"jpeg-1"
    assert store.get("m" * 32, USER)["item"] == "keys"
    assert store.get("m" * 32, OTHER) is None and store.get("m" * 32, None) is None    # another user / the guest
    assert store.memory_ids(USER) == {"m" * 32} and store.memory_ids(OTHER) == set()
    store.save("m" * 32, USER, b"jpeg-2", {"item": "keys"})                            # replaced, not duplicated
    assert Path(store.get("m" * 32, USER)["path"]).read_bytes() == b"jpeg-2"
    with pytest.raises(ValueError):
        store.save("../../etc", USER, b"x", {})
    assert store.get("../x", USER) is None and store.memory_ids("../..") == set()
    assert not store.has_photo("m" * 32, "../" + USER)
    assert store.remove("m" * 32, USER) and not store.has_photo("m" * 32, USER)
    assert not list((tmp_path / "memory_photos" / USER).iterdir())
    store.save("g" * 32, None, b"guest", {})
    assert (tmp_path / "memory_photos" / "guest" / f"{'g' * 32}.jpg").exists()


def test_photos_live_under_carlegid_data(services):
    assert photo_memories.photo_store(services).root == services.settings.paths.data_dir / "memory_photos"


# ---------------------------------------------------------------------------
# The frame of the current message, the place
# ---------------------------------------------------------------------------

def test_latest_frame_is_the_newest_full_camera_frame(services):
    chat = services.conversations.create_conversation()
    assert latest_camera_frame(services, chat["id"]) is None
    first = save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1024)
    assert latest_camera_frame(services, chat["id"])["id"] == first["id"]
    save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1920, prefix="screen")
    assert latest_camera_frame(services, chat["id"])["id"] == first["id"]          # a shared screen is not "here"
    compact_camera_frames(services.database, chat["id"], thumbnail_px=320)
    assert latest_camera_frame(services, chat["id"]) is None                       # only a thumbnail is left
    kept = save_camera_frame(services.files, chat["id"], image_bytes(), keep=True, max_px=1024)
    assert latest_camera_frame(services, chat["id"])["id"] == kept["id"]
    later = datetime.now(timezone.utc) + timedelta(seconds=photo_memories.FRAME_MAX_AGE_S + 5)
    assert latest_camera_frame(services, chat["id"], now=later) is None             # too old: not this message
    other = services.conversations.create_conversation()
    assert latest_camera_frame(services, other["id"]) is None


def test_place_only_at_this_computer_and_with_lookup_allowed(services):
    report = SimpleNamespace(country="Italy", city="Pisa", city_agreement=True)
    forced = []

    async def current(force=False, include_wifi=False):
        forced.append(force)
        return report

    services.location.current = current
    services.settings.location.lookup = "auto"     # the default (the tests' settings say off): the lookup is stubbed
    assert asyncio.run(approximate_place(services, restricted=False)) == "Pisa, Italy"
    assert asyncio.run(approximate_place(services, restricted=True)) == ""         # a network user: not their place
    report.city_agreement = False
    assert asyncio.run(approximate_place(services, restricted=False)) == "Italy"
    services.settings.location.lookup = "off"
    assert asyncio.run(approximate_place(services, restricted=False)) == ""
    assert forced == [False, False]                                                 # never a forced (network) lookup


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def test_remember_where_saves_frame_description_time_and_card(photo_services):
    services = photo_services
    chat = services.conversations.create_conversation()
    frame = save_camera_frame(services.files, chat["id"], image_bytes((1600, 900)), keep=False, max_px=1024)
    result = asyncio.run(RememberWhereTool().run({"item": "the car keys", "note": "on the shelf"},
                                                 context(services, chat["id"], user_id=USER)))
    assert result.ok, result.output
    assert len(services.vision_calls) == 1 and "the car keys" in services.vision_calls[0][1]   # ONE vision call
    memory = services.long_term_memory.get_by_name("where-the-car-keys", USER)
    assert memory and memory["type"] == "reference" and memory["user_id"] == USER
    assert "wooden shelf" in memory["content"] and "The user said: on the shelf" in memory["content"]
    record = photo_memories.photo_store(services).get(memory["id"], USER)
    assert Path(record["path"]).read_bytes() == Path(frame["path"]).read_bytes()          # the full frame
    assert record["item"] == "the car keys" and record["description"].startswith("On the wooden shelf")
    card = result.cards[0]
    assert card["kind"] == "memory_photo" and card["url"] == f"/api/memory/{memory['id']}/photo"
    assert "path" not in card                                                         # never a path for the model
    # Said again later (moved): the same memory and photo are updated, no duplicate
    asyncio.run(RememberWhereTool().run({"item": "the car keys"}, context(services, chat["id"], user_id=USER)))
    assert [m["name"] for m in services.long_term_memory.list_all(USER)] == ["where-the-car-keys"]


def test_remember_where_needs_a_frame_and_a_real_chat(photo_services):
    services = photo_services
    chat = services.conversations.create_conversation()
    result = asyncio.run(RememberWhereTool().run({"item": "keys"}, context(services, chat["id"])))
    assert not result.ok and "camera" in result.output and services.vision_calls == []
    save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1024)
    temporary = asyncio.run(RememberWhereTool().run({"item": "keys"}, context(services, chat["id"], learn=False)))
    assert "Not saved" in temporary.output and services.long_term_memory.list_all(None) == []
    assert services.vision_calls == []


def test_place_is_saved_for_the_owner_only(photo_services):
    services = photo_services

    async def current(force=False, include_wifi=False):
        return SimpleNamespace(country="Italy", city="Pisa", city_agreement=True)

    services.location.current = current
    services.settings.location.lookup = "auto"     # the default (the tests' settings say off): the lookup is stubbed
    chat = services.conversations.create_conversation()
    save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1024)
    asyncio.run(RememberWhereTool().run({"item": "passport"}, context(services, chat["id"], user_id=USER)))
    asyncio.run(RememberWhereTool().run({"item": "wallet"}, context(services, chat["id"], user_id=OTHER, restricted=True)))
    assert "near Pisa, Italy" in services.long_term_memory.get_by_name("where-passport", USER)["content"]
    assert "Pisa" not in services.long_term_memory.get_by_name("where-wallet", OTHER)["content"]


def test_recall_where_shows_the_photo_of_the_user_only(photo_services):
    services = photo_services
    chat = services.conversations.create_conversation()
    save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1024)
    asyncio.run(RememberWhereTool().run({"item": "the car keys"}, context(services, chat["id"], user_id=USER)))
    found = asyncio.run(RecallWhereTool().run({"item": "keys"}, context(services, chat["id"], user_id=USER)))
    assert found.ok and found.cards[0]["kind"] == "memory_photo" and "wooden shelf" in found.output
    other = asyncio.run(RecallWhereTool().run({"item": "keys"}, context(services, chat["id"], user_id=OTHER)))
    assert not other.cards and "No memory with a photo" in other.output
    missing = asyncio.run(RecallWhereTool().run({"item": "umbrella"}, context(services, chat["id"], user_id=USER)))
    assert not missing.cards


def test_forget_refuses_a_memory_with_a_photo(photo_services):
    services = photo_services
    chat = services.conversations.create_conversation()
    save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1024)
    asyncio.run(RememberWhereTool().run({"item": "keys"}, context(services, chat["id"], user_id=USER)))
    memory = services.long_term_memory.get_by_name("where-keys", USER)
    for name in ("where-keys", memory["id"]):
        refused = asyncio.run(ForgetTool().run({"name": name}, context(services, chat["id"], user_id=USER)))
        assert not refused.ok and "only the user" in refused.output
    assert services.long_term_memory.get(memory["id"])
    asyncio.run(services.long_term_memory.save("likes tea", "likes tea", user_id=USER))     # others: unchanged
    assert asyncio.run(ForgetTool().run({"name": "likes-tea"}, context(services, chat["id"], user_id=USER))).ok


# ---------------------------------------------------------------------------
# Routes: photo_url, the photo for its owner only, delete removes the photo
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def register(client, name):
    token = client.post("/api/auth/register", json={"username": name, "password": "segreta123-test-passphrase",
                                                     "display_name": name.title()}).json()["token"]
    return token, client.app.state.services.users.user_for_token(token)["id"]


def test_memory_photo_routes_follow_the_owner(client):
    services = client.app.state.services
    services.settings.memory.photo_memories = True

    async def no_embedding(text):
        return None

    services.long_term_memory._embed = no_embedding
    anna_token, anna = register(client, "anna")
    luca_token, _ = register(client, "luca")
    anna_headers = {"Authorization": f"Bearer {anna_token}"}
    memory = asyncio.run(services.long_term_memory.save("keys on the shelf", "Where the keys were put", "reference",
                                                        "where-keys", user_id=anna))
    plain = asyncio.run(services.long_term_memory.save("likes tea", "likes tea", user_id=anna))
    record = photo_memories.photo_store(services).save(memory["id"], anna, image_bytes((64, 48)), {"item": "keys"})

    listed = {m["id"]: m for m in client.get("/api/memory", headers=anna_headers).json()}
    assert listed[memory["id"]]["photo_url"] == f"/api/memory/{memory['id']}/photo"
    assert "photo_url" not in listed[plain["id"]]
    url = f"/api/memory/{memory['id']}/photo"
    response = client.get(url, headers=anna_headers)
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"{url}?token={anna_token}").status_code == 200                  # <img> tags: ?token=
    assert client.get(url, headers={"Authorization": f"Bearer {luca_token}"}).status_code == 404   # another user
    assert client.get(url).status_code == 404                                           # the guest
    assert client.get(f"/api/memory/{plain['id']}/photo", headers=anna_headers).status_code == 404  # no photo
    assert client.delete(f"/api/memory/{memory['id']}", headers={"Authorization": f"Bearer {luca_token}"}).status_code == 404
    assert Path(record["path"]).exists()
    assert client.delete(f"/api/memory/{memory['id']}", headers=anna_headers).json() == {"deleted": True}
    assert not Path(record["path"]).exists() and not Path(record["path"]).with_suffix(".json").exists()


# ---------------------------------------------------------------------------
# Off = unchanged; tool selection
# ---------------------------------------------------------------------------

def test_off_registers_nothing_and_selection_is_unchanged(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.tool_choice.tool_selector import ToolSelector

    assert services.settings.memory.photo_memories is True                     # on by default
    services.settings.memory.photo_memories = False
    ChatRunner(services)
    assert services.tools.get("remember_where") is None and services.tools.get("recall_where") is None
    selector = ToolSelector(services.tools, services.ollama, "missing-model")
    texts = ["ricorda che ho messo le chiavi qui", "where did I put my keys?", "what is the capital of Peru?"]

    def names(conversation_prefix):
        return [[t.name for t in asyncio.run(selector.select(text, True, conversation_id=f"{conversation_prefix}-{i}"))]
                for i, text in enumerate(texts)]

    off = names("off")
    assert all("remember_where" not in n and "recall_where" not in n for n in off)
    # On: only the matching requests get the two tools; an unrelated request is identical
    services.settings.memory.photo_memories = True
    assert register_photo_memory_tools(services)
    on = names("on")
    assert {"remember_where", "recall_where"} <= set(on[0]) and {"remember_where", "recall_where"} <= set(on[1])
    assert on[2] == off[2]
    assert [n for n in on[0] if n not in ("remember_where", "recall_where")] == off[0]


# ---------------------------------------------------------------------------
# ChatRunner, multi-turn: save with the camera on, recall in the next turn
# ---------------------------------------------------------------------------

def test_chat_saves_then_recalls_the_photo(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    services.settings.memory.photo_memories = True
    vision_calls = []

    async def describe_path(path, question=""):
        vision_calls.append(question)
        return "In the top drawer of the desk, under the notebook."

    services.vision.describe_path = describe_path
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    assert services.tools.get("remember_where") is not None                          # registered by the runner

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("remember_where", "recall_where", "read_file")]

    services.tool_selector.select = select
    conversation = services.conversations.create_conversation(model=MODEL)
    tools_seen = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        tools_seen.append([t["function"]["name"] for t in tools or []])
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream

    def turn(message, script):
        fake.scripts = list(script)
        return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="off"))))

    def call(name, **arguments):
        return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
                "done": True}

    frame = save_camera_frame(services.files, conversation["id"], image_bytes((1600, 900)), keep=False, max_px=1024)
    full_frame = Path(frame["path"]).read_bytes()
    turn("ricorda che ho messo il passaporto qui",
         [call("remember_where", item="passaporto"), {"message": {"content": "Saved."}, "done": True}])
    assert len(vision_calls) == 1 and all("remember_where" in names for names in tools_seen)
    memory = services.long_term_memory.get_by_name("where-passaporto", None)
    record = photo_memories.photo_store(services).get(memory["id"], None)
    assert Path(record["path"]).read_bytes() == full_frame                           # the full frame, not the thumbnail
    with Image.open(frame["path"]) as thumbnail:                                     # the chat copy shrank after the turn
        assert max(thumbnail.size) <= services.settings.interface.camera_thumbnail_px

    turn("dove ho messo il passaporto?", [call("recall_where", item="passaporto"),
                                          {"message": {"content": "In the top drawer."}, "done": True}])
    assert len(vision_calls) == 1                                                     # recall: no vision call
    tool_results = [m for m in fake.calls[-1] if m.get("role") == "tool"]
    assert "top drawer" in tool_results[-1]["content"]
    stored = services.conversations.list_messages(conversation["id"])
    cards = [a for m in stored for a in (m.get("attachments") or []) if a.get("kind") == "memory_photo"]
    assert [c["memory_id"] for c in cards] == [memory["id"], memory["id"]]
    assert json.dumps(fake.calls[-1]).count(record["path"]) == 0                     # the photo path never reaches the model
