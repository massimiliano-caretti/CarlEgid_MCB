"""
show_to_user with LOCAL files (engine/tools/orchestration/presentation.py). The real case of 2026-10-18 (chat 00000000...,
05:28 UTC): a card got image="/home/.../PYTHON%20CODE/.../outputs/image_00019_.png"; the tool copied the string as it
was, the panel (preview_renderer.js absolute()) accepts only /api/... or http(s), so the card showed no image while the
tool answered "Shown to the user" and the model believed the owner had seen it.

Through the real ChatRunner with a scripted model, a fake generate_image and the real show_to_user:
  - the generated file given as a plain path, %-encoded (%20 for the space of "PYTHON CODE") or as a file:// URL
    becomes the /api/files/<id> address of a chat file, and the file route serves the PNG bytes; the second turn of
    the same chat shows it again in an image gallery;
  - a file outside the chat's folders (an existing one) or a missing file: an error back to the model ("image not
    shown: ..."), never "Shown to the user", no preview; with another good card the good one is shown and the result
    names the one NOT shown;
  - a written work (a "Poem" card with only its text) reaches the panel whole;
  - the path rules see the items' local files (target_paths); a local video file is shown as a chat file.
The panel side (a raw local path: a visible "Image not available" placeholder; a text card shows its whole text) is
in tests/interface/test_preview_local_images.py.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.orchestration.presentation import ShowToUserTool
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@pytest.fixture()
def services(tmp_path, monkeypatch):
    """Isolated settings whose folders sit under "PYTHON CODE" (a space, as on the owner's machine)."""
    from engine.app.container import build_services
    from engine.core import settings as settings_module
    from tests.conftest import _offline_model_queries, database_template, write_isolated_config

    folder = tmp_path / "PYTHON CODE"
    folder.mkdir()
    monkeypatch.setenv("CARLEGID_CONFIG", str(write_isolated_config(folder)))
    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    template = database_template()
    if template is not None and not settings.paths.database_file.exists():
        shutil.copyfile(template, settings.paths.database_file)
    built = build_services(settings)
    _offline_model_queries(built.ollama)
    yield built
    built.database.close()
    settings_module.get_settings.cache_clear()


class FakeGenerateImage(Tool):
    """Writes a PNG into the chat's outputs/ like ComfyUI does, and names its path."""
    name = "generate_image"
    description = "Generates an image"
    input_schema = {"type": "object", "properties": {"prompt": {"type": "string"}}, "required": []}
    read_only = True

    def __init__(self):
        self.made: list[Path] = []

    async def run(self, arguments, context):
        path = context.workspace / "outputs" / "image_00019_.png"
        path.write_bytes(PNG)
        self.made.append(path)
        return ToolResult(output=f"Image created: {path}")


def _chat(services, scripts):
    for name in (FakeGenerateImage.name, ShowToUserTool.name):
        services.permissions.set_policy(name, "auto")
    generator = FakeGenerateImage()
    scripted = offline(services, scripts, [generator, ShowToUserTool()])
    return ChatRunner(services), services.conversations.create_conversation(model=MODEL), scripted


def _turn(services, runner, chat, message):
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=chat["id"], message=message, model=MODEL, language="en", verification="light"))))


def _previews(events):
    return [e["preview"] for e in events if e["type"] == "preview"]


def _tool_outputs(scripted):
    """The tool results the model read, in order (each one once)."""
    seen: list[str] = []
    for messages in scripted.calls:
        for message in messages:
            text = str(message.get("content") or "")
            if message.get("role") == "tool" and text not in seen:
                seen.append(text)
    return seen


def _file_route(services) -> TestClient:
    from engine.api.dependencies import get_services
    from engine.api.routes.files.files import router

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_services] = lambda: services
    return TestClient(app)


def _workspace(services, chat) -> Path:
    from engine.storage.temporary_chat import chat_folder      # the chat's folder in its home's media folder

    return chat_folder(services.settings.paths.workspace_dir, chat["id"], "workspace")


@pytest.mark.parametrize("form", ["plain", "percent", "file_url"])
def test_a_generated_image_reaches_the_card_and_the_gallery_as_a_served_file(services, form):
    def reference(path: Path) -> str:
        if form == "plain":
            return str(path)
        if form == "percent":                          # the model's copy of the real case: %20 for the space
            return quote(str(path))
        return path.as_uri()

    runner, chat, scripted = _chat(services, [])
    image = _workspace(services, chat) / "outputs" / "image_00019_.png"
    assert " " in str(image) and "%20" in quote(str(image))
    scripted.scripts.extend([
        [call_chunk("generate_image", {"prompt": "a self-portrait"})],
        [call_chunk("show_to_user", {"kind": "cards", "title": "My works",
                                     "items": [{"title": "Self-portrait", "image": reference(image)}]})],
        [final_chunk("Here it is.")],
        [call_chunk("show_to_user", {"kind": "images", "items": [{"url": reference(image), "caption": "again"}]})],
        [final_chunk("Again.")],
    ])
    first = _turn(services, runner, chat, "make a self-portrait and show it to me")
    second = _turn(services, runner, chat, "show it again as a picture")

    cards = _previews(first)
    assert len(cards) == 1 and cards[0]["preview_kind"] == "cards"
    served = cards[0]["items"][0]["image"]
    assert served.startswith("/api/files/"), served
    gallery = _previews(second)
    assert gallery[0]["preview_kind"] == "images" and gallery[0]["items"][0]["url"] == served   # one registration
    outputs = _tool_outputs(scripted)
    shown = [o for o in outputs if "Shown to the user" in o]
    assert len(shown) == 2 and not [o for o in outputs if "not shown" in o.lower()]

    response = _file_route(services).get(served)
    assert response.status_code == 200 and response.content == PNG
    assert response.headers["content-type"] == "image/png"
    info = services.files.get(served.rsplit("/", 1)[-1])
    assert info["conversation_id"] == chat["id"] and Path(info["path"]) == image.resolve()


@pytest.mark.parametrize("case", ["outside", "missing"])
def test_an_image_that_cannot_be_served_is_an_error_to_the_model_not_shown(services, tmp_path, case):
    elsewhere = tmp_path / "elsewhere" / "secret.png"          # outside the chat's folders, and it exists
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(PNG)
    runner, chat, scripted = _chat(services, [])
    target = elsewhere if case == "outside" else _workspace(services, chat) / "outputs" / "never_made.png"
    scripted.scripts.extend([
        [call_chunk("show_to_user", {"kind": "cards", "items": [{"title": "Portrait", "image": str(target)}]})],
        [final_chunk("I could not show it.")],
    ])
    events = _turn(services, runner, chat, "show me your portrait")

    assert _previews(events) == []
    output = next(o for o in _tool_outputs(scripted) if "image not shown" in o)
    assert "Shown to the user" not in output and output.startswith("ERROR")
    assert ("outside the chat's working folder" in output) if case == "outside" else ("file not found" in output)
    assert not services.files.get_by_path(str(elsewhere))      # never registered, never served


def test_with_one_good_card_the_result_names_the_one_not_shown(services, tmp_path):
    runner, chat, scripted = _chat(services, [])
    scripted.scripts.extend([
        [call_chunk("generate_image", {"prompt": "a cat"})],
        [call_chunk("show_to_user", {"kind": "cards", "items": [
            {"title": "Cat", "image": str(_workspace(services, chat) / "outputs" / "image_00019_.png")},
            {"title": "Ghost", "image": str(tmp_path / "nowhere.png")}]})],
        [final_chunk("Done.")],
    ])
    events = _turn(services, runner, chat, "make a cat and show it")

    cards = _previews(events)[0]["items"]
    assert [c["title"] for c in cards] == ["Cat"] and cards[0]["image"].startswith("/api/files/")
    output = next(o for o in _tool_outputs(scripted) if "Shown to the user" in o)
    assert "NOT shown to the user" in output and "item 2: image not shown" in output


def test_a_written_work_reaches_the_panel_whole(services):
    poem = "\n".join(f"Line {n} of the poem, with its own words." for n in range(1, 21))
    runner, chat, scripted = _chat(services, [])
    scripted.scripts.extend([
        [call_chunk("show_to_user", {"kind": "cards", "title": "Poem", "items": [{"title": "Autumn", "description": poem}]})],
        [final_chunk("Here is my poem.")],
    ])
    events = _turn(services, runner, chat, "show me the poem you wrote")

    card = _previews(events)[0]["items"][0]
    assert card["description"] == poem and card["image"] == ""
    assert "Shown to the user" in _tool_outputs(scripted)[0]


def _context(services, chat) -> ToolContext:
    async def emit(event):
        return None
    return ToolContext(conversation_id=chat["id"], model_name=MODEL, services=services, emit=emit)


def test_the_path_rules_see_the_items_local_files(services, tmp_path):
    chat = services.conversations.create_conversation(model=MODEL)
    context = _context(services, chat)
    image = context.workspace / "outputs" / "a b.png"
    image.write_bytes(PNG)
    arguments = {"kind": "cards", "items": [{"title": "x", "image": quote(str(image)), "url": "https://example.org/x"},
                                            {"title": "y", "image": "https://example.org/y.png"}]}
    assert ShowToUserTool().target_paths(arguments, context) == [image.resolve()]
    assert ShowToUserTool().target_paths({"kind": "video", "url": "https://youtu.be/abcdefgh"}, context) == []


def test_a_local_video_file_is_shown_as_a_chat_file_and_other_schemes_are_refused(services):
    chat = services.conversations.create_conversation(model=MODEL)
    context = _context(services, chat)
    video = context.workspace / "outputs" / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    tool = ShowToUserTool()

    result = asyncio.run(tool.run({"kind": "video", "url": video.as_uri()}, context))
    assert result.ok and result.preview["preview_kind"] == "file" and result.preview["file"]["kind"] == "video"
    refused = asyncio.run(tool.run({"kind": "images", "items": [{"url": "data:image/png;base64,AAAA"}]}, context))
    assert not refused.ok and "image not shown: not a web address or a local file" in refused.output
    web = asyncio.run(tool.run({"kind": "images", "items": [{"url": "https://example.org/a.png"}]}, context))
    assert web.ok and web.preview["items"][0]["url"] == "https://example.org/a.png"
    assert json.dumps(web.preview)                                     # the preview stays JSON (saved in the chat)


def test_the_calls_of_the_2026_10_24_self_portrait_show_it(services):
    """lfm2.5:8b at 23:12: the image's path in url with kind file, kind image with one url, a name without the "_" of
    ComfyUI's output, a path relative to the chat's folder: every call failed and the portrait was never shown."""
    from engine.tools.framework.arguments import check_arguments

    chat = services.conversations.create_conversation(model=MODEL)
    context = _context(services, chat)
    (context.workspace / "outputs").mkdir(parents=True, exist_ok=True)
    image = context.workspace / "outputs" / "image_00030_.png"
    image.write_bytes(PNG)
    tool = ShowToUserTool()
    as_url = asyncio.run(tool.run({"kind": "file", "title": "Self-portrait", "url": str(image)}, context))
    assert as_url.ok and as_url.preview["file"]["name"] == "image_00030_.png"
    near = asyncio.run(tool.run({"kind": "file", "url": "", "path": "outputs/image_00030.png"}, context))
    assert near.ok and near.preview["file"]["name"] == "image_00030_.png"
    kind = check_arguments({"kind": "image", "url": str(image)}, tool.definition().input_schema, strict=True)
    assert kind.arguments["kind"] == "images" and not kind.violations
    one = asyncio.run(tool.run(kind.arguments, context))
    assert one.ok and one.preview["preview_kind"] == "images" and one.preview["items"][0]["url"].startswith("/api/")
    empty = asyncio.run(tool.run({"kind": "file", "path": ""}, context))
    assert not empty.ok and "CarlEgid" not in empty.output and "no file" in empty.output


def test_a_text_file_asked_as_an_image_is_shown_as_a_file(services):
    """Live 2026-10-24 23:41: kind image with her poem work-35.txt: the panel drew it as a broken image."""
    chat = services.conversations.create_conversation(model=MODEL)
    context = _context(services, chat)
    (context.workspace / "outputs").mkdir(parents=True, exist_ok=True)
    poem = context.workspace / "outputs" / "work-35.txt"
    poem.write_text("Old halls sleep under Basilean light", encoding="utf-8")
    image = context.workspace / "outputs" / "a.png"
    image.write_bytes(PNG)
    tool = ShowToUserTool()
    one = asyncio.run(tool.run({"kind": "images", "url": str(poem)}, context))
    assert one.ok and one.preview["preview_kind"] == "file" and one.preview["file"]["name"] == "work-35.txt"
    mixed = asyncio.run(tool.run({"kind": "images", "items": [{"url": str(poem)}, {"url": str(image)}]}, context))
    assert mixed.ok and len(mixed.preview["items"]) == 1 and "work-35.txt is not an image" in mixed.output


def test_a_mistyped_chat_folder_is_repaired_as_for_the_read_tools(services):
    """2026-10-07 (the scan of 2026-10-25): ".../workspace/<id minus a character>  /outputs/screenshot.png" failed
    three show_to_user calls and two list_directory ones."""
    chat = services.conversations.create_conversation(model=MODEL)
    context = _context(services, chat)
    (context.workspace / "outputs").mkdir(parents=True, exist_ok=True)
    shot = context.workspace / "outputs" / "screenshot_1.png"
    shot.write_bytes(PNG)
    typo = str(context.workspace)[:-1] + "  /outputs/screenshot_1.png"
    shown = asyncio.run(ShowToUserTool().run({"kind": "images", "path": typo}, context))
    assert shown.ok and shown.preview["items"][0]["url"].startswith("/api/")


def test_an_item_naming_its_picture_as_image_path_or_file_is_shown(services):
    """Live 2026-11-25 15:24: {"caption", "description", "image": <the PNG a script made>} failed twice with "no images
    (items=[{url, caption}])", then the same-failure guard blocked it and the turn hit its step limit."""
    chat = services.conversations.create_conversation(model=MODEL)
    context = _context(services, chat)
    image = context.workspace / "outputs" / "montagna_innevata.png"
    image.write_bytes(PNG)
    tool = ShowToUserTool()
    for key in ("image", "path", "file"):
        item = {"caption": "Montagna innevata", "description": "PNG made with Pillow", key: str(image)}
        result = asyncio.run(tool.run({"kind": "images", "title": "Montagna", "items": [item]}, context))
        assert result.ok and result.preview["items"][0]["url"].startswith("/api/")
        assert result.preview["items"][0]["caption"] == "Montagna innevata"
    assert ShowToUserTool().target_paths({"kind": "images", "items": [{"file": str(image)}]}, context) == \
        [image.resolve()]
    empty = asyncio.run(tool.run({"kind": "images", "items": [{"caption": "x"}]}, context))
    assert not empty.ok and '"url": "<a local file path or a web address>"' in empty.output
