"""
Videos and pictures of the person keep HER face, and the length the person asked is checked before generating
(engine/tools/media/self_identity.py, generation.py GenerateVideoTool, engine/agents/loop/media_duration.py). The
live case of 2026-11-22: generate_video from a text prompt only (a stranger's face), "at least 12 s" asked and a
2-second clip made, the limit told only afterwards. No GPU: ComfyUI is faked.
"""

from __future__ import annotations

import asyncio
import contextvars
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.loop import media_duration
from engine.core import persons
from engine.integrations.comfyui.workflows import REFERENCE_UPLOAD_NODES
from engine.tools.media import generation, self_identity
from engine.tools.media.generation import GenerateImageTool, GenerateVideoTool

WAN = {"unet_gguf": "wan.gguf", "clip": "umt5.safetensors", "vae": "wan_vae.safetensors", "width": 832,
       "height": 480, "length": 49, "fps": 24}
KLEIN = {"unet": "flux-2-klein.safetensors", "clip": "qwen.safetensors", "clip_type": "flux2", "vae": "flux2.vae"}


def _person(folder: Path, person_id: str, images: int = 1) -> SimpleNamespace:
    """A living self whose identity folder holds `images` pictures (no image chosen in her mind)."""
    folder.mkdir(parents=True)
    (folder / "person.json").write_text("{}", encoding="utf-8")
    layout = persons.layout(folder, person_id)
    layout.self_image_dir.mkdir(parents=True)
    for index in range(images):
        (layout.self_image_dir / f"face_{index}.png").write_bytes(b"\x89PNG\r\n")
    return SimpleNamespace(person=layout, mind=None)


def _context(owner_self, reference=None, restricted=False):
    comfyui = SimpleNamespace(video_model=dict(WAN), reference_model=reference or {}, image_model={})
    services = SimpleNamespace(settings=SimpleNamespace(comfyui=comfyui), personality=owner_self)
    return SimpleNamespace(services=services, restricted=restricted)


@pytest.fixture
def comfy(monkeypatch, tmp_path):
    runs = []

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        runs.append({"workflow": workflow, "start_image": start_image, "uploads": uploads})
        kind = "still" if uploads else "clip"
        return [tmp_path / f"{kind}_{len(runs)}.webp"]

    async def converted(path, fps=24.0):
        return path

    monkeypatch.setattr(generation, "run_comfy_workflow", run_comfy_workflow)
    monkeypatch.setattr(generation, "convert_webp_to_mp4", converted)
    return runs


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_a_video_of_her_starts_from_a_still_of_her_own_face(comfy, tmp_path):
    her = _person(tmp_path / "main", "main")
    result = _run(GenerateVideoTool(), {"prompt": "me reading by a window", "of_yourself": True},
                  _context(her, reference=KLEIN))
    face = her.person.self_image_dir / "face_0.png"
    assert result.ok and len(comfy) == 2
    assert comfy[0]["uploads"] == {REFERENCE_UPLOAD_NODES[0]: face}           # the still: her face as reference
    assert comfy[1]["start_image"] == tmp_path / "still_1.webp"               # the clip animates that still
    assert comfy[1]["workflow"]["7"]["inputs"]["start_image"] == ["11", 0]


def test_without_a_reference_model_her_own_image_is_the_first_frame(comfy, tmp_path):
    her = _person(tmp_path / "main", "main")
    assert _run(GenerateVideoTool(), {"prompt": "me walking", "of_yourself": True}, _context(her)).ok
    assert len(comfy) == 1 and comfy[0]["start_image"] == her.person.self_image_dir / "face_0.png"


def test_a_male_persons_video_gets_his_own_face_and_his_name_counts(comfy, tmp_path, monkeypatch):
    owner_person = _person(tmp_path / "main", "main")
    him = _person(tmp_path / "him", "him")
    monkeypatch.setattr(persons, "name", lambda person_id=None: "Arturo" if person_id == "him" else "Bea")

    def turn():
        persons.serve_with(him)                      # his account's own person serves this turn
        persons.speak_as("him")
        return _run(GenerateVideoTool(), {"prompt": "Arturo cooking in his kitchen"}, _context(owner_person,
                                                                                               restricted=True))

    result = contextvars.copy_context().run(turn)
    assert result.ok and comfy[0]["start_image"] == him.person.self_image_dir / "face_0.png"   # never hers


def test_no_image_of_her_fails_before_generating(comfy, tmp_path):
    nobody = _person(tmp_path / "main", "main", images=0)
    result = _run(GenerateVideoTool(), {"prompt": "me dancing", "of_yourself": True}, _context(nobody))
    assert not result.ok and "no image was chosen as you" in result.output and not comfy


def test_a_video_of_something_else_is_text_only_as_before(comfy, tmp_path):
    her = _person(tmp_path / "main", "main")
    assert _run(GenerateVideoTool(), {"prompt": "waves on a beach at dawn"}, _context(her, reference=KLEIN)).ok
    assert len(comfy) == 1 and comfy[0]["start_image"] is None


def test_a_length_over_the_limit_is_told_before_anything_runs(comfy, tmp_path):
    her = _person(tmp_path / "main", "main")
    result = _run(GenerateVideoTool(), {"prompt": "waves", "duration_seconds": 12}, _context(her))
    assert not result.ok and not comfy
    assert "at most 10 s" in result.output and "BEFORE generating" in result.output and "extend_video" in result.output


def test_a_length_within_the_limit_reaches_the_workflow_and_the_result(comfy, tmp_path):
    her = _person(tmp_path / "main", "main")
    result = _run(GenerateVideoTool(), {"prompt": "waves", "duration_seconds": 5}, _context(her))
    assert result.ok and comfy[0]["workflow"]["7"]["inputs"]["length"] == 121 and "(5.0 s)" in result.output


def test_a_picture_of_a_male_person_uses_his_face(monkeypatch, tmp_path):
    him = _person(tmp_path / "him", "him")
    sent = {}

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        sent["uploads"] = uploads
        return [tmp_path / "out.png"]

    monkeypatch.setattr(generation, "run_comfy_workflow", run_comfy_workflow)

    def turn():
        persons.serve_with(him)
        return _run(GenerateImageTool(), {"prompt": "me at the sea", "of_yourself": True},
                    _context(SimpleNamespace(mind=None, person=None), reference=KLEIN))

    assert contextvars.copy_context().run(turn).ok
    assert sent["uploads"] == {REFERENCE_UPLOAD_NODES[0]: him.person.self_image_dir / "face_0.png"}


@pytest.mark.parametrize("text, seconds", [("volevo che durasse almeno 12 secondi", 12),
                                           ("fammi un video di dodici secondi", 12), ("un clip da 30 s", 30),
                                           ("make it half a minute long", 30), ("a video of 1.5 minutes", 90),
                                           ("crea un video di te al mare", None)])
def test_the_length_asked_is_read_from_the_request(text, seconds):
    assert media_duration.asked_seconds(text) == seconds


def test_the_length_asked_fills_only_a_video_call_without_one():
    loop = SimpleNamespace(echo_request="voglio un video di almeno 12 secondi", _request_text="")
    call = {"name": "generate_video", "arguments": {"prompt": "x"}}
    media_duration.fill(loop, call)
    assert call["arguments"]["duration_seconds"] == 12
    given = {"name": "generate_video", "arguments": {"prompt": "x", "length_frames": 49}}
    media_duration.fill(loop, given)
    assert "duration_seconds" not in given["arguments"]
    other = {"name": "generate_image", "arguments": {"prompt": "x"}}
    media_duration.fill(loop, other)
    assert "duration_seconds" not in other["arguments"]
    assert self_identity.video_frames({"duration_seconds": 12}, WAN, 241) == (289, 12.0, True)
