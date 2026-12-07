"""
FLUX 3 Image Klein graphs (flux3.py): chosen by clip_type / family flux3; a .gguf model through UnetLoaderGGUF; the
templates' KSampler (16 steps, CFG 1, euler / simple) with a zeroed negative; references joined by ReferenceLatent;
image edits with denoise = strength. The Z-Image and FLUX.2 graphs stay as they were.
"""

from __future__ import annotations

from engine.integrations.comfyui import flux3, workflows
from engine.integrations.comfyui.workflows import (
    REFERENCE_UPLOAD_NODES,
    build_image_edit_workflow,
    build_reference_image_workflow,
    build_text_to_image_workflow,
)

FLUX3 = {"unet": "flux-3-image-klein-Q8_0.gguf", "clip": "qwen3vl_4b_fp8_scaled.safetensors", "clip_type": "flux3",
         "vae": "flux3-klein-vae.safetensors", "steps": 16, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}
ZIMAGE = {"unet": "z_image_turbo_bf16.safetensors", "clip": "qwen_3_4b_fp8_mixed.safetensors", "clip_type": "lumina2",
          "vae": "ae.safetensors", "steps": 8, "sampler": "res_multistep", "shift": 3.0}
FLUX2 = {"unet": "flux-2-klein-4b-fp8.safetensors", "clip": "qwen_3_4b_fp8_mixed.safetensors", "clip_type": "flux2",
         "vae": "flux2-vae.safetensors", "steps": 4}


def _classes(workflow: dict) -> list[str]:
    return [node["class_type"] for node in workflow.values()]


def _links_resolve(workflow: dict) -> bool:
    """Every [node, output] input names a node of the graph."""
    return all(value[0] in workflow for node in workflow.values() for value in node["inputs"].values()
               if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str))


def _sampler(workflow: dict) -> dict:
    return next(node["inputs"] for node in workflow.values() if node["class_type"] == "KSampler")


def test_flux3_is_named_by_its_encoder_type_or_its_family():
    assert flux3.is_flux3(FLUX3) and flux3.is_flux3({"family": "FLUX3", "clip_type": "x"})
    assert not flux3.is_flux3(ZIMAGE) and not flux3.is_flux3(FLUX2) and not flux3.is_flux3({})
    assert workflows.FLUX3 == flux3.FAMILY             # the workflows' pre-check before flux3.py is imported
    assert workflows._flux3(FLUX3) is flux3 and workflows._flux3({"family": "xflux3"}) is None
    assert workflows._flux3(ZIMAGE) is None and workflows._flux3(FLUX2) is None


def test_a_gguf_model_loads_through_the_gguf_node_and_a_safetensors_one_through_the_core_node():
    assert flux3.unet_loader(FLUX3) == {"class_type": "UnetLoaderGGUF",
                                        "inputs": {"unet_name": "flux-3-image-klein-Q8_0.gguf"}}
    assert flux3.unet_loader({**FLUX3, "unet": "flux3-image-klein-int8-convrot.safetensors"})["class_type"] == \
        "UNETLoader"


def test_text_to_image_follows_the_distilled_template():
    workflow = build_text_to_image_workflow(FLUX3, "a red fox in snow", width=1000, height=760, seed=7)
    classes = _classes(workflow)
    assert "UnetLoaderGGUF" in classes and "EmptyFlux2LatentImage" in classes and "ConditioningZeroOut" in classes
    assert "ModelSamplingAuraFlow" not in classes and "Flux2Scheduler" not in classes
    clip = next(node["inputs"] for node in workflow.values() if node["class_type"] == "CLIPLoader")
    assert clip["type"] == "flux3" and clip["clip_name"] == FLUX3["clip"]
    sampler = _sampler(workflow)
    assert (sampler["steps"], sampler["cfg"], sampler["sampler_name"], sampler["scheduler"], sampler["seed"],
            sampler["denoise"]) == (16, 1.0, "euler", "simple", 7, 1.0)
    latent = next(node["inputs"] for node in workflow.values() if node["class_type"] == "EmptyFlux2LatentImage")
    assert (latent["width"], latent["height"]) == (992, 768)             # rounded to 16 as before
    assert _links_resolve(workflow)


def test_the_template_defaults_apply_when_the_section_leaves_sampling_out():
    bare = {key: FLUX3[key] for key in ("unet", "clip", "clip_type", "vae")}
    sampler = _sampler(build_text_to_image_workflow(bare, "x", seed=1))
    assert (sampler["steps"], sampler["cfg"], sampler["sampler_name"], sampler["scheduler"]) == \
        (16, 1.0, "euler", "simple")


def test_references_are_joined_to_both_conditionings_in_order():
    workflow = build_reference_image_workflow({**FLUX3, "reference_megapixels": 1.0}, "her in a garden", 2, seed=3)
    loads = [key for key, node in workflow.items() if node["class_type"] == "LoadImage"]
    assert loads == list(REFERENCE_UPLOAD_NODES[:2])
    assert _classes(workflow).count("ReferenceLatent") == 4
    sampler = _sampler(workflow)
    assert sampler["positive"] == ["213", 0] and sampler["negative"] == ["214", 0]
    assert workflow["213"]["inputs"]["conditioning"] == ["203", 0]
    assert "Flux2Scheduler" not in _classes(workflow) and _links_resolve(workflow)


def test_an_edit_samples_the_pictures_latent_again_with_the_strength_and_the_mask():
    workflow = build_image_edit_workflow(FLUX3, "make it night", "in.png", strength=0.4, mask_name="m.png", seed=5)
    sampler = _sampler(workflow)
    assert sampler["denoise"] == 0.4 and sampler["latent_image"] == ["15", 0]
    assert workflow["11"]["inputs"]["image"] == "in.png" and workflow["14"]["inputs"]["image"] == "m.png"
    assert "ModelSamplingAuraFlow" not in _classes(workflow) and _links_resolve(workflow)
    assert _sampler(build_image_edit_workflow(FLUX3, "x", "in.png", strength=7, seed=1))["denoise"] == 1.0


def test_the_z_image_and_flux2_graphs_are_unchanged():
    zimage = build_text_to_image_workflow(ZIMAGE, "x", seed=1)
    assert zimage["1"]["class_type"] == "UNETLoader" and zimage["4"]["class_type"] == "ModelSamplingAuraFlow"
    assert zimage["7"]["class_type"] == "EmptySD3LatentImage" and _sampler(zimage)["steps"] == 8
    edit = build_image_edit_workflow(ZIMAGE, "x", "in.png", seed=1)
    assert edit["4"]["class_type"] == "ModelSamplingAuraFlow"
    flux2 = build_reference_image_workflow(FLUX2, "x", 1, seed=1)
    assert {"Flux2Scheduler", "CFGGuider", "SamplerCustomAdvanced"} <= set(_classes(flux2))
    assert "KSampler" not in _classes(flux2)


def test_keep_unmasked_pastes_the_picture_back_outside_the_area_only_when_asked():
    for config in (ZIMAGE, FLUX3):
        plain = build_image_edit_workflow(config, "x", "in.png", mask_name="m.png", seed=1)
        assert "ImageCompositeMasked" not in _classes(plain) and plain["10"]["inputs"]["images"] == ["9", 0]
        kept = build_image_edit_workflow(config, "x", "in.png", mask_name="m.png", seed=1, keep_unmasked=True)
        composite = kept["16"]["inputs"]
        assert kept["10"]["inputs"]["images"] == ["16", 0] and _links_resolve(kept)
        assert composite["destination"] == ["12", 0] and composite["source"] == ["9", 0]
        assert composite["mask"] == ["14", 0] and composite["resize_source"] is False
        # no area: nothing to keep, the graph is the plain one
        whole = build_image_edit_workflow(config, "x", "in.png", seed=1, keep_unmasked=True)
        assert whole == build_image_edit_workflow(config, "x", "in.png", seed=1)


def test_the_shipped_settings_keep_the_unmasked_area():
    from engine.core.settings.config_files import DEFAULT_CONFIG_PATH, load_raw_config
    from engine.core.settings.integrations import ComfyUISettings
    assert load_raw_config(DEFAULT_CONFIG_PATH)["comfyui"]["edit_keep_unmasked"] is True
    assert ComfyUISettings().edit_keep_unmasked is True
