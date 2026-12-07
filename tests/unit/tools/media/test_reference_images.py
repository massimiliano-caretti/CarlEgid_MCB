"""
generate_image with reference images (FLUX.2 [klein] 4B, comfyui.reference_model):

  - off (no reference_model): the tool's schema and description are the class's own, byte-identical;
  - on: reference_image is offered (no self-portrait argument: CarlEgid has no face of its own);
  - reference_image uploads that image as the first reference of the FLUX.2 graph (the official template's nodes:
    VAEEncode -> ReferenceLatent on the positive and the zeroed negative, Flux2Scheduler, CFGGuider);
  - a "self-portrait" / "selfie" prompt is generated like any other picture (never refused for a missing face).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.integrations.comfyui.workflows import REFERENCE_UPLOAD_NODES, build_reference_image_workflow
from engine.tools.framework.tool_variants import sync_tool_variants
from engine.tools.media import generation
from engine.tools.media.generation import GenerateImageTool

KLEIN = {"unet": "flux-2-klein-4b-fp8.safetensors", "clip": "qwen_3_4b.safetensors", "clip_type": "flux2",
         "vae": "flux2-vae.safetensors", "steps": 4, "cfg": 1.0, "sampler": "euler", "width": 1024, "height": 1024}


def _services(reference_model, tool):
    settings = SimpleNamespace(agent=SimpleNamespace(), comfyui=SimpleNamespace(reference_model=reference_model,
                                                                                image_model={"unet": "z", "clip": "c",
                                                                                             "vae": "v"}))
    return SimpleNamespace(settings=settings, tools=SimpleNamespace(get=lambda name: tool if name == tool.name else None))


@pytest.fixture
def sent(monkeypatch, tmp_path):
    found = {}

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        found.update(workflow=workflow, uploads=uploads)
        return [tmp_path / "out.png"]

    monkeypatch.setattr(generation, "run_comfy_workflow", run_comfy_workflow)
    return found


def test_off_leaves_the_tool_byte_identical_on_offers_the_references():
    tool = GenerateImageTool()
    before = json.dumps([tool.description, tool.input_schema], sort_keys=True)
    sync_tool_variants(_services({}, tool))
    assert json.dumps([tool.description, tool.input_schema], sort_keys=True) == before
    sync_tool_variants(_services(KLEIN, tool))
    assert set(tool.input_schema["properties"]) - set(GenerateImageTool.input_schema["properties"]) == {"reference_image"}
    assert "reference_image" in tool.description and "of_yourself" not in tool.description
    sync_tool_variants(_services({}, tool))
    assert json.dumps([tool.description, tool.input_schema], sort_keys=True) == before
    assert "reference_image" not in GenerateImageTool.input_schema["properties"]    # the class is never changed


def test_the_flux2_graph_joins_each_reference_to_both_conditionings():
    graph = build_reference_image_workflow(KLEIN, "a photo of a cat painting", 2, seed=7)
    loads = [node for node, item in graph.items() if item["class_type"] == "LoadImage"]
    assert loads == list(REFERENCE_UPLOAD_NODES[:2])
    references = [item for item in graph.values() if item["class_type"] == "ReferenceLatent"]
    assert len(references) == 4
    guider = graph["10"]["inputs"]
    assert graph[guider["positive"][0]]["class_type"] == "ReferenceLatent"
    assert graph[guider["negative"][0]]["class_type"] == "ReferenceLatent"
    assert graph["7"]["inputs"]["steps"] == 4 and graph["2"]["inputs"]["type"] == "flux2"
    assert graph["6"]["class_type"] == "EmptyFlux2LatentImage" and graph["9"]["inputs"]["noise_seed"] == 7


def test_a_reference_image_is_uploaded_as_the_first_reference(sent, tmp_path):
    chosen = tmp_path / "vase.png"
    chosen.write_bytes(b"\x89PNG\r\n")
    context = SimpleNamespace(services=_services(KLEIN, GenerateImageTool()))
    result = asyncio.run(GenerateImageTool().run({"prompt": "the vase on a table by a window",
                                                  "reference_image": str(chosen)}, context))
    assert result.ok and sent["uploads"] == {REFERENCE_UPLOAD_NODES[0]: chosen.resolve()}
    assert any(item["class_type"] == "ReferenceLatent" for item in sent["workflow"].values())


def test_a_missing_reference_image_fails_with_a_reason(sent, tmp_path):
    context = SimpleNamespace(services=_services(KLEIN, GenerateImageTool()))
    result = asyncio.run(GenerateImageTool().run({"prompt": "a vase", "reference_image": str(tmp_path / "no.png")},
                                                 context))
    assert not result.ok and "reference image not found" in result.output and not sent


@pytest.mark.parametrize("arguments", [{"prompt": "a self-portrait in oil, warm light"},
                                       {"prompt": "a selfie at the beach"},
                                       {"prompt": "CarlEgid as a robot reading a book"},
                                       {"prompt": "a selfie in the mountains", "of_yourself": True}])
@pytest.mark.parametrize("reference_model", [{}, KLEIN])
def test_a_self_portrait_prompt_is_generated_like_any_other(sent, arguments, reference_model):
    context = SimpleNamespace(services=_services(reference_model, GenerateImageTool()), restricted=False)
    result = asyncio.run(GenerateImageTool().run(dict(arguments), context))
    assert result.ok and "Image generated" in result.output and "no image was chosen" not in result.output
    assert not sent["uploads"]                                            # a plain text-to-image graph, no reference
    assert not any(item["class_type"] == "ReferenceLatent" for item in sent["workflow"].values())
