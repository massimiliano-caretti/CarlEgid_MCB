"""
FLUX 3 Image Klein graphs (API format), following ComfyUI's own templates image_flux3_klein_distilled_t2i /
image_flux3_klein_distilled_image_edit: one model for text -> image, edits and up to ten reference images.

  is_flux3(config)        the section names a FLUX 3 model (clip_type flux3, or family flux3)
  unet_loader(config)     UnetLoaderGGUF for a .gguf file (ComfyUI-GGUF), else the core UNETLoader
  text_to_image(...)      prompt + zeroed negative, EmptyFlux2LatentImage, KSampler (16 steps, CFG 1, euler / simple)
  with_references(...)    the same, each reference VAE-encoded and attached to both conditionings (ReferenceLatent:
                          the same reference_latents key ReferenceMultiLatent sets)
  image_edit(...)         image -> image: the picture's latent sampled again with denoise = strength (optional mask)

No ModelSamplingAuraFlow (that is Z-Image's) and no Flux2Scheduler (FLUX.2's): FLUX 3's templates sample with KSampler.
"""

from __future__ import annotations

from typing import Any

FAMILY = "flux3"
DEFAULTS = {"steps": 16, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}


def is_flux3(config: dict[str, Any]) -> bool:
    return FAMILY in (str(config.get("family") or "").lower(), str(config.get("clip_type") or "").lower())


def unet_loader(config: dict[str, Any]) -> dict[str, Any]:
    name = str(config["unet"])
    if name.lower().endswith(".gguf"):
        return {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": name}}
    return {"class_type": "UNETLoader", "inputs": {"unet_name": name, "weight_dtype": "default"}}


def _loaders(config: dict[str, Any], prompt: str) -> dict[str, Any]:
    return {
        "1": unet_loader(config),
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": config["clip"], "type": FAMILY, "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": config["vae"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
    }


def _sampler(config: dict[str, Any], positive: list, negative: list, latent: list, seed: int,
             steps: int | None = None, denoise: float = 1.0) -> dict[str, Any]:
    return {"class_type": "KSampler", "inputs": {
        "model": ["1", 0], "positive": positive, "negative": negative, "latent_image": latent, "seed": seed,
        "steps": int(steps or config.get("steps") or DEFAULTS["steps"]),
        "cfg": float(config.get("cfg", DEFAULTS["cfg"])),
        "sampler_name": config.get("sampler") or DEFAULTS["sampler"],
        "scheduler": config.get("scheduler") or DEFAULTS["scheduler"], "denoise": denoise}}


def _finish(workflow: dict[str, Any], filename_prefix: str) -> dict[str, Any]:
    workflow["9"] = {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}}
    workflow["10"] = {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": filename_prefix}}
    return workflow


def text_to_image(config: dict[str, Any], prompt: str, width: int, height: int, seed: int, steps: int | None,
                  filename_prefix: str) -> dict[str, Any]:
    workflow = _loaders(config, prompt)
    workflow["7"] = {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height,
                                                                       "batch_size": 1}}
    workflow["8"] = _sampler(config, ["4", 0], ["5", 0], ["7", 0], seed, steps)
    return _finish(workflow, filename_prefix)


def with_references(config: dict[str, Any], prompt: str, uploads: tuple[str, ...], width: int, height: int,
                    seed: int, filename_prefix: str) -> dict[str, Any]:
    """uploads: the LoadImage node ids, in order (their files are uploaded by run_comfy_workflow)."""
    workflow = _loaders(config, prompt)
    positive, negative = ["4", 0], ["5", 0]
    for load in uploads:
        scale, encode, pos, neg = (f"{load}{suffix}" for suffix in ("1", "2", "3", "4"))
        workflow[load] = {"class_type": "LoadImage", "inputs": {"image": ""}}
        workflow[scale] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
            "image": [load, 0], "upscale_method": "lanczos",
            "megapixels": float(config.get("reference_megapixels", 1.0)), "resolution_steps": 1}}
        workflow[encode] = {"class_type": "VAEEncode", "inputs": {"pixels": [scale, 0], "vae": ["3", 0]}}
        workflow[pos] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": positive, "latent": [encode, 0]}}
        workflow[neg] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": negative, "latent": [encode, 0]}}
        positive, negative = [pos, 0], [neg, 0]
    workflow["7"] = {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height,
                                                                       "batch_size": 1}}
    workflow["8"] = _sampler(config, positive, negative, ["7", 0], seed)
    return _finish(workflow, filename_prefix)


def image_edit(config: dict[str, Any], prompt: str, image_name: str, strength: float, mask_name: str | None,
               megapixels: float, seed: int, filename_prefix: str) -> dict[str, Any]:
    workflow = _loaders(config, prompt)
    workflow["11"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
    workflow["12"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
        "image": ["11", 0], "upscale_method": "lanczos", "megapixels": megapixels, "resolution_steps": 16}}
    workflow["13"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["12", 0], "vae": ["3", 0]}}
    latent = ["13", 0]
    if mask_name:
        workflow["14"] = {"class_type": "LoadImageMask", "inputs": {"image": mask_name, "channel": "red"}}
        workflow["15"] = {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["13", 0], "mask": ["14", 0]}}
        latent = ["15", 0]
    workflow["8"] = _sampler(config, ["4", 0], ["5", 0], latent, seed, denoise=max(0.05, min(float(strength), 1.0)))
    return _finish(workflow, filename_prefix)
