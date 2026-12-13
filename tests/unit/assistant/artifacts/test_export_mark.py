"""The "AI-generated" mark on an artifact's exported media (engine/assistant/artifacts/export_mark.py)."""

from __future__ import annotations

import base64
import io
import struct
import zipfile
import zlib
from types import SimpleNamespace

from engine.assistant.artifacts.export_mark import marked_export
from engine.storage import ai_mark


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def _answer(filename: str, data: bytes) -> dict:
    return {"ok": True, "filename": filename, "media_type": "", "base64": base64.b64encode(data).decode(),
            "message": "", "formats": []}


ON = SimpleNamespace(media=SimpleNamespace(ai_mark=True))
OFF = SimpleNamespace(media=SimpleNamespace(ai_mark=False))


def test_a_picture_is_marked_and_the_owner_may_turn_it_off():
    picture = _png()
    marked = marked_export(_answer("chart.png", picture), ON, owner=True)
    data = base64.b64decode(marked["base64"])
    assert marked["ai_mark"] is True and data != picture and ai_mark.TEXT.encode() in data
    assert marked_export(_answer("chart.png", picture), OFF, owner=True)["ai_mark"] is False
    guest = marked_export(_answer("chart.png", picture), OFF, owner=False)          # a network user's: always
    assert guest["ai_mark"] is True and base64.b64decode(guest["base64"]) != picture


def test_every_picture_inside_a_zip_and_nothing_else():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("slide-01.png", _png())
        archive.writestr("notes.txt", "words")
    marked = marked_export(_answer("deck.zip", out.getvalue()), ON, owner=False)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(marked["base64"]))) as archive:
        assert ai_mark.TEXT.encode() in archive.read("slide-01.png") and archive.read("notes.txt") == b"words"


def test_text_exports_failures_and_broken_zips_pass_unchanged():
    page = _answer("page.html", b"<p>hi</p>")
    assert marked_export(page, ON, owner=False) is page
    failed = {"ok": False, "filename": "", "base64": "", "message": "no browser"}
    assert marked_export(failed, ON, owner=False) is failed
    broken = _answer("deck.zip", b"not a zip")
    assert marked_export(broken, ON, owner=False) is broken
