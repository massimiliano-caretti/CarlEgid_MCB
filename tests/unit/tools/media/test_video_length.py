"""
The length the person asked for a video is checked before generating (engine/tools/media/generation.py
GenerateVideoTool, video_frames; engine/agents/loop/media_duration.py). The live case of 2026-11-22: "at least 12 s"
asked and a 2-second clip made, the limit told only afterwards. A video whose prompt names a self-portrait or a
selfie is generated from its text like any other (CarlEgid has no face of its own). No GPU: ComfyUI is faked.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.loop import media_duration
from engine.tools.media import generation
from engine.tools.media.generation import GenerateVideoTool

WAN = {"unet_gguf": "wan.gguf", "clip": "umt5.safetensors", "vae": "wan_vae.safetensors", "width": 832,
       "height": 480, "length": 49, "fps": 24}
KLEIN = {"unet": "flux-2-klein.safetensors", "clip": "qwen.safetensors", "clip_type": "flux2", "vae": "flux2.vae"}


def _context(reference=None, restricted=False):
    comfyui = SimpleNamespace(video_model=dict(WAN), reference_model=reference or {}, image_model={})
    services = SimpleNamespace(settings=SimpleNamespace(comfyui=comfyui))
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


def test_a_video_of_something_is_text_only(comfy):
    assert _run(GenerateVideoTool(), {"prompt": "waves on a beach at dawn"}, _context(reference=KLEIN)).ok
    assert len(comfy) == 1 and comfy[0]["start_image"] is None


@pytest.mark.parametrize("arguments", [{"prompt": "a selfie video walking by the sea"},
                                       {"prompt": "a self-portrait timelapse of a painter"},
                                       {"prompt": "CarlEgid waving at the camera"},
                                       {"prompt": "me dancing", "of_yourself": True}])
@pytest.mark.parametrize("reference", [None, KLEIN])
def test_a_self_portrait_video_is_generated_from_its_text(comfy, arguments, reference):
    result = _run(GenerateVideoTool(), dict(arguments), _context(reference=reference))
    assert result.ok and "Video generated" in result.output and "no image was chosen" not in result.output
    assert len(comfy) == 1 and comfy[0]["start_image"] is None and not comfy[0]["uploads"]


def test_a_given_start_image_is_animated(comfy, tmp_path):
    start = tmp_path / "start.png"
    start.write_bytes(b"\x89PNG\r\n")
    assert _run(GenerateVideoTool(), {"prompt": "the leaves move", "start_image_path": str(start)}, _context()).ok
    assert comfy[0]["start_image"] == start.resolve() and comfy[0]["workflow"]["7"]["inputs"]["start_image"] == ["11", 0]


def test_a_length_over_the_limit_is_told_before_anything_runs(comfy):
    result = _run(GenerateVideoTool(), {"prompt": "waves", "duration_seconds": 12}, _context())
    assert not result.ok and not comfy
    assert "at most 10 s" in result.output and "BEFORE generating" in result.output and "extend_video" in result.output


def test_a_length_within_the_limit_reaches_the_workflow_and_the_result(comfy):
    result = _run(GenerateVideoTool(), {"prompt": "waves", "duration_seconds": 5}, _context())
    assert result.ok and comfy[0]["workflow"]["7"]["inputs"]["length"] == 121 and "(5.0 s)" in result.output


def test_the_frames_asked_from_seconds_or_frames():
    assert generation.video_frames({"duration_seconds": 12}, WAN, 241) == (289, 12.0, True)
    assert generation.video_frames({"duration_seconds": "4,5"}, WAN, 241) == (109, 4.5, False)
    assert generation.video_frames({"length_frames": 49}, WAN, 241) == (49, 49 / 24, False)
    assert generation.video_frames({}, WAN, 241) == (None, None, False)
    assert generation.video_frames({"duration_seconds": "x"}, WAN, 241) == (None, None, False)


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
