"""
The one entry point of every photo-to-3D route (engine/tools/media/photo3d.py, TODO_LIST OBJ-4 / OBJ-5), with the
real services, the real face detector (synthetic pictures only) and a stand-in builder that writes a GLB and a PNG:

  - a drawn face: refused by default, the builder never runs; confirmed in the dialog: built, and the GLB and the PNG
    still carry the AI-generated mark with the route "photo" (also with the owner's media.ai_mark off); the next
    request asks again;
  - a drawn object: no dialog, built and marked;
  - the result names the route and carries the strongest notice; the 3D card carries route "photo";
  - a file the mark cannot go into (an OBJ) makes the result a failure: nothing unmarked is delivered;
  - no other engine module writes the "photo" route: a new photograph route has to come through here.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from engine.security.guards import face_detection as fd
from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY
from engine.storage import ai_mark_3d
from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE
from engine.tools.media import photo3d
from tests.support import synthetic_faces as synthetic

ROOT = Path(__file__).resolve().parents[4]
MODEL = fd.BUNDLED                                       # shipped in the repository (engine/security/guards/vendor/)
needs_model = pytest.mark.skipif(not MODEL.is_file(), reason="the bundled YuNet is missing from the checkout")
CUBE = {"name": "cube", "parts": [{"name": "cube", "shape": "box", "size": [10, 10, 10], "color": "red"}]}


class Session:
    """The chat: the person's answers to the dialogs, and the builder's calls."""

    def __init__(self, services, *answers, interactive=True):
        from engine.tools.framework.base import ToolContext

        self.services, self.answers, self.shown, self.built = services, list(answers), [], []
        self.context = ToolContext(conversation_id="photo3d", model_name="m", services=services, emit=self.emit,
                                   interactive=interactive)

    async def emit(self, event):
        if event.type == "permission_request":
            self.shown.append(event.data)
            decision = self.answers.pop(0) if self.answers else DENY
            self.services.permissions.resolve(event.data["request_id"], decision)

    async def build(self, photo: Path, outputs: Path) -> list[Path]:
        from engine.formats.mesh3d import scene as sc
        from engine.formats.mesh3d.preview import render_model

        self.built.append(photo.name)
        scene = sc.build_scene(CUBE)
        glb = sc.write_glb(scene, outputs / f"{photo.stem}_3d.glb", sc.ground_offset(scene))
        return [glb, render_model(scene.model(), outputs / f"{photo.stem}_3d_preview.png", 160, 120)]

    def run(self, photo: Path, build=None):
        return asyncio.run(photo3d.reconstruct_from_photo(self.context, photo, build or self.build))


@pytest.fixture()
def detector(monkeypatch):
    monkeypatch.setattr(fd, "model_path", lambda settings: MODEL)


def _marked_photo(path: Path) -> bool:
    data = path.read_bytes()
    if path.suffix == ".glb":
        return ai_mark_3d.route_of(data, ".glb") == "photo"
    return DIGITAL_SOURCE_TYPE.encode() in data


@needs_model
def test_a_face_is_refused_then_confirmed_for_one_request_and_still_marked(services, detector, tmp_path):
    services.settings.media.ai_mark = False                   # the owner's own media unmarked: the photo route is not
    photo = synthetic.save(synthetic.face(160), tmp_path, "portrait.png")
    session = Session(services, DENY, ALLOW_ONCE)
    refused = session.run(photo)
    assert session.built == [] and refused.files == [] and "REFUSED by the likeness guard" in refused.output
    assert refused.structured == {"refused": True, "likeness": fd.FACES, "faces": 1}
    confirmed = session.run(photo)
    assert session.built == ["portrait.png"] and len(session.shown) == 2      # asked again: nothing was remembered
    assert all(shown["once_only"] for shown in session.shown)
    assert confirmed.ok and len(confirmed.files) == 2 and all(_marked_photo(path) for path in confirmed.files)
    assert "THIS request only" in confirmed.output and "INVENTED, NOT MEASURED" in confirmed.output
    assert confirmed.structured["confirmed"] is True and confirmed.structured["route"] == "photo"
    card = (confirmed.cards or [confirmed.preview])[0]
    assert card["route"] == "photo" and card["format"] == "glb"
    third = session.run(photo)                                # a third request: the dialog again (denied this time)
    assert len(session.shown) == 3 and "REFUSED" in third.output and session.built == ["portrait.png"]


@needs_model
def test_an_object_photo_is_built_without_a_dialog(services, detector, tmp_path):
    photo = synthetic.save(synthetic.objects()["mug"], tmp_path, "mug.png")
    session = Session(services)
    result = session.run(photo)
    assert session.shown == [] and session.built == ["mug.png"]
    assert result.ok and all(_marked_photo(path) for path in result.files)
    assert "no face found" in result.output and "photographic reconstruction" in result.output


@needs_model
def test_nobody_to_confirm_means_refused(services, detector, tmp_path):
    photo = synthetic.save(synthetic.face(120), tmp_path, "face.png")
    session = Session(services, ALLOW_ONCE, interactive=False)
    result = session.run(photo)
    assert session.shown == [] and session.built == [] and "Nobody at the CarlEgid window" in result.output


def test_without_a_detector_it_asks_and_says_why(services, monkeypatch, tmp_path):
    monkeypatch.setattr(fd, "model_path", lambda settings: tmp_path / "no" / fd.MODEL_FILE)
    photo = synthetic.save(synthetic.objects()["cube"], tmp_path, "cube.png")
    session = Session(services, DENY)
    result = session.run(photo)
    assert "could not be checked for faces" in result.output and session.built == []
    assert "face detector is not available" in session.shown[0]["summary"]


def test_a_file_the_mark_cannot_go_into_is_not_delivered(services, monkeypatch, tmp_path):
    monkeypatch.setattr(fd, "check", lambda photo, model: fd.FaceCheck(fd.NONE, views=4))
    photo = synthetic.save(synthetic.objects()["cube"], tmp_path, "cube.png")

    async def obj_builder(photo, outputs):
        path = outputs / "cube.obj"
        path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        return [path]
    result = Session(services).run(photo, obj_builder)
    assert not result.ok and "NOT delivered" in result.output and "cube.obj" in result.output and result.files == []


def test_no_other_module_writes_the_photo_route():
    """A photograph route must come through reconstruct_from_photo (guard, mark, notice): nobody else passes "photo"
    to the mark, to a viewer card or to the notices."""
    writes = re.compile(r"""(?:route\s*=\s*|mark(?:_for|_files)?\([^)]*,\s*|notice\()["']photo["']""")
    found = sorted(str(path.relative_to(ROOT)) for path in (ROOT / "engine").rglob("*.py")
                   if writes.search(path.read_text(encoding="utf-8")))
    assert found == []                                         # photo3d.py uses its ROUTE constant only
    source = (ROOT / "engine" / "tools" / "media" / "photo3d.py").read_text(encoding="utf-8")
    assert 'ROUTE = "photo"' in source and "admit_photo(context, photo)" in source
    users = sorted(str(path.relative_to(ROOT)) for path in (ROOT / "engine").rglob("*.py")
                   if re.search(r"\bphoto3d\.ROUTE\b|from engine\.tools\.media\.photo3d import .*\bROUTE\b",
                                path.read_text(encoding="utf-8")))
    assert users == []
