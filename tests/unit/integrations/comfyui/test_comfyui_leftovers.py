"""
CarlEgid's ledger of what an ordinary ComfyUI run could not remove yet (engine/integrations/comfyui/leftovers.py):
written before the run, crossed out after, swept again later; an entry removes only a run folder or a file inside the
ComfyUI folder it names, never one holding the data folder, the home or the root.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from engine.integrations.comfyui import leftovers
from engine.storage import media_home
from engine.storage.temporary_chat import manifest

TOKEN = manifest.TREE_PREFIX + "0" * 32


@pytest.fixture()
def world(tmp_path):
    before = media_home._data_dir, media_home._lookup
    data, output = tmp_path / "data", tmp_path / "ComfyUI" / "output"
    (output / TOKEN).mkdir(parents=True)
    (output / TOKEN / "image_00001_.png").write_bytes(b"png")
    media_home.configure(data)
    yield data, output
    media_home._data_dir, media_home._lookup = before


def test_a_run_folder_written_down_is_swept_and_crossed_out(world):
    data, output = world
    leftovers.note(data, leftovers.TREE, str(output), str(output / TOKEN))
    (output / "preview.png").write_bytes(b"p")
    leftovers.note(data, leftovers.MADE, str(output), str(output / "preview.png"))
    assert len(leftovers.entries(data)) == 2
    assert asyncio.run(leftovers.sweep(data)) == []
    assert not (output / TOKEN).exists() and not (output / "preview.png").exists()
    assert not leftovers.file_of(data).exists()


def test_an_entry_never_removes_what_is_not_a_run_folder_inside_its_comfyui_folder(world, tmp_path):
    data, output = world
    other = output / "kept_by_hand"
    other.mkdir()
    outside = tmp_path / "elsewhere.png"
    outside.write_bytes(b"mine")
    leftovers.note(data, leftovers.TREE, str(output), str(other))                  # not a run folder's name
    leftovers.note(data, leftovers.MADE, str(output), str(outside))                # outside its folder
    leftovers.note(data, leftovers.TREE, str(Path.home()), str(Path.home() / TOKEN))   # the home: never
    leftovers.note(data, leftovers.TREE, str(data.parent), str(data.parent / TOKEN))   # holds the data folder
    left = asyncio.run(leftovers.sweep(data))
    assert other.is_dir() and outside.is_file()
    assert {entry[2] for entry in left} == {str(other), str(outside)}             # kept, tried again later


def test_a_prompt_is_forgotten_through_its_own_comfyui(world):
    data, _output = world

    class Client:
        base_url = "http://127.0.0.1:8188"
        forgotten: list[str] = []

        async def forget_prompt(self, prompt_id):
            self.forgotten.append(prompt_id)
            return True

    leftovers.note(data, leftovers.PROMPT, "http://127.0.0.1:8188", "p1")
    leftovers.note(data, leftovers.PROMPT, "http://10.0.0.9:8188", "p2")           # another ComfyUI: not asked
    client = Client()
    left = asyncio.run(leftovers.sweep(data, client))
    assert client.forgotten == ["p1"] and [entry[2] for entry in left] == ["p2"]
