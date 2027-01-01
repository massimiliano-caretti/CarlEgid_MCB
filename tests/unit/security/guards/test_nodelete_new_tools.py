"""
Deletion guard (I59) for the tools merged after it: a second call with the same name never overwrites a file
delivered earlier in the chat's outputs folder (create_3d_model, create_midi, Fritzing exports, fiscal XLSX via
free names; free_stem itself).
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.formats.mesh3d.test_media3d_model_tool import CUBE
from tests.unit.formats.mesh3d.test_media3d_model_tool import run_tool as run_3d
from tests.unit.formats.midi.test_midi_create_tool import MELODY
from tests.unit.formats.midi.test_midi_create_tool import run_tool as run_midi

from engine.security.guards.user_files import free_stem


def test_free_stem(tmp_path):
    assert free_stem(tmp_path, "song", [".mid", ".wav"]) == "song"
    (tmp_path / "song.wav").write_bytes(b"earlier")
    assert free_stem(tmp_path, "song", [".mid", ".wav"]) == "song_2"
    (tmp_path / "song_2.mid").write_bytes(b"earlier")
    assert free_stem(tmp_path, "song", [".mid", ".wav"]) == "song_3"


def test_render_preview_never_overwrites_a_different_file(tmp_path):
    from engine.security.guards.user_files import render_preview

    outputs, scratch = tmp_path / "outputs", tmp_path / "scratch"
    outputs.mkdir()
    target = outputs / "song_pianoroll.png"
    first = render_preview(target, lambda out: out.write_bytes(b"PNG-1"), scratch)
    assert first == target and target.read_bytes() == b"PNG-1"
    mtime = target.stat().st_mtime_ns
    same = render_preview(target, lambda out: out.write_bytes(b"PNG-1"), scratch)   # identical: nothing written
    assert same == target and target.stat().st_mtime_ns == mtime
    target.write_bytes(b"the user's annotated picture")
    other = render_preview(target, lambda out: out.write_bytes(b"PNG-2"), scratch)
    assert target.read_bytes() == b"the user's annotated picture"
    assert other == outputs / "song_pianoroll_2.png" and other.read_bytes() == b"PNG-2"
    assert not list(scratch.iterdir())                                       # the staging file is gone


def test_inspect_previews_keep_a_users_file_of_the_same_name(services):
    import asyncio

    from engine.tools.media.midi import inspect_midi

    _, context = run_midi(services, {"score": MELODY, "filename": "tune", "wav": False}, "inspect-preview")
    outputs = context.workspace / "outputs"
    roll = outputs / "tune_pianoroll.png"
    again = asyncio.run(inspect_midi(outputs / "tune.mid", context))          # the same rendering: same file
    assert f"Piano roll: {roll}" in again.output
    roll.write_bytes(b"edited by the user")
    result = asyncio.run(inspect_midi(outputs / "tune.mid", context))
    assert roll.read_bytes() == b"edited by the user"
    assert "tune_pianoroll_2.png" in result.output


def test_create_3d_model_twice_keeps_the_first_files(services):
    first, context = run_3d(services, {"scene": CUBE, "formats": ["stl"], "filename": "part"})
    outputs = context.workspace / "outputs"
    original = (outputs / "part.stl").read_bytes()
    (outputs / "part.stl").write_bytes(original + b"user edit")          # the user kept working on it
    second, _ = run_3d(services, {"scene": CUBE, "formats": ["stl"], "filename": "part"})
    assert first.ok and second.ok
    assert (outputs / "part.stl").read_bytes() == original + b"user edit"
    assert (outputs / "part_2.stl").is_file() and "part_2.stl" in second.output


def test_create_midi_twice_keeps_the_first_files(services):
    first, context = run_midi(services, {"score": MELODY, "filename": "ode", "wav": False})
    outputs = context.workspace / "outputs"
    before = (outputs / "ode.mid").read_bytes()
    second, _ = run_midi(services, {"score": MELODY, "filename": "ode", "wav": False})
    assert first.ok and second.ok
    assert (outputs / "ode.mid").read_bytes() == before and (outputs / "ode_2.mid").is_file()
    assert (outputs / "ode_pianoroll.png").is_file() and (outputs / "ode_2_pianoroll.png").is_file()


def test_fritzing_exports_never_replace_an_earlier_export(tmp_path):
    from engine.formats.fritzing import writer

    folder = tmp_path / "outputs"
    folder.mkdir()
    earlier = folder / "board_bom.csv"
    earlier.write_text("the user's edited BOM")

    class Sketch:                                                       # bom_csv only reads the parts
        pass

    original = writer.EXPORTS["bom_csv"]
    writer.EXPORTS["bom_csv"] = ("_bom.csv", lambda sketch: "new bom")
    try:
        (made,) = writer.export(Sketch(), ["bom_csv"], folder, "board")
    finally:
        writer.EXPORTS["bom_csv"] = original
    assert earlier.read_text() == "the user's edited BOM"
    assert made == Path(folder / "board_2_bom.csv") and made.read_text() == "new bom"
