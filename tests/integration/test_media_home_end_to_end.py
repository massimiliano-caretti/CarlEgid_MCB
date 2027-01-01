"""
End to end, the whole engine against a fake ComfyUI server (tests/support/fake_comfyui.py): an ordinary chat makes a
picture, a piece of music and a spoken audio file, and edits an attached image; every file lands in CarlEgid's media
folder (data/CARLEGID_SYSTEM/media, engine/storage/media_home.py), the chat still shows them (attachments served by
id), nothing that may hold media appears anywhere else in the data folder, and ComfyUI's folders and history hold
nothing of the runs.
"""

from __future__ import annotations

import json
import os
import tempfile
import wave
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.fake_comfyui import FakeComfyUI
from tests.unit.agents.chat.test_turn_characterisation import MODEL, offline, text, tool_call

TOOLS = ("generate_image", "generate_music", "text_to_audio", "edit_image")
# what may hold an image, a sound, a video or a document (the owner's words)
MEDIA_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".heic", ".exr", ".psd",
    ".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".mid", ".midi",
    ".mp4", ".webm", ".mov", ".mkv", ".avi",
    ".pdf", ".docx", ".odt", ".xlsx", ".pptx", ".ly", ".glb", ".obj", ".stl",
})
# copies by hand, downloads, the trash, the temporary chats' own, code worktrees and their index
SKIPPED = frozenset({"backups", "models", "history", "trash", "TEMPORARY_CHAT", "worktrees", "repo_index"})


def _outside_media(data_dir: Path) -> set[str]:
    """Every file of the data folder that may hold media, outside the homes (media_home.homes: CarlEgid's)."""
    from engine.storage import media_home

    roots = [Path(os.path.realpath(home)) for home in media_home.homes(data_dir)]
    found = set()
    for folder, children, files in os.walk(data_dir):
        if Path(folder) == Path(data_dir):
            children[:] = [name for name in children if name not in SKIPPED]
        children[:] = [name for name in children
                       if not any(Path(os.path.realpath(os.path.join(folder, name))).is_relative_to(root)
                                  for root in roots)]
        found.update(os.path.join(folder, name) for name in files if Path(name).suffix.lower() in MEDIA_SUFFIXES)
    return found


def _wav() -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(8000)
        clip.writeframes(b"\x00\x00" * 800)
    return buffer.getvalue()


@pytest.fixture()
def world(isolated_settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.integrations.comfyui.comfyui_client import ComfyUIClient
    from engine.main import create_app

    folder = isolated_settings.paths.data_dir / "CARLEGID_SYSTEM"              # no person here: CarlEgid's home
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "system_tmp"))
    (tmp_path / "system_tmp").mkdir()
    monkeypatch.chdir(tmp_path)
    app = create_app()
    with FakeComfyUI(tmp_path / "ComfyUI") as comfy, TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        from tests.conftest import _offline_model_queries
        _offline_model_queries(services.ollama)

        async def nothing(*args, **kwargs):
            return None

        settings = services.settings.comfyui
        settings.base_url, settings.root_dir, settings.extra_args = comfy.url, comfy.base, []
        settings.free_llm_vram_before = settings.free_comfy_vram_after = False
        services.comfy = ComfyUIClient(comfy.url)
        services.comfy_server.ensure_running = nothing
        services.tts = SimpleNamespace(synthesize=lambda text, voice=None: _wav())
        yield local, services, comfy, folder


def _events(answer) -> list[dict]:
    return [json.loads(line[6:]) for line in answer.text.splitlines() if line.startswith("data: ")]


def test_every_file_of_a_chat_lands_in_carlegids_media_folder(world):
    local, services, comfy, folder = world
    data = services.settings.paths.data_dir
    comfy_before, outside_before = comfy.files(), _outside_media(data)
    cid = local.post("/api/conversations", json={"model": MODEL}).json()["id"]
    picture = services.files.save_bytes(cid, "photo.png", b"\x89PNG photo", origin="upload")
    media = folder / "media"
    assert Path(picture["path"]).parent == media / "files" / cid              # the composer's upload: CarlEgid's
    offline(services, [[tool_call("generate_image", {"prompt": "a red bicycle", "width": 256, "height": 256})],
                       [tool_call("generate_music", {"style": "calm piano", "seconds": 5})],
                       [tool_call("text_to_audio", {"text": "hello", "format": "wav"})],
                       [tool_call("edit_image", {"path": picture["path"], "prompt": "make it blue"})],
                       [text("done")]], tools=TOOLS)
    events = _events(local.post("/api/chat", json={"conversation_id": cid, "message": "Make them", "model": MODEL,
                                                   "language": "en"}))
    assert [(e["name"], e["ok"]) for e in events if e["type"] == "tool_result"] == [(name, True) for name in TOOLS]
    outputs = {path.name for path in (media / "workspace" / cid / "outputs").iterdir()}
    assert {"image_00001_.png", "music_00001_.mp3", "edit_00001_.png"} <= outputs
    assert any(name.endswith(".wav") for name in outputs)                     # the spoken file
    attachments = [e["file"] for e in events if e["type"] == "attachment"]
    assert attachments and all(Path(item["path"]).is_relative_to(media) for item in attachments)
    for item in attachments:                                                  # the chat shows them as before
        assert local.get(item["url"]).status_code == 200
    assert _outside_media(data) == outside_before                  # nothing anywhere else
    assert not (data / "workspace" / cid).exists() and not (data / "files" / cid).exists()
    assert comfy.files() == comfy_before and comfy.history == {} and len(comfy.deleted) == 3
    local.delete(f"/api/conversations/{cid}")
    assert not (media / "workspace" / cid).exists() and not (media / "files" / cid).exists()
