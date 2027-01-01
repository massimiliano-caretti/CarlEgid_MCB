"""
LC-1: every ComfyUI output (the save nodes' files: images, edits, upscales, WEBP videos, MP3 music) gets the
machine-readable "AI-generated" mark where it lands, in run_comfy_workflow, in an ordinary and in a temporary chat; a
file the mark cannot be written into (here placeholder bytes) is delivered as it is.
"""

from __future__ import annotations

import io

import pytest

from engine.core.ids import new_id
from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE
from tests.support.fake_comfyui import FakeComfyUI
from tests.unit.tools.media.test_comfy_temporary_turns import _context, _run, _workflow, comfy, data  # noqa: F401

Image = pytest.importorskip("PIL.Image")


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture()
def real_png(monkeypatch):
    real = FakeComfyUI._save

    def save(self, prefix, extension):
        found = real(self, prefix, extension)
        folder = self._inside("output", found["subfolder"])
        (folder / found["filename"]).write_bytes(_png())
        return found
    monkeypatch.setattr(FakeComfyUI, "_save", save)


@pytest.fixture()
def placeholder_bytes(monkeypatch):
    """Bytes no format reader accepts (the fake server writes valid files otherwise)."""
    real = FakeComfyUI._save

    def save(self, prefix, extension):
        found = real(self, prefix, extension)
        (self._inside("output", found["subfolder"]) / found["filename"]).write_bytes(b"fake png")
        return found
    monkeypatch.setattr(FakeComfyUI, "_save", save)


@pytest.mark.parametrize("temporary", [False, True])
def test_comfyui_outputs_are_marked_where_they_land(data, comfy, real_png, temporary):
    from engine.storage import temporary_chat

    cid = new_id()
    if temporary:
        temporary_chat.mark(cid)
    files, notes = _run(_context(data, comfy, cid), _workflow(), temporary=temporary)
    assert notes == []                                              # no write refused, a temporary chat too
    files = [path for path in files if not path.name.startswith("ComfyUI_temp_")]    # the fake's preview: not a PNG
    assert files and all(DIGITAL_SOURCE_TYPE.encode() in path.read_bytes() for path in files)
    with Image.open(files[0]) as image:
        assert image.getpixel((3, 3)) == (200, 30, 30)
    assert not [path for path in files[0].parent.iterdir() if path.name.endswith(".mark")]


def test_a_file_that_cannot_be_marked_is_still_delivered(data, comfy, placeholder_bytes, caplog):
    files, _notes = _run(_context(data, comfy, new_id()), _workflow())
    assert files and files[0].read_bytes() == b"fake png"           # placeholder bytes: not a PNG
    assert "AI-generated mark not written" in caplog.text
