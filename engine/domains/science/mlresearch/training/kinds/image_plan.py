"""
FEAT-15: the plan of an image run (pure: facts in, plan out): a LoRA on the attention of a Stable Diffusion 1.x / 2.x
or SDXL UNet, for a style or a recurring subject, from captioned images (image_data.py). The trained adapter is used
in ComfyUI (a LoRA loader; the kohya-format file) or through diffusers.

What keeps it within one consumer GPU: the images are encoded to latents and the captions to text embeddings ONCE,
before training (the VAE and the text encoders then leave the GPU), so only the UNet trains there, its weights in
16 bits and frozen, gradient checkpointing on, the adapter and its Adam moments in fp32. The resolution is the
model's own (512 for SD 1.5, 768 for SD 2.x, 1024 for SDXL) when it fits, else the largest lower one that does.

Memory: the UNet's 2 bytes per parameter + the adapter's 16 (weights, gradients, two Adam moments in fp32) + the
checkpointed activations (ACT_MB per 64 x 64 latent and image, by family: SDXL has no attention at its highest
resolution) + mlresearch.overhead_mb; every number is a labelled estimate until a run on this machine measures it. The steps: about STEPS_PER_IMAGE per image (DreamBooth-style), within MIN / MAX_STEPS,
unless the epochs are given.
"""

from __future__ import annotations

import math
from typing import Any

from engine.domains.science.mlresearch.training.kinds.embedding_plan import TORCH_DEVICE, best_gpu, install_commands

MB = 1024 * 1024
REQUIRED = ("torch", "diffusers", "transformers", "peft", "safetensors")
RESOLUTIONS = (1024, 768, 640, 512, 384, 256)
BATCHES = (4, 2, 1)
STEPS_PER_IMAGE, MIN_STEPS, MAX_STEPS = 100, 300, 2000
LEARNING_RATE = 1e-4
USABLE_SHARE = 0.90
ACT_MB = {"sd": 1200, "sdxl": 375}      # MB per 64 x 64 latent and image, checkpointed (estimates)
ADAPTER_PARAMS = {"sd": 0.2e6, "sdxl": 1.45e6}    # parameters per unit of rank on q, k, v, out of every attention
CACHE_MB_PER_IMAGE = {"sd": 0.6, "sdxl": 1.3}   # a latent + a text embedding kept in RAM
DEFAULT_RANK = 16


def adapter_params(model: dict, rank: int) -> float:
    return ADAPTER_PARAMS[model["family"]] * rank


def need_mb(model: dict, resolution: int, batch: int, rank: int, overhead_mb: float) -> int:
    params = float(model.get("params_m") or 860) * 1e6
    latent = (resolution / int(model.get("latent_scale") or 8)) ** 2
    activations_mb = ACT_MB[model["family"]] * latent / 4096 * batch
    return math.ceil((params * 2 + adapter_params(model, rank) * 16) / MB + activations_mb + overhead_mb)


def plan(model: dict, data: dict, hardware: dict, python: str | None, packages: dict, *, epochs: int = 0,
         rank: int = DEFAULT_RANK, seed: int = 42, keep_checkpoints: int = 2, overhead_mb: float = 900.0,
         learning_rate: float | None = None) -> dict:
    result: dict[str, Any] = {
        "kind": "image", "ok": False, "reason": "", "method": "lora", "family": model.get("family"), "device": "cpu",
        "dtype": "fp32", "resolution": 0, "batch_size": 0, "grad_accum": 1, "epochs": epochs, "lora_rank": rank,
        "lora_alpha": rank, "learning_rate": learning_rate or LEARNING_RATE, "seed": seed, "estimated_mb": 0,
        "estimated_disk_mb": 0, "budget_mb": 0, "total_steps": 0, "prediction": model.get("prediction", "epsilon"),
        "install": [], "notes": []}
    if data.get("problems"):
        result["reason"] = "the examples: " + "; ".join(data["problems"])
        return result
    images = int(data.get("images") or 0)
    if images < 1:
        result["reason"] = "no captioned image to learn from"
        return result
    gpu = best_gpu(hardware)
    if gpu is None:
        result["reason"] = "image training needs a GPU (CUDA, ROCm, XPU or MPS): on the CPU it takes days"
        return result
    budget = int(float(gpu["free_mb"]) * USABLE_SHARE)
    result.update(budget_mb=budget, device=TORCH_DEVICE.get(hardware["accelerator"], "cuda"),
                  dtype="bf16" if gpu.get("bf16") or (gpu.get("compute_capability") or 0) >= 8.0 else "fp16")
    native = int(model.get("resolution") or 512)
    choice = None
    for resolution in [native, *[size for size in RESOLUTIONS if size < native]]:
        for batch in BATCHES:
            need = need_mb(model, resolution, batch, rank, overhead_mb)
            if need <= budget:
                choice = (resolution, batch, need)
                break
        if choice:
            break
    if choice is None:
        smallest = need_mb(model, min(RESOLUTIONS), 1, rank, overhead_mb)
        result["reason"] = (f"not enough VRAM: even {min(RESOLUTIONS)} px with a batch of 1 needs about {smallest} MB, "
                            f"{budget} MB usable on {gpu.get('name', 'the GPU')}")
        return result
    resolution, batch, need = choice
    missing = [name for name in REQUIRED if not packages.get(name)]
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
    cache_mb = images * CACHE_MB_PER_IMAGE[model["family"]]
    result.update(ok=not result["reason"], resolution=resolution, batch_size=batch, epochs=epochs,
                  total_steps=per_epoch * epochs, estimated_mb=need,
                  estimated_disk_mb=math.ceil(keep_checkpoints * adapter_mb * 3 + adapter_mb * 2 + 50))
    notes = [f"the {images} images and their captions are encoded once ({cache_mb:.0f} MB in RAM), then only the "
             "UNet stays on the GPU"]
    if resolution < native:
        notes.append(f"{resolution} px instead of the model's {native} px (the memory)")
    if images < 5:
        notes.append(f"only {images} image(s): the adapter learns them closely (5-30 varied images of a subject or "
                     "a style work best)")
    if data.get("captions") == 1 and images > 1:
        notes.append("one caption for every image: a subject or a style named by a rare word (e.g. 'sks') works best")
    if model["family"] == "sdxl" and resolution == native:
        notes.append("SDXL at 1024 px: the closest fit on 8 GB; a checkpoint every few hundred steps")
    result["notes"] = notes
    return result


__all__ = ["LEARNING_RATE", "REQUIRED", "need_mb", "plan"]
