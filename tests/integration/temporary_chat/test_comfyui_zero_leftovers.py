"""
End to end, the whole engine against a fake ComfyUI server (tests/support/fake_comfyui.py): a temporary chat makes a
picture, a song and an edit of an attached image, then the CANC button's request deletes it and NOTHING is left
anywhere (ComfyUI's output/input/temp, its history, the data folder, the manifest, the logs). The same turn in an
ordinary chat leaves nothing in ComfyUI either (run_folders.py). Record mode refuses a temporary chat.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

from engine.storage.temporary_chat import manifest
from tests.support.fake_comfyui import FakeComfyUI
from tests.unit.agents.chat.test_turn_characterisation import MODEL, offline, text, tool_call

TOOLS = ("generate_image", "generate_music", "edit_image")
SKIPPED = frozenset({"backups", "models", "history"})          # copies made by hand, downloads (wipe.SKIPPED_FOLDERS)


def _names_in(data: Path, chat: str) -> list[str]:
    """Files and folders of the data folder whose name holds the chat id (its manifest included)."""
    hits = []
    for folder, children, files in os.walk(data):
        if Path(folder) == data:
            children[:] = [name for name in children if name not in SKIPPED]
        hits += [str((Path(folder) / name).relative_to(data)) for name in (*children, *files) if chat in name]
    return hits


def _log_lines(data: Path, needles: tuple[str, ...]) -> list[str]:
    """The log files with a line holding a needle (file and count, never the line)."""
    hits = []
    for path in sorted({*data.glob("*.log"), *(data / "logs").glob("*.log")}):
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                count = sum(1 for line in handle if any(needle in line for needle in needles))
        except OSError:
            continue
        if count:
            hits.append(f"{path.relative_to(data)}: {count} line(s)")
    return hits


@pytest.fixture()
def world(isolated_settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.integrations.comfyui.comfyui_client import ComfyUIClient
    from engine.main import create_app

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
        yield local, services, comfy


def _script(services, picture: str) -> None:
    offline(services, [[tool_call("generate_image", {"prompt": "a red bicycle", "width": 256, "height": 256})],
                       [tool_call("generate_music", {"style": "calm piano", "seconds": 5})],
                       [tool_call("edit_image", {"path": picture, "prompt": "make it blue"})],
                       [text("done")]], tools=TOOLS)


def _turn(local, cid: str, picture_name: str = "") -> list[dict]:
    answer = local.post("/api/chat", json={"conversation_id": cid, "message": "Make a picture, a song and an edit",
                                           "model": MODEL, "temporary": True, "language": "en"})
    return [json.loads(line[6:]) for line in answer.text.splitlines() if line.startswith("data: ")]


def _attach(local, services, cid: str):
    uploaded = local.post(f"/api/conversations/{cid}/files", files={"file": ("photo.png", b"\x89PNG photo", "image/png")})
    if uploaded.status_code == 200:
        return uploaded.json()["path"]
    return services.files.save_bytes(cid, "photo.png", b"\x89PNG photo", origin="upload")["path"]


def test_a_temporary_chat_leaves_nothing_in_comfyui_after_canc(world):
    local, services, comfy = world
    before = comfy.files()
    cid = local.post("/api/conversations", json={"model": MODEL, "temporary": True}).json()["id"]
    picture = _attach(local, services, cid)
    _script(services, picture)
    results = [e for e in _turn(local, cid) if e["type"] == "tool_result"]
    assert [(e["name"], e["ok"]) for e in results] == [(name, True) for name in TOOLS], \
        [e.get("output", "")[:300] for e in results]
    assert not any("TEMPORARY CHAT:" in e["output"] for e in results)         # nothing had to be reported
    assert len(comfy.prompts) == 3 and all(
        node["inputs"]["filename_prefix"].startswith(manifest.TREE_PREFIX)
        for prompt in comfy.prompts for node in prompt.values() if "filename_prefix" in node["inputs"])
    assert comfy.files() == before and comfy.history == {}                    # gone already, before the CANC
    data = services.settings.paths.data_dir
    root = data / "TEMPORARY_CHAT" / cid
    assert len([kind for kind, _ in manifest.entries(root) if kind == manifest.TREE]) == 9    # 3 runs x 3 folders

    body = local.delete(f"/api/conversations/{cid}").json()                  # the CANC button's one request
    assert body["deleted"] is True and body["left"] == [] and body["outside"] == [], body
    assert comfy.files() == before and not root.exists()
    assert _names_in(data, cid) == []                          # its manifest went too
    assert _log_lines(data, (cid, f"c={cid[:8]}")) == []


def test_the_same_turn_in_an_ordinary_chat_leaves_nothing_in_comfyui_either(world):
    local, services, comfy = world
    before = comfy.files()
    cid = local.post("/api/conversations", json={"model": MODEL}).json()["id"]
    picture = _attach(local, services, cid)
    _script(services, picture)
    answer = local.post("/api/chat", json={"conversation_id": cid, "message": "Make a picture, a song and an edit",
                                           "model": MODEL, "language": "en"})
    results = [json.loads(line[6:]) for line in answer.text.splitlines() if line.startswith("data: ")]
    assert [e["ok"] for e in results if e["type"] == "tool_result"] == [True, True, True]
    assert comfy.files() == before and comfy.history == {} and len(comfy.deleted) == 3    # every run's own folder
    assert all(node["inputs"]["filename_prefix"].startswith(manifest.TREE_PREFIX)
               for prompt in comfy.prompts for node in prompt.values() if "filename_prefix" in node["inputs"])
    media = services.settings.paths.data_dir / "CARLEGID_SYSTEM" / "media"        # no person here: CarlEgid's
    assert {"image_00001_.png", "music_00001_.mp3", "edit_00001_.png"} <= \
        {path.name for path in (media / "workspace" / cid / "outputs").iterdir()}


def test_record_mode_refuses_a_temporary_chat(world):
    local, _services, _comfy = world
    cid = local.post("/api/conversations", json={"model": MODEL, "temporary": True}).json()["id"]
    answer = local.post("/api/record/start", json={"conversation_id": cid, "consent": True, "language": "en"})
    assert answer.status_code == 409 and "temporary chat" in answer.json()["detail"]
