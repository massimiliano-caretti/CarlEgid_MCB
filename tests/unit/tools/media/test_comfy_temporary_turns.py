"""
ComfyUI runs (engine/integrations/comfyui/run_folders.py), against a fake ComfyUI server (tests/support/
fake_comfyui.py): every run's files are written in its own token folders, written down up front (a temporary chat's
manifest, else CarlEgid's leftovers ledger) and removed after the download, with the uploads, the previews and the
prompt's history; what an ordinary run could not remove is swept by the next one.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.ids import new_id
from engine.integrations.comfyui.comfyui_client import ComfyUIClient, ComfyUIError
from engine.integrations.comfyui.workflows import build_text_to_image_workflow
from engine.storage import temporary_chat
from engine.storage.temporary_chat import manifest
from engine.tools.framework.base import ToolContext
from engine.tools.media.generation import run_comfy_workflow
from tests.support.fake_comfyui import FakeComfyUI

IMAGE_MODEL = {"unet": "z.safetensors", "clip": "c.safetensors", "vae": "v.safetensors", "steps": 4}


@pytest.fixture()
def data(tmp_path):
    from engine.storage.temporary_chat import registry

    before = registry._data_dir, set(registry._known)
    folder = tmp_path / "data"
    folder.mkdir()
    temporary_chat.configure(folder)
    yield folder
    registry._data_dir = before[0]
    registry._known.clear()
    registry._known.update(before[1])


@pytest.fixture()
def comfy(tmp_path):
    with FakeComfyUI(tmp_path / "ComfyUI") as server:
        yield server


class _Gpu:
    generation_busy, queued_generations = False, 0

    @contextlib.asynccontextmanager
    async def exclusive(self):
        yield


def _context(data: Path, comfy: FakeComfyUI, cid: str, base_url: str = "") -> ToolContext:
    async def nothing(*_args, **_kwargs):
        return None

    settings = SimpleNamespace(
        paths=SimpleNamespace(workspace_dir=data / "workspace", data_dir=data),
        comfyui=SimpleNamespace(base_url=base_url or comfy.url, root_dir=comfy.base, extra_args=[],
                                free_llm_vram_before=False, free_comfy_vram_after=False, generation_timeout_s=30))
    services = SimpleNamespace(settings=settings, comfy=ComfyUIClient(base_url or comfy.url),
                               comfy_server=SimpleNamespace(ensure_running=nothing), ollama=SimpleNamespace(gpu=_Gpu()))
    return ToolContext(conversation_id=cid, model_name="", services=services, emit=nothing)


def _run(context: ToolContext, workflow: dict, uploads=None, temporary: bool = False):
    async def go():
        layout = temporary_chat.layout_of(context.conversation_id) if temporary else None
        with temporary_chat.turn(layout):
            from engine.core.temporary_scope import running_tool
            with running_tool("generate_image") as notes:
                files = await run_comfy_workflow(context, workflow, uploads=uploads)
        return files, notes
    return asyncio.run(go())


def _workflow() -> dict:
    return build_text_to_image_workflow(IMAGE_MODEL, "a red bicycle", width=256, height=256, seed=7)


def test_an_ordinary_run_leaves_nothing_in_comfyui_either(data, comfy, tmp_path):
    from engine.integrations.comfyui import leftovers

    cid = new_id()
    start = tmp_path / "start.png"
    start.write_bytes(b"\x89PNG start")
    workflow = _workflow()
    workflow["11"] = {"class_type": "LoadImage", "inputs": {"image": "placeholder"}}
    before = comfy.files()
    files, notes = _run(_context(data, comfy, cid), workflow, uploads={"11": start})
    sent = comfy.prompts[0]
    token = sent["10"]["inputs"]["filename_prefix"].split("/")[0]
    assert manifest.TREE_NAME.match(token) and sent["11"]["inputs"]["image"] == f"{token}/start.png"
    assert comfy.uploads == [{"overwrite": "true", "subfolder": token}]
    assert files[0].read_bytes().startswith(b"\x89PNG\r\n\x1a\n") and notes == []    # nothing to tell the person
    assert comfy.files() == before and comfy.history == {} and len(comfy.deleted) == 1
    assert leftovers.entries(data) == []                                     # written down up front, crossed out


def test_an_ordinary_run_that_cannot_clean_up_is_swept_by_the_next_one(data, comfy, monkeypatch):
    from engine.integrations.comfyui import leftovers, run_folders

    real = run_folders._remove_tree
    monkeypatch.setattr(run_folders, "_remove_tree", lambda tree: not tree.exists())    # a removal that fails
    _files, notes = _run(_context(data, comfy, new_id()), _workflow())
    assert notes == [] and [kind for kind, _, _ in leftovers.entries(data)] == [leftovers.TREE]   # output/ only
    assert [path for path in comfy.files() if "carlegid_tmp_" in path]
    monkeypatch.setattr(run_folders, "_remove_tree", real)
    _run(_context(data, comfy, new_id()), _workflow())                       # the next run sweeps first
    assert not [path for path in comfy.files() if "carlegid_tmp_" in path]
    assert leftovers.entries(data) == []


def test_an_ordinary_run_on_a_comfyui_of_another_computer_still_works(data, comfy):
    context = _context(data, comfy, new_id())
    context.services.settings.comfyui.base_url = "http://192.0.2.10:8188"       # its folders are not here
    files, notes = _run(context, _workflow())
    assert files and notes == [] and len(comfy.deleted) == 1                  # forgotten through the API


def test_a_temporary_run_leaves_nothing_in_comfyui(data, comfy, tmp_path):
    cid = new_id()
    temporary_chat.mark(cid)
    start = tmp_path / "start.png"
    start.write_bytes(b"\x89PNG start")
    workflow = _workflow()
    workflow["11"] = {"class_type": "LoadImage", "inputs": {"image": "placeholder"}}
    before = comfy.files()
    files, notes = _run(_context(data, comfy, cid), workflow, uploads={"11": start}, temporary=True)
    root = data / "TEMPORARY_CHAT" / cid
    assert files[0] == root / "workspace" / "outputs" / "image_00001_.png" and files[0].is_file()
    sent = comfy.prompts[0]
    token = sent["10"]["inputs"]["filename_prefix"].split("/")[0]
    assert manifest.TREE_NAME.match(token) and sent["10"]["inputs"]["filename_prefix"] == f"{token}/chatbot_llm/image"
    assert sent["11"]["inputs"]["image"] == f"{token}/start.png"
    assert comfy.uploads == [{"overwrite": "true", "subfolder": token}]
    assert comfy.files() == before                                            # output, input and temp: nothing left
    assert comfy.history == {} and len(comfy.deleted) == 1 and notes == []
    trees = [path for kind, path in manifest.entries(root) if kind == manifest.TREE]
    assert sorted(trees) == sorted(str(comfy.base / part / token) for part in ("output", "temp", "input"))


def test_a_copy_that_cannot_be_removed_is_said_and_kept_in_the_manifest(data, comfy, monkeypatch):
    from engine.integrations.comfyui import run_folders

    cid = new_id()
    temporary_chat.mark(cid)
    monkeypatch.setattr(run_folders, "_remove_tree", lambda tree: not tree.exists())    # a removal that fails
    files, notes = _run(_context(data, comfy, cid), _workflow(), temporary=True)
    assert len(notes) == 1 and "could not be removed now" in notes[0] and "Tell the person" in notes[0]
    left = [path for path in comfy.files() if "carlegid_tmp_" in path]
    assert left                                                               # still there, and listed below
    entries = manifest.entries(data / "TEMPORARY_CHAT" / cid)
    trees = [path for kind, path in entries if kind == manifest.TREE]
    assert all(any(str(comfy.base / path).startswith(tree) for tree in trees) for path in left)
    from engine.storage.temporary_chat import wipe                           # the CANC button's end tries again
    assert wipe.after(data, cid, {"files": [], "entries": entries}) == []
    assert not [path for path in comfy.files() if "carlegid_tmp_" in path]


def test_a_temporary_chat_does_not_generate_on_a_comfyui_of_another_computer(data, comfy):
    cid = new_id()
    temporary_chat.mark(cid)
    context = _context(data, comfy, cid, base_url="http://192.0.2.10:8188")
    with pytest.raises(ComfyUIError, match="another computer"):
        _run(context, _workflow(), temporary=True)
    assert comfy.prompts == []


def test_a_comfyui_whose_folders_are_elsewhere_is_said(data, comfy, tmp_path):
    cid = new_id()
    temporary_chat.mark(cid)
    context = _context(data, comfy, cid)

    async def elsewhere():
        return ["main.py", "--base-directory", str(tmp_path / "another_comfyui")]
    context.services.comfy.server_argv = elsewhere
    _files, notes = _run(context, _workflow(), temporary=True)
    assert any("were not found" in note for note in notes)                   # never a silent "removed"
