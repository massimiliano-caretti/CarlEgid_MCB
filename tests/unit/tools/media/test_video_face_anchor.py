"""
A long video of the person keeps her face (engine/tools/media/face_anchor.py, personality.video_face_anchor, off)
and a length asked of extend_video becomes segments told before anything runs (engine/tools/media/video_plan.py).
ComfyUI and ffmpeg are faked: no GPU, no real video.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import persons
from engine.integrations.comfyui.workflows import REFERENCE_UPLOAD_NODES
from engine.tools.media import generation, video, video_plan
from engine.tools.media.video import ExtendVideoTool

WAN = {"unet_gguf": "wan.gguf", "clip": "umt5", "vae": "wan_vae", "width": 832, "height": 480, "length": 49, "fps": 24}
KLEIN = {"unet": "flux-2-klein.safetensors", "clip": "qwen", "clip_type": "flux2", "vae": "flux2.vae"}


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A person with her face on file, a 2-second source video and every GPU / ffmpeg step recorded."""
    folder = tmp_path / "person"
    folder.mkdir()
    (folder / "person.json").write_text("{}", encoding="utf-8")
    layout = persons.layout(folder, "main")
    layout.self_image_dir.mkdir(parents=True)
    face = layout.self_image_dir / "face.png"
    face.write_bytes(b"\x89PNG\r\n")
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"mp4")
    runs, durations = [], {"value": 2.0}

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        runs.append({"start_image": start_image, "uploads": uploads, "workflow": workflow})
        return [tmp_path / f"{'still' if uploads else 'clip'}_{len(runs)}.png"]

    async def probe(path):
        return SimpleNamespace(width=832, height=480, duration=durations["value"])

    async def last_frame(path, target):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"png")
        return target

    async def mp4(path, fps=24.0):
        return path.with_suffix(".mp4")

    async def concat(current, clip, output):
        output.write_bytes(b"mp4")

    monkeypatch.setattr(generation, "run_comfy_workflow", run_comfy_workflow)
    monkeypatch.setattr(video, "run_comfy_workflow", run_comfy_workflow)
    monkeypatch.setattr(video, "probe_media", probe)
    monkeypatch.setattr(video, "extract_last_frame", last_frame)
    monkeypatch.setattr(video, "ensure_mp4", mp4)
    monkeypatch.setattr(video, "concat_continuation", concat)
    monkeypatch.setattr(video, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(video, "resolve_code_path", lambda path, context: Path(path))
    video_plan._TOLD.clear()
    return SimpleNamespace(face=face, source=source, runs=runs, durations=durations,
                           me=SimpleNamespace(person=layout, mind=None), workspace=tmp_path / "ws")


def _context(world, anchor=True, reference=KLEIN):
    async def status(text):
        return None

    settings = SimpleNamespace(comfyui=SimpleNamespace(video_model=dict(WAN), reference_model=reference),
                               personality=SimpleNamespace(video_face_anchor=anchor))
    return SimpleNamespace(services=SimpleNamespace(settings=settings, personality=world.me), restricted=False,
                           workspace=world.workspace, status=status, conversation_id="c1")


def _extend(world, context, **arguments):
    return asyncio.run(ExtendVideoTool().run({"path": str(world.source), **arguments}, context))


def test_on_every_segment_of_her_video_starts_from_her_face(world):
    result = _extend(world, _context(world), prompts=["I wave", "I smile", "I turn"], of_yourself=True)
    assert result.ok
    stills = [run for run in world.runs if run["uploads"]]
    clips = [run for run in world.runs if not run["uploads"]]
    assert len(stills) == len(clips) == 3                                    # every segment, not only the first
    for still, clip in zip(stills, clips):
        assert still["uploads"][REFERENCE_UPLOAD_NODES[1]] == world.face      # her own face as the second image
        assert still["uploads"][REFERENCE_UPLOAD_NODES[0]].name.startswith("last_frame_")
        assert clip["start_image"].name.startswith("still_")                  # the clip animates the anchored frame


@pytest.mark.parametrize("options", [{"anchor": False}, {"reference": {}}])
def test_off_or_without_a_reference_model_nothing_changes(world, options):
    assert _extend(world, _context(world, **options), prompts=["I wave", "I smile"], of_yourself=True).ok
    assert all(not run["uploads"] for run in world.runs) and len(world.runs) == 2
    assert all(run["start_image"].name.startswith("last_frame_") for run in world.runs)


def test_a_video_of_something_else_is_never_anchored(world):
    assert _extend(world, _context(world), prompts=["the waves roll in"]).ok
    assert len(world.runs) == 1 and not world.runs[0]["uploads"]


def test_a_length_asked_is_planned_and_told_before_generating(world):
    context = _context(world, anchor=False)
    first = _extend(world, context, prompt="the waves roll in", duration_seconds=12)
    assert first.ok and not world.runs
    assert "Plan only, nothing generated yet" in first.output and "5 extension(s)" in first.output
    assert "about 2.0 s each" in first.output and "at most 5 times" in first.output
    second = _extend(world, context, prompt="the waves roll in", duration_seconds=12)
    assert second.ok and len(world.runs) == 5
    assert {run["workflow"]["7"]["inputs"]["length"] for run in world.runs} == {49}


def test_a_longer_total_lengthens_the_segments_up_to_the_cap():
    assert video_plan.plan(30, 2.0, WAN, None, 5, 241) == (5, 137)            # 5 segments of ~5.7 s
    refused = video_plan.plan(70, 2.0, WAN, None, 5, 241)
    assert isinstance(refused, str) and "at most 52 s" in refused and "BEFORE generating" in refused


def test_an_unreachable_length_is_refused_before_anything_runs(world):
    result = _extend(world, _context(world), prompt="the waves", duration_seconds=70)
    assert not result.ok and not world.runs and "at most 52 s" in result.output
