"""Every image path with the photo helper (photo_style.py): a photo request gets the photo prompt, the photo preset's
steps and size and a record of them; any other request builds exactly the graph and the text it built before."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.api.compat import images
from engine.integrations.comfyui.photo_preset import TIERS
from engine.integrations.comfyui.workflows import build_image_edit_workflow, build_text_to_image_workflow
from engine.tools.media import generation, image_edit, photo_style
from engine.tools.media.generation import GenerateImageTool
from engine.tools.media.image_edit import EditImageTool

FLUX3 = {"unet": "flux-3-image-klein-Q8_0.gguf", "clip": "qwen3vl_4b_fp8_scaled.safetensors", "clip_type": "flux3",
         "vae": "flux3-klein-vae.safetensors", "steps": 16, "cfg": 1.0, "sampler": "euler", "scheduler": "simple",
         "width": 1024, "height": 1024}
EIGHT_GB = TIERS[0][1]


class Files:
    def __init__(self):
        self.rows = {}

    def register(self, conversation, path, origin="generated", description=None):
        return self.rows.setdefault(str(path), {"id": str(path), "path": str(path), "description": description})

    def set_description(self, file_id, description):
        self.rows[file_id]["description"] = description


def _context(request: str, tmp_path: Path, photo_preset=None):
    comfyui = SimpleNamespace(image_model=dict(FLUX3), reference_model={}, photo_preset=photo_preset or {})
    services = SimpleNamespace(settings=SimpleNamespace(comfyui=comfyui, agent=SimpleNamespace()), files=Files())
    return SimpleNamespace(services=services, conversation_id="chat-1", restricted=False,
                           delegation=SimpleNamespace(request_text=request))


@pytest.fixture
def sent(monkeypatch, tmp_path):
    found = {}

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        found.setdefault("workflows", []).append(workflow)
        return [tmp_path / f"out{len(found['workflows'])}.png"]

    monkeypatch.setattr(generation, "run_comfy_workflow", run_comfy_workflow)
    monkeypatch.setattr(image_edit, "run_comfy_workflow", run_comfy_workflow)
    monkeypatch.setitem(photo_style._VRAM, "total", 8192)          # an 8 GB card, never nvidia-smi in a test
    monkeypatch.setattr(generation.self_identity, "speaker_name", lambda: "")
    return found


def _sampled(workflow):
    sampler = next(node["inputs"] for node in workflow.values() if node["class_type"] == "KSampler")
    latent = next((node["inputs"] for node in workflow.values() if node["class_type"].startswith("Empty")), {})
    text = next(node["inputs"]["text"] for node in workflow.values() if node["class_type"] == "CLIPTextEncode")
    return sampler, latent, text


def test_a_drawing_request_is_byte_identical(sent, tmp_path):
    context = _context("disegnami un gatto sul divano", tmp_path)
    result = asyncio.run(GenerateImageTool().run({"prompt": "a cat on a sofa, cartoon style", "seed": 5}, context))
    expected = build_text_to_image_workflow(FLUX3, "a cat on a sofa, cartoon style", seed=5)
    assert json.dumps(sent["workflows"][0], sort_keys=True) == json.dumps(expected, sort_keys=True)
    assert result.output == f"Image generated: {tmp_path / 'out1.png'}"
    assert context.services.files.rows == {}


def test_a_silent_request_with_a_plain_prompt_is_byte_identical(sent, tmp_path):
    context = _context("fammi un'immagine di un gatto", tmp_path)
    asyncio.run(GenerateImageTool().run({"prompt": "a cat on a sofa", "seed": 5}, context))
    expected = build_text_to_image_workflow(FLUX3, "a cat on a sofa", seed=5)
    assert json.dumps(sent["workflows"][0], sort_keys=True) == json.dumps(expected, sort_keys=True)


def test_a_photo_request_gets_the_photo_prompt_the_preset_and_its_record(sent, tmp_path):
    context = _context("fammi una foto di una donna al pianoforte", tmp_path)
    result = asyncio.run(GenerateImageTool().run({"prompt": "3D realistic portrait of a woman at a piano", "seed": 5},
                                                 context))
    sampler, latent, text = _sampled(sent["workflows"][0])
    assert sampler["steps"] == EIGHT_GB.steps and (latent["width"], latent["height"]) == (EIGHT_GB.width,
                                                                                         EIGHT_GB.height)
    assert "3D" not in text and "photograph" in text and "a woman at a piano" in text
    note = f"photo preset {EIGHT_GB.name}: {EIGHT_GB.steps} steps, {EIGHT_GB.width}x{EIGHT_GB.height}, model {FLUX3['unet']}"
    assert note in result.output
    assert context.services.files.rows[str(tmp_path / "out1.png")]["description"] == note


def test_a_size_asked_and_the_settings_override_are_kept(sent, tmp_path):
    context = _context("a realistic photo of a beach", tmp_path, photo_preset={"steps": 28})
    asyncio.run(GenerateImageTool().run({"prompt": "a beach at sunset", "width": 1024, "height": 576}, context))
    sampler, latent, _ = _sampled(sent["workflows"][0])
    assert sampler["steps"] == 28 and (latent["width"], latent["height"]) == (1024, 576)


def test_an_edit_photo_gets_the_preset_a_plain_edit_does_not(sent, tmp_path, monkeypatch):
    picture = tmp_path / "in.png"
    from PIL import Image
    Image.new("RGB", (64, 64), "white").save(picture)
    monkeypatch.setattr(image_edit, "random_seed", lambda: 3)
    plain = _context("rendi il cielo rosso", tmp_path)
    asyncio.run(EditImageTool().run({"path": str(picture), "prompt": "red sky"}, plain))
    expected = build_image_edit_workflow(FLUX3, "red sky", "placeholder", 0.55, None, seed=3)
    assert json.dumps(sent["workflows"][0], sort_keys=True) == json.dumps(expected, sort_keys=True)
    photo = _context("modifica la foto: cielo al tramonto", tmp_path)
    result = asyncio.run(EditImageTool().run({"path": str(picture), "prompt": "same photo, sunset sky"}, photo))
    sampler, _, text = _sampled(sent["workflows"][1])
    scale = next(node["inputs"] for node in sent["workflows"][1].values()
                 if node["class_type"] == "ImageScaleToTotalPixels")
    assert sampler["steps"] == EIGHT_GB.steps and scale["megapixels"] == round(EIGHT_GB.width * EIGHT_GB.height / 1e6, 2)
    assert text.startswith("same photo, sunset sky") and "lens" not in text and "photo preset" in result.output


@pytest.mark.parametrize(("given", "denoise"), [(0, 0.05), (None, 0.55), ("", 0.55), (0.3, 0.3), (7, 1.0)])
def test_an_edit_strength_of_zero_is_the_lightest_change_not_the_default(sent, tmp_path, given, denoise):
    picture = tmp_path / "in.png"
    from PIL import Image
    Image.new("RGB", (64, 64), "white").save(picture)
    arguments = {"path": str(picture), "prompt": "red sky"}
    if given is not None:
        arguments["strength"] = given
    asyncio.run(EditImageTool().run(arguments, _context("rendi il cielo rosso", tmp_path)))
    sampler, _, _ = _sampled(sent["workflows"][0])
    assert sampler["denoise"] == denoise


@pytest.mark.parametrize(("keep", "region", "composited"), [(False, [10, 10, 50, 50], False), (True, None, False),
                                                            (True, [10, 10, 50, 50], True)])
def test_edit_keep_unmasked_composites_only_an_area_edit_when_switched_on(sent, tmp_path, keep, region, composited):
    picture = tmp_path / "in.png"
    from PIL import Image
    Image.new("RGB", (64, 64), "white").save(picture)
    context = _context("rendi il cielo rosso", tmp_path)
    context.services.settings.comfyui.edit_keep_unmasked = keep
    arguments = {"path": str(picture), "prompt": "red sky", **({"region": region} if region else {})}
    asyncio.run(EditImageTool().run(arguments, context))
    classes = [node["class_type"] for node in sent["workflows"][0].values()]
    assert ("ImageCompositeMasked" in classes) is composited


def test_the_api_revises_a_photo_prompt_only(monkeypatch):
    monkeypatch.setitem(photo_style._VRAM, "total", 8192)
    services = SimpleNamespace(settings=SimpleNamespace(comfyui=SimpleNamespace(image_model=dict(FLUX3),
                                                                                photo_preset={})))
    assert asyncio.run(images.photo_of(services, "a watercolor of a lake", None, None)) is None
    assert asyncio.run(images.photo_of(services, "a photo of a lake, 3D render", None, None)) is None   # 3D asked
    found = asyncio.run(images.photo_of(services, "a photo of a lake at dawn", None, None))
    assert found is not None and found.prompt.startswith("a photo of a lake at dawn, ")
    assert found.steps == EIGHT_GB.steps and (found.width, found.height) == (EIGHT_GB.width, EIGHT_GB.height)

