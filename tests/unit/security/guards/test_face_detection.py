"""
The face check of the likeness guard (engine/security/guards/face_detection.py, TODO_LIST OBJ-4), on synthetic
pictures only (tests/support/synthetic_faces.py: drawn faces, drawn objects):

  - drawn faces of five skin tones and three sizes are found; so are a face turned sideways, a small face in a large
    photo (the tiles), a face in the second frame of an animated GIF and one with an alpha channel;
  - drawn objects and textures (a cube, a mug, a chair, a gradient, a checkerboard, noise) pass;
  - what cannot be checked says why and is refused: no detector file, a file that is not the pinned YuNet, an image
    that cannot be read;
  - the detector ships in the repository (engine/security/guards/vendor/, owner 2026-12-19): the bundled copy is found
    with no models folder at all, a tampered bundled copy is never used, the models folder is still the fallback;
  - nothing is imported before a check runs (the start-up stays the same).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from engine.security.guards import face_detection as fd
from tests.support import synthetic_faces as synthetic

MODEL = fd.BUNDLED
needs_model = pytest.mark.skipif(not MODEL.is_file(), reason="the bundled YuNet is missing from the checkout")


@needs_model
@pytest.mark.parametrize("size", [40, 80, 160])
@pytest.mark.parametrize("skin", synthetic.SKINS)
def test_drawn_faces_are_found(tmp_path, size, skin):
    found = fd.check(synthetic.save(synthetic.face(size, skin), tmp_path, "face.png"), MODEL)
    assert found.status == fd.FACES and found.refused and found.faces == 1, found
    assert found.scores[0] >= fd.SCORE and found.largest_px > size * 0.5


@needs_model
def test_turned_small_animated_and_transparent_faces_are_found(tmp_path):
    from PIL import Image

    sideways = synthetic.face(120).rotate(90, expand=True)
    large = Image.new("RGB", (4000, 3000), (90, 110, 130))
    large.paste(synthetic.face(120).resize((100, 100)), (3000, 2200))    # about 1/40 of the width: seen in a tile
    animated = tmp_path / "animated.gif"
    synthetic.objects()["cube"].save(animated, save_all=True, append_images=[synthetic.face(200).resize((512, 512))])
    transparent = tmp_path / "transparent.png"
    synthetic.face(120).convert("RGBA").save(transparent)
    for path in (synthetic.save(sideways, tmp_path, "sideways.png"), synthetic.save(large, tmp_path, "large.jpg"),
                 animated, transparent):
        assert fd.check(path, MODEL).status == fd.FACES, path.name
    assert fd.check(tmp_path / "large.jpg", MODEL).views > 4               # the tiles were looked at


@needs_model
@pytest.mark.parametrize("name", ["cube", "mug", "chair", "gradient", "checkerboard", "noise"])
def test_drawn_objects_pass(tmp_path, name):
    found = fd.check(synthetic.save(synthetic.objects()[name], tmp_path, f"{name}.png"), MODEL)
    assert found.status == fd.NONE and not found.refused and found.views == 4, found


def test_no_detector_is_unchecked_and_refused(tmp_path):
    photo = synthetic.save(synthetic.objects()["cube"], tmp_path, "cube.png")
    found = fd.check(photo, tmp_path / "missing" / fd.MODEL_FILE)
    assert found.status == fd.UNCHECKED and found.refused and found.kind == fd.NO_DETECTOR
    assert "neither bundled with CarlEgid nor in the models folder" in found.reason


def test_a_different_detector_file_is_not_used(tmp_path):
    fake = tmp_path / fd.MODEL_FILE
    fake.write_bytes(b"not the pinned YuNet")
    found = fd.check(synthetic.save(synthetic.objects()["mug"], tmp_path, "mug.png"), fake)
    assert found.status == fd.UNCHECKED and found.kind == fd.NO_DETECTOR and "SHA-256" in found.reason


@needs_model
def test_an_unreadable_image_is_unchecked_and_refused(tmp_path):
    broken = tmp_path / "photo.jpg"
    broken.write_bytes(b"\xff\xd8 this is not a picture")
    found = fd.check(broken, MODEL)
    assert found.status == fd.UNCHECKED and found.refused and found.kind == fd.UNREADABLE
    assert "could not be read" in found.reason
    assert fd.check(tmp_path / "missing.png", MODEL).kind == fd.UNREADABLE


def test_the_bundled_detector_is_found_and_used_with_no_models_folder(tmp_path, monkeypatch):
    from types import SimpleNamespace

    assert fd.BUNDLED.is_file() and fd.BUNDLED.parent.name == "vendor"
    assert (fd.BUNDLED.parent / "LICENSE-yunet").is_file()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))                        # no ~/00_MODELLI_LLM, no ~/models
    for settings in (SimpleNamespace(paths=SimpleNamespace(models_dir=tmp_path / "empty")), SimpleNamespace()):
        assert fd.model_path(settings) == fd.BUNDLED
    photo = synthetic.save(synthetic.objects()["cube"], tmp_path, "cube.png")
    found = fd.check(photo, fd.model_path(SimpleNamespace()))
    assert found.status == fd.NONE and found.views == 4, found


def test_a_tampered_bundled_copy_is_never_used(tmp_path, monkeypatch):
    from types import SimpleNamespace

    tampered = tmp_path / "vendor" / fd.MODEL_FILE
    tampered.parent.mkdir()
    data = bytearray(fd.BUNDLED.read_bytes())
    data[-1] ^= 0xFF                                                          # one byte changed: another SHA-256
    tampered.write_bytes(bytes(data))
    monkeypatch.setattr(fd, "BUNDLED", tampered)
    settings = SimpleNamespace(paths=SimpleNamespace(models_dir=tmp_path / "models"))
    assert fd.model_path(settings) == tampered                                # nothing else: named, then refused
    found = fd.check(synthetic.save(synthetic.objects()["mug"], tmp_path, "mug.png"), fd.model_path(settings))
    assert found.status == fd.UNCHECKED and found.refused and found.kind == fd.NO_DETECTOR
    assert "SHA-256" in found.reason
    pinned = tmp_path / "models" / fd.MODEL_FOLDER / fd.MODEL_FILE           # the models folder's pinned copy wins
    pinned.parent.mkdir(parents=True)
    pinned.write_bytes(MODEL.read_bytes())
    assert fd.model_path(settings) == pinned
    assert fd.check(tmp_path / "mug.png", pinned).status == fd.NONE


def test_the_models_folder_is_the_fallback_without_a_bundled_copy(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(fd, "BUNDLED", tmp_path / "no-vendor" / fd.MODEL_FILE)
    settings = SimpleNamespace(paths=SimpleNamespace(models_dir=tmp_path))
    assert fd.model_path(settings) == tmp_path / fd.MODEL_FOLDER / fd.MODEL_FILE       # neither there: the usual place
    (tmp_path / fd.MODEL_FILE).write_bytes(b"x")
    assert fd.model_path(settings) == tmp_path / fd.MODEL_FILE                         # directly in the folder
    (tmp_path / fd.MODEL_FOLDER).mkdir()
    (tmp_path / fd.MODEL_FOLDER / fd.MODEL_FILE).write_bytes(b"x")
    assert fd.model_path(settings) == tmp_path / fd.MODEL_FOLDER / fd.MODEL_FILE


def test_nothing_heavy_is_imported_until_a_check_runs():
    code = ("import sys; import engine.security.guards.likeness_guard, engine.tools.media.photo3d; "
            "print(sorted(m for m in ('onnxruntime', 'numpy', 'PIL') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         cwd=Path(__file__).resolve().parents[4])
    assert out.returncode == 0, out.stderr
    assert "onnxruntime" not in out.stdout
