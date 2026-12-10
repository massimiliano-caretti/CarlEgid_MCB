"""
FEAT-15: the plan of an image or video run (pure: facts in, plan out): a LoRA on the attention of the denoiser, for a
style or a recurring subject, from captioned images or clips (image_data.py). The trained adapter is used in ComfyUI
(a LoRA loader) or through diffusers.

  sd, sdxl     a Stable Diffusion 1.x / 2.x or SDXL UNet (epsilon or v-prediction; scripts/training/image_worker.py)
  flux, sd3    the transformer of FLUX.1 or SD3 / 3.5, flow matching (scripts/training/image_flow.py); off until its
               GPU run (mlresearch.training_image_transformer, the `allowed` families)
  wan          the 3D transformer of Wan 2.1 text-to-video on short square clips (4k + 1 frames), flow matching; off
               until its GPU run (mlresearch.training_video)

What keeps it within one consumer GPU: the images (clips) are encoded to latents and the captions to text embeddings
ONCE, before training (the VAE and the text encoders then leave the GPU; a T5 encoder larger than the budget encodes
on the CPU, slowly, once), so only the denoiser trains there, its weights in 16 bits and frozen (4-bit NF4 for a
transformer that does not fit, with bitsandbytes on NVIDIA: QLoRA), gradient checkpointing on, the adapter and its
Adam moments in fp32. The resolution is the model's own when it fits, else the largest lower one that does; a video
run also lowers its frames (FRAMES) before its resolution goes under VIDEO_MIN_SIDE.

Memory: the denoiser's bytes per parameter + the adapter's 16 (weights, gradients, two Adam moments in fp32) + the
checkpointed activations (ACT_MB per 64 x 64 latent and image for a UNet; TOKEN_ACT_MB per latent token, 2 x 2
patches, for a transformer) + mlresearch.overhead_mb; every number is a labelled estimate until a run on this machine
measures it. The steps: about STEPS_PER_IMAGE per image or clip (DreamBooth-style), within MIN / MAX_STEPS, unless the
epochs are given.
"""

from __future__ import annotations

import math
from typing import Any

from engine.domains.science.mlresearch.training.kinds.embedding_plan import TORCH_DEVICE, best_gpu, install_commands

MB = 1024 * 1024
REQUIRED = ("torch", "diffusers", "transformers", "peft", "safetensors")
OPTIONAL = ("bitsandbytes",)            # NF4 weights of a transformer that does not fit in 16 bits (NVIDIA only)
RESOLUTIONS = (1024, 768, 640, 512, 384, 256)
VIDEO_RESOLUTIONS = (480, 416, 384, 320, 256)
FRAMES = (49, 33, 17)                   # 4k + 1: the causal video VAE keeps the first frame, then 1 latent per 4
VIDEO_MIN_SIDE = 320
BATCHES = (4, 2, 1)
STEPS_PER_IMAGE, MIN_STEPS, MAX_STEPS = 100, 300, 2000
LEARNING_RATE = 1e-4
USABLE_SHARE = 0.90
ACT_MB = {"sd": 1200, "sdxl": 375}      # MB per 64 x 64 latent and image, checkpointed (estimates)
TOKEN_ACT_MB = {"flux": 0.45, "sd3": 0.20, "wan": 0.12}     # MB per latent token, checkpointed (estimates)
ADAPTER_PARAMS = {"sd": 0.2e6, "sdxl": 1.45e6, "flux": 1.17e6, "sd3": 0.3e6, "wan": 0.74e6}   # per unit of rank
CACHE_MB_PER_IMAGE = {"sd": 0.6, "sdxl": 1.3, "flux": 4.5, "sd3": 3.2, "wan": 5.0}   # latent + text kept in RAM
DEFAULT_RANK = 16
NF4_BYTES = 0.56                        # 4 bits + the block scales
SWITCH = {"flux": "mlresearch.training_image_transformer", "sd3": "mlresearch.training_image_transformer",
          "wan": "mlresearch.training_video"}
BASE_FAMILIES = ("sd", "sdxl")


def allowed_families(ml: Any) -> tuple[str, ...]:
    """The families an image run may train: SD / SDXL, plus Flux / SD3 and Wan when their switches are on."""
    extra = (("flux", "sd3") if getattr(ml, "training_image_transformer", False) else ()) + \
        (("wan",) if getattr(ml, "training_video", False) else ())
    return BASE_FAMILIES + extra


def adapter_params(model: dict, rank: int) -> float:
    return ADAPTER_PARAMS[model["family"]] * rank


def tokens(model: dict, resolution: int, frames: int = 1) -> float:
    """A transformer's latent tokens per example (2 x 2 patches of the latent; a clip: one latent frame per 4)."""
    side = resolution / int(model.get("latent_scale") or 8) / 2
    latent_frames = (frames - 1) // int(model.get("temporal_scale") or 4) + 1 if frames > 1 else 1
    return side * side * latent_frames


def need_mb(model: dict, resolution: int, batch: int, rank: int, overhead_mb: float, *, frames: int = 1,
            quantize: str = "") -> int:
    params = float(model.get("params_m") or 860) * 1e6
    family = model["family"]
    if family in ACT_MB:
        latent = (resolution / int(model.get("latent_scale") or 8)) ** 2
        activations_mb = ACT_MB[family] * latent / 4096 * batch
    else:
        activations_mb = TOKEN_ACT_MB[family] * tokens(model, resolution, frames) * batch
    weights = params * (NF4_BYTES if quantize == "nf4" else 2)
    return math.ceil((weights + adapter_params(model, rank) * 16) / MB + activations_mb + overhead_mb)


def _choice(model: dict, budget: int, rank: int, overhead_mb: float, quantize: str) -> tuple | None:
    """(resolution, batch, frames, need) that fits, the model's own resolution first."""
    native = int(model.get("resolution") or 512)
    if model.get("media") == "video":
        sides = [native, *[size for size in VIDEO_RESOLUTIONS if size < native]]
        for side in sides:
            for frames in FRAMES:
                if side < VIDEO_MIN_SIDE and frames != FRAMES[-1]:
                    continue                                         # the frames go down before the side does
                need = need_mb(model, side, 1, rank, overhead_mb, frames=frames, quantize=quantize)
                if need <= budget:
                    return side, 1, frames, need
        return None
    for resolution in [native, *[size for size in RESOLUTIONS if size < native]]:
        for batch in BATCHES:
            need = need_mb(model, resolution, batch, rank, overhead_mb, quantize=quantize)
            if need <= budget:
                return resolution, batch, 1, need
    return None


def plan(model: dict, data: dict, hardware: dict, python: str | None, packages: dict, *, epochs: int = 0,
         rank: int = DEFAULT_RANK, seed: int = 42, keep_checkpoints: int = 2, overhead_mb: float = 900.0,
         learning_rate: float | None = None, allowed: tuple[str, ...] = BASE_FAMILIES) -> dict:
    family = model.get("family")
    video = model.get("media") == "video"
    result: dict[str, Any] = {
        "kind": "image", "ok": False, "reason": "", "method": "lora", "family": family, "device": "cpu",
        "dtype": "fp32", "resolution": 0, "batch_size": 0, "grad_accum": 1, "epochs": epochs, "lora_rank": rank,
        "lora_alpha": rank, "learning_rate": learning_rate or LEARNING_RATE, "seed": seed, "estimated_mb": 0,
        "estimated_disk_mb": 0, "budget_mb": 0, "total_steps": 0, "prediction": model.get("prediction", "epsilon"),
        "denoiser": model.get("denoiser", "unet"), "media": model.get("media", "image"), "frames": 1,
        "quantize": "", "text_device": "", "install": [], "notes": []}
    if model.get("denoiser") == "transformer":
        result.update(text_tokens=int(model.get("text_tokens") or 256), guidance=bool(model.get("guidance")),
                      shift=float(model.get("shift") or 1.0), dynamic_shift=bool(model.get("dynamic_shift")))
    if family not in allowed:
        result["reason"] = (f"{family} training is off until its GPU run ({SWITCH.get(family, 'not trained here')}"
                            "; see docs/OFF_FEATURES.md)")
        return result
    if data.get("problems"):
        result["reason"] = "the examples: " + "; ".join(data["problems"])
        return result
    images = int(data.get("images") or 0)
    if images < 1:
        result["reason"] = f"no captioned {'clip' if video else 'image'} to learn from"
        return result
    gpu = best_gpu(hardware)
    if gpu is None:
        result["reason"] = f"{'video' if video else 'image'} training needs a GPU (CUDA, ROCm, XPU or MPS): on the " \
                           "CPU it takes days"
        return result
    budget = int(float(gpu["free_mb"]) * USABLE_SHARE)
    accelerator = hardware["accelerator"]
    result.update(budget_mb=budget, device=TORCH_DEVICE.get(accelerator, "cuda"),
                  dtype="bf16" if gpu.get("bf16") or (gpu.get("compute_capability") or 0) >= 8.0 else "fp16")
    choice = _choice(model, budget, rank, overhead_mb, "")
    if choice is None and model.get("denoiser") == "transformer" and accelerator == "cuda":
        choice = _choice(model, budget, rank, overhead_mb, "nf4")               # QLoRA of the transformer
        result["quantize"] = "nf4" if choice else ""
    if choice is None:
        smallest = need_mb(model, min(VIDEO_RESOLUTIONS if video else RESOLUTIONS), 1, rank, overhead_mb,
                           frames=FRAMES[-1] if video else 1,
                           quantize="nf4" if model.get("denoiser") == "transformer" else "")
        result["reason"] = (f"not enough VRAM: even the smallest size with a batch of 1 needs about {smallest} MB, "
                            f"{budget} MB usable on {gpu.get('name', 'the GPU')}")
        return result
    resolution, batch, frames, need = choice
    missing = [name for name in REQUIRED if not packages.get(name)]
    if result["quantize"] and not packages.get("bitsandbytes"):
        missing.append("bitsandbytes")
    result["install"] = install_commands(python, missing)
    if python is None:
        result["reason"] = "no Python environment with PyTorch found (mlresearch.python)"
    elif missing:
        result["reason"] = f"missing in {python}: {', '.join(missing)}"
    per_epoch = math.ceil(images / batch)
    if epochs <= 0:
        target = min(MAX_STEPS, max(MIN_STEPS, images * STEPS_PER_IMAGE // batch))
        epochs = max(1, math.ceil(target / per_epoch))
    adapter_mb = adapter_params(model, rank) * 4 / MB                     # fp32
    cache_mb = images * CACHE_MB_PER_IMAGE[family] * (max(1, frames // 16) if video else 1)
    text_mb = float(model.get("text_mb") or 0)
    if model.get("denoiser") == "transformer":
        result["text_device"] = "gpu" if text_mb + overhead_mb <= budget else "cpu"     # its files: 16 bits
    result.update(ok=not result["reason"], resolution=resolution, batch_size=batch, epochs=epochs, frames=frames,
                  total_steps=per_epoch * epochs, estimated_mb=need,
                  estimated_disk_mb=math.ceil(keep_checkpoints * adapter_mb * 3 + adapter_mb * 2 + 50))
    result["notes"] = _notes(model, data, images, resolution, frames, cache_mb, result)
    return result


def _notes(model: dict, data: dict, images: int, resolution: int, frames: int, cache_mb: float, result: dict) -> list:
    native, family, video = int(model.get("resolution") or 512), model["family"], model.get("media") == "video"
    what = "clips" if video else "images"
    denoiser = "transformer" if model.get("denoiser") == "transformer" else "UNet"
    notes = [f"the {images} {what} and their captions are encoded once ({cache_mb:.0f} MB in RAM), then only the "
             f"{denoiser} stays on the GPU"]
    if resolution < native:
        notes.append(f"{resolution} px instead of the model's {native} px (the memory)")
    if video:
        notes.append(f"square clips of {frames} frames at {resolution} px (the model's own: {model.get('frames')} "
                     "frames at 480p); every clip is cut to its first frames")
    if result.get("quantize") == "nf4":
        notes.append("the transformer in 4 bits (NF4, bitsandbytes): it does not fit in 16 bits; the adapter is "
                     "trained on the quantised weights (QLoRA) and used on the 16-bit model")
    if result.get("text_device") == "cpu":
        notes.append(f"the text encoders ({model.get('text_mb', 0):.0f} MB) encode the captions on the CPU: slow, "
                     "once per run")
    if images < 5:
        notes.append(f"only {images} example(s): the adapter learns them closely (5-30 varied {what} of a subject or "
                     "a style work best)")
    if data.get("captions") == 1 and images > 1:
        notes.append("one caption for every example: a subject or a style named by a rare word (e.g. 'sks') works best")
    if family == "sdxl" and resolution == native:
        notes.append("SDXL at 1024 px: the closest fit on 8 GB; a checkpoint every few hundred steps")
    return notes


__all__ = ["LEARNING_RATE", "OPTIONAL", "REQUIRED", "allowed_families", "need_mb", "plan", "tokens"]
