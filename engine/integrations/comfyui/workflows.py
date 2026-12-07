"""
ComfyUI node graphs (API format) used by the generation agents.

  - build_text_to_image_workflow  Z-Image Turbo, or FLUX 3 Image Klein (flux3.py) (text -> image)
  - build_video_workflow          Wan 2.2 TI2V 5B GGUF (text/image -> video)
  - build_music_workflow          ACE-Step v1 / 1.5 turbo (style + lyrics -> song), see music.py

Model file names and sampling parameters come from
settings.yaml (sections comfyui.image_model / video_model / music_model).
"""

from __future__ import annotations

import random
from typing import Any

from engine.integrations.comfyui.music import (
    ACE_STEP_15,
    build_ace_step_15_workflow,
    build_ace_step_v1_workflow,
    music_family,
)

MAX_SEED = 2 ** 32 - 1


def random_seed() -> int:
    return random.randint(0, MAX_SEED)


FLUX3 = "flux3"        # flux3.FAMILY: its graphs are imported only for a section that names it (nothing at start)


def _flux3(config: dict[str, Any]):
    """The FLUX 3 graphs (flux3.py) when the section names a FLUX 3 model (flux3.is_flux3), else None."""
    named = f"{config.get('family') or ''} {config.get('clip_type') or ''}".lower()
    if FLUX3 not in named:
        return None
    from engine.integrations.comfyui import flux3

    return flux3 if flux3.is_flux3(config) else None


def _round_to(value: int, multiple: int) -> int:
    return max(multiple, int(round(value / multiple)) * multiple)


# Longest video of one generation (frames; Wan 2.2 at 24 fps: ~10 s). The model chooses length_frames: without a
# cap a huge value holds the GPU until it runs out of memory. Overridable with video_model.max_length.
MAX_VIDEO_FRAMES = 241


def video_length(config: dict[str, Any], length: Any) -> int:
    """Frames of a video generation: 4k+1 (what Wan expects), between 1 and the cap; bad values -> the default."""
    default = int(config.get("length", 49) or 49)
    try:
        frames = int(length) if length not in (None, "") else default
    except (TypeError, ValueError):
        frames = default
    try:
        cap = int(config.get("max_length") or MAX_VIDEO_FRAMES)
    except (TypeError, ValueError):
        cap = MAX_VIDEO_FRAMES
    frames = min(max(1, frames), max(1, cap))
    return max(1, (frames - 1) // 4 * 4 + 1)


# ---------------------------------------------------------------------------
# Text -> image (Z-Image Turbo)
# ---------------------------------------------------------------------------

def build_text_to_image_workflow(
    config: dict[str, Any],
    prompt: str,
    negative_prompt: str = "",
    width: int | None = None,
    height: int | None = None,
    seed: int | None = None,
    steps: int | None = None,
    filename_prefix: str = "chatbot_llm/image",
) -> dict[str, Any]:
    width = _round_to(width or config.get("width", 1024), 16)
    height = _round_to(height or config.get("height", 1024), 16)
    if (flux3 := _flux3(config)) is not None:
        return flux3.text_to_image(config, prompt, width, height, seed if seed is not None else random_seed(), steps,
                                   filename_prefix)
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": config["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": config["clip"], "type": config.get("clip_type", "lumina2")}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": config["vae"]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": config.get("shift", 3.0)}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_prompt}},
        "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "8": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
                "seed": seed if seed is not None else random_seed(),
                "steps": steps or config.get("steps", 8),
                "cfg": config.get("cfg", 1.0),
                "sampler_name": config.get("sampler", "res_multistep"),
                "scheduler": config.get("scheduler", "simple"),
                "denoise": 1.0,
            },
        },
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": filename_prefix}},
    }


# ---------------------------------------------------------------------------
# Text + reference images -> image (FLUX.2 [klein] 4B: a person or object of the references kept in a new picture)
# ---------------------------------------------------------------------------

REFERENCE_UPLOAD_NODES = ("20", "21", "22")      # LoadImage nodes of the references, in order (run_comfy_workflow)


def build_reference_image_workflow(
    config: dict[str, Any],
    prompt: str,
    references: int,
    width: int | None = None,
    height: int | None = None,
    seed: int | None = None,
    filename_prefix: str = "chatbot_llm/image",
) -> dict[str, Any]:
    """
    ComfyUI's FLUX.2 [klein] edit graph (the official template's nodes): each reference image, scaled to
    reference_megapixels, is VAE-encoded and joined to the positive and to the zeroed negative conditioning
    (ReferenceLatent), and a NEW picture of width x height is sampled (Flux2Scheduler, CFGGuider, distilled 4 steps).
    The LoadImage nodes REFERENCE_UPLOAD_NODES[:references] get the uploaded files.
    """
    width = _round_to(width or config.get("width", 1024), 16)
    height = _round_to(height or config.get("height", 1024), 16)
    if (flux3 := _flux3(config)) is not None:
        return flux3.with_references(config, prompt, REFERENCE_UPLOAD_NODES[:max(1, references)], width, height,
                                     seed if seed is not None else random_seed(), filename_prefix)
    workflow: dict[str, Any] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": config["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": config["clip"], "type": config.get("clip_type", "flux2"),
                                                     "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": config["vae"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
    }
    positive, negative = ["4", 0], ["5", 0]
    for index, load in enumerate(REFERENCE_UPLOAD_NODES[:max(1, references)]):
        scale, encode, pos, neg = (f"{load}{suffix}" for suffix in ("1", "2", "3", "4"))
        workflow[load] = {"class_type": "LoadImage", "inputs": {"image": ""}}
        workflow[scale] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
            "image": [load, 0], "upscale_method": "nearest-exact",
            "megapixels": float(config.get("reference_megapixels", 1.0)), "resolution_steps": 1}}
        workflow[encode] = {"class_type": "VAEEncode", "inputs": {"pixels": [scale, 0], "vae": ["3", 0]}}
        workflow[pos] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": positive, "latent": [encode, 0]}}
        workflow[neg] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": negative, "latent": [encode, 0]}}
        positive, negative = [pos, 0], [neg, 0]
    workflow.update({
        "6": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "7": {"class_type": "Flux2Scheduler", "inputs": {"steps": int(config.get("steps", 4)), "width": width,
                                                          "height": height}},
        "8": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": config.get("sampler", "euler")}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed if seed is not None else random_seed()}},
        "10": {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": positive, "negative": negative,
                                                      "cfg": float(config.get("cfg", 1.0))}},
        "11": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["9", 0], "guider": ["10", 0],
                                                                  "sampler": ["8", 0], "sigmas": ["7", 0],
                                                                  "latent_image": ["6", 0]}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": filename_prefix}},
    })
    return workflow


# ---------------------------------------------------------------------------
# Text/image -> video (Wan 2.2 TI2V 5B, GGUF)
# ---------------------------------------------------------------------------

def build_video_workflow(
    config: dict[str, Any],
    prompt: str,
    negative_prompt: str = "",
    start_image_name: str | None = None,
    width: int | None = None,
    height: int | None = None,
    length: int | None = None,
    seed: int | None = None,
    filename_prefix: str = "chatbot_llm/video",
) -> dict[str, Any]:
    """`start_image_name` is the name of an image already uploaded to ComfyUI (input/)."""
    width = _round_to(width or config.get("width", 832), 32)
    height = _round_to(height or config.get("height", 480), 32)
    length = video_length(config, length)
    workflow: dict[str, Any] = {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": config["unet_gguf"]}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": config["clip"], "type": config.get("clip_type", "wan")}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": config["vae"]}},
        "4": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": config.get("shift", 8.0)}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_prompt}},
        "7": {
            "class_type": "Wan22ImageToVideoLatent",
            "inputs": {"vae": ["3", 0], "width": width, "height": height, "length": length, "batch_size": 1},
        },
        "8": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
                "seed": seed if seed is not None else random_seed(),
                "steps": config.get("steps", 20),
                "cfg": config.get("cfg", 5.0),
                "sampler_name": config.get("sampler", "uni_pc"),
                "scheduler": config.get("scheduler", "simple"),
                "denoise": 1.0,
            },
        },
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {
            "class_type": "SaveAnimatedWEBP",
            "inputs": {
                "images": ["9", 0], "filename_prefix": filename_prefix, "fps": float(config.get("fps", 24)),
                "lossless": False, "quality": 90, "method": "default",
            },
        },
    }
    if start_image_name:
        workflow["11"] = {"class_type": "LoadImage", "inputs": {"image": start_image_name}}
        workflow["7"]["inputs"]["start_image"] = ["11", 0]
    return workflow


# ---------------------------------------------------------------------------
# Editing an existing image (Z-Image img2img, with an optional area)
# ---------------------------------------------------------------------------

def build_image_edit_workflow(
    config: dict[str, Any],
    prompt: str,
    image_name: str,
    strength: float = 0.6,
    mask_name: str | None = None,
    megapixels: float = 1.0,
    seed: int | None = None,
    filename_prefix: str = "chatbot_llm/edit",
    keep_unmasked: bool = False,
) -> dict[str, Any]:
    """
    `image_name` (and `mask_name`) are names of images already uploaded to ComfyUI.
    strength = how much to change (0.2 light retouch ... 0.9 almost a new image).
    With the mask (white = to be edited) only that area changes. keep_unmasked (comfyui.edit_keep_unmasked): the
    picture's own pixels are pasted back outside the mask, so the untouched area skips the VAE round trip.
    """
    if (flux3 := _flux3(config)) is not None:
        workflow = flux3.image_edit(config, prompt, image_name, strength, mask_name, megapixels,
                                    seed if seed is not None else random_seed(), filename_prefix)
        return _keep_unmasked(workflow) if mask_name and keep_unmasked else workflow
    workflow: dict[str, Any] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": config["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": config["clip"], "type": config.get("clip_type", "lumina2")}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": config["vae"]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": config.get("shift", 3.0)}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": ""}},
        "11": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "12": {"class_type": "ImageScaleToTotalPixels",
               "inputs": {"image": ["11", 0], "upscale_method": "lanczos", "megapixels": megapixels, "resolution_steps": 16}},
        "13": {"class_type": "VAEEncode", "inputs": {"pixels": ["12", 0], "vae": ["3", 0]}},
        "8": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["13", 0],
                "seed": seed if seed is not None else random_seed(),
                "steps": config.get("steps", 8), "cfg": config.get("cfg", 1.0),
                "sampler_name": config.get("sampler", "res_multistep"), "scheduler": config.get("scheduler", "simple"),
                "denoise": max(0.05, min(float(strength), 1.0)),
            },
        },
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": filename_prefix}},
    }
    if mask_name:
        workflow["14"] = {"class_type": "LoadImageMask", "inputs": {"image": mask_name, "channel": "red"}}
        workflow["15"] = {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["13", 0], "mask": ["14", 0]}}
        workflow["8"]["inputs"]["latent_image"] = ["15", 0]
        if keep_unmasked:
            return _keep_unmasked(workflow)
    return workflow


def _keep_unmasked(workflow: dict[str, Any]) -> dict[str, Any]:
    """The decoded edit over the scaled picture through the feathered mask: outside it, the picture's own pixels."""
    workflow["16"] = {"class_type": "ImageCompositeMasked", "inputs": {
        "destination": ["12", 0], "source": workflow["10"]["inputs"]["images"], "x": 0, "y": 0,
        "resize_source": False, "mask": ["14", 0]}}
    workflow["10"]["inputs"]["images"] = ["16", 0]
    return workflow


# ---------------------------------------------------------------------------
# High-resolution upscaling (Real-ESRGAN)
# ---------------------------------------------------------------------------

def build_upscale_workflow(image_name: str, model_name: str = "RealESRGAN_x4plus.pth",
                           filename_prefix: str = "chatbot_llm/upscale") -> dict[str, Any]:
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": model_name}},
        "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "SaveImage", "inputs": {"images": ["3", 0], "filename_prefix": filename_prefix}},
    }


# ---------------------------------------------------------------------------
# Music (ACE-Step v1 3.5B, the default, or ACE-Step 1.5 turbo): style/instruments + lyrics (in Italian too)
# ---------------------------------------------------------------------------

def build_music_workflow(
    config: dict[str, Any],
    tags: str,
    lyrics: str,
    seconds: float,
    seed: int | None = None,
    filename_prefix: str = "chatbot_llm/music",
    language: str | None = None,
) -> dict[str, Any]:
    """
    tags: genre, instruments, mood, voice (e.g. "italian pop, acoustic guitar, female voice, upbeat").
    lyrics: text with sections [verse] [chorus]..., or "[instrumental]" for a track without vocals.
    language: language of the lyrics (ACE-Step 1.5 only; None = music_model.ace_step_15.language).
    The ACE-Step family follows music_model.checkpoint (see engine/integrations/comfyui/music.py).
    """
    seed = seed if seed is not None else random_seed()
    if music_family(config) == ACE_STEP_15:
        return build_ace_step_15_workflow(config, tags, lyrics, seconds, seed, filename_prefix, language)
    return build_ace_step_v1_workflow(config, tags, lyrics, seconds, seed, filename_prefix)
