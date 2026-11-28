"""
generate_image with reference images (FLUX.2 [klein] 4B, comfyui.reference_model; the owner's request 2026-10-23:
photorealistic pictures of HER, with the face the owner chose as her):

  - off (no reference_model): the tool's schema and description are the class's own, byte-identical;
  - on: of_yourself / reference_image are offered and the description tells her she can picture herself;
  - of_yourself=true uploads her chosen image as the first reference of the FLUX.2 graph (the official template's
    nodes: VAEEncode -> ReferenceLatent on the positive and the zeroed negative, Flux2Scheduler, CFGGuider);
  - without a chosen image, of_yourself fails with a reason (never a picture of someone else).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from engine.integrations.comfyui.workflows import REFERENCE_UPLOAD_NODES, build_reference_image_workflow
from engine.tools.framework.tool_variants import sync_tool_variants
from engine.tools.media import generation
from engine.tools.media.generation import GenerateImageTool
from engine.tools.media.photo_prompt import photo_prompt

KLEIN = {"unet": "flux-2-klein-4b-fp8.safetensors", "clip": "qwen_3_4b.safetensors", "clip_type": "flux2",
         "vae": "flux2-vae.safetensors", "steps": 4, "cfg": 1.0, "sampler": "euler", "width": 1024, "height": 1024}


def _services(reference_model, tool):
    settings = SimpleNamespace(agent=SimpleNamespace(), comfyui=SimpleNamespace(reference_model=reference_model,
                                                                                image_model={"unet": "z", "clip": "c",
                                                                                             "vae": "v"}))
    return SimpleNamespace(settings=settings, tools=SimpleNamespace(get=lambda name: tool if name == tool.name else None))


def test_off_leaves_the_tool_byte_identical_on_offers_the_references():
    tool = GenerateImageTool()
    before = json.dumps([tool.description, tool.input_schema], sort_keys=True)
    sync_tool_variants(_services({}, tool))
    assert json.dumps([tool.description, tool.input_schema], sort_keys=True) == before
    sync_tool_variants(_services(KLEIN, tool))
    assert {"of_yourself", "reference_image"} <= set(tool.input_schema["properties"])
    assert "of_yourself=true" in tool.description and "never say you cannot" in tool.description
    sync_tool_variants(_services({}, tool))
    assert json.dumps([tool.description, tool.input_schema], sort_keys=True) == before
    assert "of_yourself" not in GenerateImageTool.input_schema["properties"]        # the class is never changed


def test_the_flux2_graph_joins_each_reference_to_both_conditionings():
    graph = build_reference_image_workflow(KLEIN, "a photo of me painting", 2, seed=7)
    loads = [node for node, item in graph.items() if item["class_type"] == "LoadImage"]
    assert loads == list(REFERENCE_UPLOAD_NODES[:2])
    references = [item for item in graph.values() if item["class_type"] == "ReferenceLatent"]
    assert len(references) == 4
    guider = graph["10"]["inputs"]
    assert graph[guider["positive"][0]]["class_type"] == "ReferenceLatent"
    assert graph[guider["negative"][0]]["class_type"] == "ReferenceLatent"
    assert graph["7"]["inputs"]["steps"] == 4 and graph["2"]["inputs"]["type"] == "flux2"
    assert graph["6"]["class_type"] == "EmptyFlux2LatentImage" and graph["9"]["inputs"]["noise_seed"] == 7


def test_of_yourself_uploads_her_chosen_image(monkeypatch, tmp_path):
    mine = tmp_path / "her.png"
    mine.write_bytes(b"\x89PNG\r\n")
    sent = {}

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        sent.update(workflow=workflow, uploads=uploads)
        return [tmp_path / "out.png"]

    monkeypatch.setattr(generation, "run_comfy_workflow", run_comfy_workflow)
    from engine.tools.media import self_identity
    monkeypatch.setattr(self_identity, "portrait", lambda context: mine)
    services = _services(KLEIN, GenerateImageTool())
    context = SimpleNamespace(services=services)
    result = asyncio.run(GenerateImageTool().run({"prompt": "me painting by a window", "of_yourself": True}, context))
    assert result.ok and sent["uploads"] == {REFERENCE_UPLOAD_NODES[0]: mine}
    assert any(item["class_type"] == "ReferenceLatent" for item in sent["workflow"].values())
    text = next(item["inputs"]["text"] for item in sent["workflow"].values() if item["class_type"] == "CLIPTextEncode")
    # her face named for FLUX.2; a picture of her is a photo (2026-11-25): the photo prompt of the model's words
    assert text == generation.SELF_PREFIX + photo_prompt("me painting by a window", person=True)
    assert text.endswith("real materials and textures") and "me painting by a window" in text


def test_of_yourself_without_a_chosen_image_fails_with_a_reason(monkeypatch):
    from engine.tools.media import self_identity
    monkeypatch.setattr(self_identity, "portrait", lambda context: None)
    services = _services(KLEIN, GenerateImageTool())
    result = asyncio.run(GenerateImageTool().run({"prompt": "me", "of_yourself": True}, SimpleNamespace(services=services)))
    assert not result.ok and "no image was chosen as you" in result.output
