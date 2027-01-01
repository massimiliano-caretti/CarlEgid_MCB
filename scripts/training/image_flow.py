"""
FEAT-15: the transformer denoisers of an image or video run, trained by flow matching (image_worker.py runs the
loop, the guard, the checkpoints; this module is what differs from a UNet). Runs INSIDE the training Python (torch,
diffusers, transformers, peft); local files only.

  flux   FLUX.1 (FluxPipeline): the latents packed in 2 x 2 patches with their position ids, the pooled CLIP and the
         T5 embeddings, the guidance input of a guidance-distilled model (FLUX.1-dev: FLUX_GUIDANCE)
  sd3    Stable Diffusion 3 / 3.5 (StableDiffusion3Pipeline): two CLIPs + T5, the pooled embedding
  wan    Wan 2.1 text-to-video (WanPipeline): a clip of 4k + 1 frames, square, encoded by the causal 3D VAE (one
         latent frame, then one per 4 frames), normalised by the VAE's latents_mean / latents_std; UMT5 embeddings
  zimage Z-Image (Turbo) from its single files (image_local.py): the latents as a list of (C, 1, H, W), the
         timestep 1 - s, the Qwen3 caption features as a list; the model gives x_0 - e (ZImagePipeline negates it)
  wan22  Wan 2.2 TI2V-5B from its single files (image_local.py): as wan, 48 latent channels, the VAE's patch 2

The objective (rectified flow, Esser et al., 2024, as diffusers' DreamBooth LoRA scripts): x_t = (1 - s) x_0 + s e,
the model predicts e - x_0; s = sigmoid(n), n ~ N(0, 1) (logit-normal sampling, uniform weights), then the
scheduler's static shift (s' = k s / (1 + (k - 1) s); none for Flux, whose scheduler shifts per resolution at
inference); the timestep given to the model is 1000 s (Flux: s itself).

The cache: the captions are encoded ONCE by the pipeline's own encode_prompt (the text encoders on the GPU, or on the
CPU when the plan says text_device cpu: a T5-XXL is larger than an 8 GB card), the images (clips) by the VAE in fp32;
then the text encoders and the VAE are dropped before the transformer loads (16 bits, or NF4 through bitsandbytes when
the plan says quantize nf4: QLoRA).

The adapter: pytorch_lora_weights.safetensors (diffusers: pipe.load_lora_weights) and <name>_comfyui.safetensors, the
same tensors under the diffusers names (transformer.<module>.lora_A / lora_B), which ComfyUI's LoRA loader reads for
Flux, SD3 and Wan. The samples: before / after with the first caption and a fixed seed (a video: an animated GIF).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

PIPELINES = {"flux": "FluxPipeline", "sd3": "StableDiffusion3Pipeline", "wan": "WanPipeline",
             "zimage": "ZImagePipeline", "wan22": "WanPipeline"}
TRANSFORMERS = {"flux": "FluxTransformer2DModel", "sd3": "SD3Transformer2DModel", "wan": "WanTransformer3DModel",
                "zimage": "ZImageTransformer2DModel", "wan22": "WanTransformer3DModel"}
LOCAL = ("zimage", "wan22")                       # single-file bases (media_local.LOCAL_FAMILIES)
FLUX_GUIDANCE = 3.5
SAMPLE_STEPS = 25
PROBE_SIGMAS = (0.1, 0.3, 0.5, 0.7, 0.9)
PROBE_EXAMPLES = 16
GIF_MS = 62                                       # 16 frames per second (Wan 2.1's rate)


def shifted(sigma: Any, shift: float, dynamic: bool) -> Any:
    """The scheduler's static shift of a noise level (none for a scheduler that shifts per resolution)."""
    if dynamic or abs(shift - 1.0) < 1e-9:
        return sigma
    return shift * sigma / (1 + (shift - 1) * sigma)


def frame_count(available: int, wanted: int, temporal: int = 4) -> int:
    """The frames taken from a clip: the plan's (4k + 1), never more than the clip has (then the largest 4k + 1)."""
    usable = min(available, wanted)
    return max(1, (usable - 1) // temporal * temporal + 1)


def read_frames(path: Path, wanted: int) -> list:
    """The first `wanted` frames of a clip as RGB images: GIF / WebP through PIL, other files through imageio."""
    from PIL import Image, ImageSequence

    if path.suffix.lower() in (".gif", ".webp"):
        with Image.open(path) as clip:
            frames = [frame.convert("RGB") for _, frame in zip(range(wanted), ImageSequence.Iterator(clip))]
    else:
        try:
            import imageio.v3 as iio
        except ImportError as exc:
            raise ValueError(f"{path.name}: reading .mp4 / .webm / .mov / .mkv needs imageio with ffmpeg or PyAV in "
                             "the training Python (GIF clips need nothing)") from exc
        frames = [Image.fromarray(array).convert("RGB") for _, array in zip(range(wanted), iio.imiter(path))]
    if not frames:
        raise ValueError(f"{path.name}: no frame")
    return frames


def _square(image: Any, size: int) -> Any:
    from image_worker import _square as square

    return square(image, size)


def _pixels(images: list, size: int, torch: Any) -> Any:
    """(3, H, W) for one image, (3, F, H, W) for frames, in [-1, 1]."""
    tensors = []
    for image in images:
        square = _square(image, size)
        tensors.append(torch.tensor(list(square.getdata()), dtype=torch.float32).view(size, size, 3).permute(2, 0, 1))
    stacked = torch.stack(tensors, dim=1) if len(tensors) > 1 else tensors[0]
    return stacked / 127.5 - 1.0


def _encode_text(pipe: Any, family: str, caption: str, device: str, tokens: int) -> dict:  # pragma: no cover
    if family == "flux":
        text, pooled, ids = pipe.encode_prompt(prompt=caption, prompt_2=caption, device=device,
                                               max_sequence_length=tokens)
        return {"text": text[0], "pooled": pooled[0], "text_ids": ids}
    if family == "sd3":
        text, _, pooled, _ = pipe.encode_prompt(prompt=caption, prompt_2=caption, prompt_3=caption, device=device,
                                                do_classifier_free_guidance=False, max_sequence_length=tokens)
        return {"text": text[0], "pooled": pooled[0]}
    text, _ = pipe.encode_prompt(prompt=caption, do_classifier_free_guidance=False, max_sequence_length=tokens,
                                 device=device)
    return {"text": text[0]}


def build_cache(base: Path, rows: list, plan: dict, device: str, dtype: Any, torch: Any,
                seed: int) -> list[dict]:  # pragma: no cover - a model
    """Every example's latent and text embedding, encoded once; the text encoders and the VAE leave memory after."""
    import diffusers

    family, size = plan["family"], int(plan["resolution"])
    text_device = "cpu" if plan.get("text_device") == "cpu" else device
    text_dtype = torch.float32 if dtype == torch.float32 or (text_device == "cpu" and dtype == torch.float16) \
        else dtype
    pipe = getattr(diffusers, PIPELINES[family]).from_pretrained(str(base), transformer=None, torch_dtype=text_dtype,
                                                                 local_files_only=True)
    for name in ("text_encoder", "text_encoder_2", "text_encoder_3"):
        if getattr(pipe, name, None) is not None:
            getattr(pipe, name).to(text_device).eval()
    vae = pipe.vae.to(device, torch.float32).eval()
    generator = torch.Generator(device=device).manual_seed(seed)
    keep = dtype                                          # the cache in the training precision, on the CPU
    tokens = int(plan.get("text_tokens") or 256)
    frames_wanted = int(plan.get("frames") or 1)
    temporal = int(getattr(vae.config, "scale_factor_temporal", 0) or 4)
    cache = []
    with torch.no_grad():
        for path, caption in rows:
            if plan.get("media") == "video":
                frames = read_frames(path, frames_wanted)
                count = frame_count(len(frames), frames_wanted, temporal)
                pixels = _pixels(frames[:count], size, torch).unsqueeze(0).to(device)
                latent = vae.encode(pixels).latent_dist.sample(generator=generator)
                mean = torch.tensor(vae.config.latents_mean, device=device).view(1, -1, 1, 1, 1)
                std = torch.tensor(vae.config.latents_std, device=device).view(1, -1, 1, 1, 1)
                latent = (latent - mean) / std
            else:
                from PIL import Image

                with Image.open(path) as image:
                    pixels = _pixels([image.convert("RGB")], size, torch).unsqueeze(0).to(device)
                latent = vae.encode(pixels).latent_dist.sample(generator=generator)
                shift = float(getattr(vae.config, "shift_factor", 0.0) or 0.0)
                latent = (latent - shift) * float(vae.config.scaling_factor)
            text = _encode_text(pipe, family, caption, text_device, tokens)
            cache.append({"latent": latent[0].to("cpu", keep),
                          **{key: value.to("cpu", keep if key != "text_ids" else value.dtype)
                             for key, value in text.items()}})
    del pipe, vae
    if device == "cuda":
        torch.cuda.empty_cache()
    return cache


def load_transformer(base: Path, plan: dict, dtype: Any, device: str, torch: Any) -> Any:  # pragma: no cover
    """The denoiser in 16 bits (or fp32 on the CPU), or NF4 through bitsandbytes (QLoRA) when the plan says so."""
    import diffusers

    options: dict[str, Any] = {"torch_dtype": dtype, "local_files_only": True}
    if plan.get("quantize") == "nf4":
        options["quantization_config"] = diffusers.BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=dtype)
    model = getattr(diffusers, TRANSFORMERS[plan["family"]]).from_pretrained(str(base / "transformer"), **options)
    return model if plan.get("quantize") == "nf4" else model.to(device)


class FlowOps:  # pragma: no cover - a model (checked through the real worker on tiny pipelines)
    """What image_worker's loop asks of a denoiser: the model, a batch's loss, the probe, the save, the samples."""

    def __init__(self, base: Path, rows: list, plan: dict, device: str, dtype: Any, torch: Any, seed: int):
        self.family, self.plan, self.device, self.dtype, self.torch = plan["family"], plan, device, dtype, torch
        if self.family in LOCAL:
            import image_local

            from engine.domains.science.mlresearch.training.kinds import media_local

            local = media_local.read_local(base)["local"]
            self.cache = image_local.build_cache(local, rows, plan, device, dtype, torch, seed)
            self.model = image_local.load_transformer(local, plan, dtype, device, torch)
        else:
            self.cache = build_cache(base, rows, plan, device, dtype, torch, seed)
            self.model = load_transformer(base, plan, dtype, device, torch)
        self.shift, self.dynamic = float(plan.get("shift") or 1.0), bool(plan.get("dynamic_shift"))
        self.guidance = bool(plan.get("guidance")) or bool(getattr(self.model.config, "guidance_embeds", False))
        self.prediction = "flow"

    def _forward(self, noisy: Any, sigma: Any, items: list[dict]) -> Any:
        torch, device, dtype = self.torch, self.device, self.dtype
        if self.family == "zimage":                  # lists: one (C, 1, H, W) latent and one caption each
            out = self.model([latent.unsqueeze(1) for latent in noisy.unbind(0)], 1 - sigma,
                             [item["text"].to(device, dtype) for item in items], return_dict=False)[0]
            return -torch.stack([item.to(noisy.dtype) for item in out]).squeeze(2)      # x_0 - e, negated
        text = torch.stack([item["text"] for item in items]).to(device, dtype)
        if self.family in ("wan", "wan22"):
            return self.model(hidden_states=noisy, timestep=sigma * 1000, encoder_hidden_states=text,
                              return_dict=False)[0]
        pooled = torch.stack([item["pooled"] for item in items]).to(device, dtype)
        if self.family == "sd3":
            return self.model(hidden_states=noisy, timestep=sigma * 1000, encoder_hidden_states=text,
                              pooled_projections=pooled, return_dict=False)[0]
        from diffusers import FluxPipeline

        batch, channels, height, width = noisy.shape
        packed = FluxPipeline._pack_latents(noisy, batch, channels, height, width)
        image_ids = FluxPipeline._prepare_latent_image_ids(batch, height // 2, width // 2, device, dtype)
        guidance = torch.full((batch,), FLUX_GUIDANCE, device=device, dtype=torch.float32) if self.guidance else None
        out = self.model(hidden_states=packed, timestep=sigma, guidance=guidance, pooled_projections=pooled,
                         encoder_hidden_states=text, txt_ids=items[0]["text_ids"].to(device, dtype),
                         img_ids=image_ids, return_dict=False)[0]
        return FluxPipeline._unpack_latents(out, height, width, 1)          # sizes in latent units: factor 1

    def _loss_at(self, latents: Any, noise: Any, sigma: Any, items: list[dict]) -> Any:
        torch = self.torch
        scale = sigma.view(-1, *[1] * (latents.ndim - 1)).to(latents.dtype)
        noisy = (1 - scale) * latents + scale * noise
        with torch.autocast(device_type=self.device if self.device != "mps" else "cpu", dtype=self.dtype,
                            enabled=self.dtype != torch.float32):
            predicted = self._forward(noisy, sigma.to(self.dtype), items)
        return torch.nn.functional.mse_loss(predicted.float(), (noise - latents).float())

    def loss(self, batch: list[int]) -> Any:
        torch = self.torch
        items = [self.cache[index] for index in batch]
        latents = torch.stack([item["latent"] for item in items]).to(self.device, self.dtype)
        noise = torch.randn_like(latents)
        sigma = shifted(torch.sigmoid(torch.randn(len(batch), device=self.device)), self.shift, self.dynamic)
        return self._loss_at(latents, noise, sigma, items)

    def probe(self) -> float:
        """The flow loss of the examples at PROBE_SIGMAS with a fixed noise: comparable before / after."""
        torch = self.torch
        generator = torch.Generator(device="cpu").manual_seed(1234)
        total, count, was_training = 0.0, 0, self.model.training
        self.model.eval()
        with torch.no_grad():
            for item in self.cache[:PROBE_EXAMPLES]:
                latent = item["latent"].unsqueeze(0).to(self.device, self.dtype)
                for level in PROBE_SIGMAS:
                    noise = torch.randn(latent.shape, generator=generator).to(self.device, self.dtype)
                    sigma = torch.tensor([level], device=self.device)
                    total += float(self._loss_at(latent, noise, sigma, [item]))
                    count += 1
        self.model.train(was_training)
        return total / max(1, count)

    def save(self, out: Path, name: str) -> dict:
        import diffusers
        from peft import get_peft_model_state_dict

        out.mkdir(parents=True, exist_ok=True)
        state = get_peft_model_state_dict(self.model)
        getattr(diffusers, PIPELINES[self.family]).save_lora_weights(str(out), transformer_lora_layers=state,
                                                                     safe_serialization=True)
        comfy = out / f"{name}_comfyui.safetensors"
        shutil.copyfile(out / "pytorch_lora_weights.safetensors", comfy)
        return {"diffusers": str(out / "pytorch_lora_weights.safetensors"), "comfyui": str(comfy)}

    def samples(self, base: Path, adapter: Path, out: Path, prompt: str, plan: dict, device: str) -> dict:
        """One image (clip) without and one with the adapter, the same prompt and seed (never fails the run)."""
        torch = self.torch
        if self.family in LOCAL:
            return {"skipped": "no before / after sample for a single-file base: its whole pipeline (the 16-bit text "
                               "encoder included) does not fit the GPU at once; load the adapter in ComfyUI or "
                               "diffusers"}
        try:
            import diffusers

            dtype = self.dtype if device == "cuda" else torch.float32
            pipe = getattr(diffusers, PIPELINES[self.family]).from_pretrained(str(base), torch_dtype=dtype,
                                                                              local_files_only=True)
            if device == "cuda":
                pipe.enable_model_cpu_offload()                       # a whole Flux never fits 8 GB at once
            else:
                pipe.to(device)
            out.mkdir(parents=True, exist_ok=True)
            options = {"prompt": prompt, "num_inference_steps": SAMPLE_STEPS, "height": int(plan["resolution"]),
                       "width": int(plan["resolution"])}
            if self.family == "wan":
                options.update(num_frames=int(plan.get("frames") or 17), output_type="pil")
            made = {}
            for label in ("before", "after"):
                if label == "after":
                    pipe.load_lora_weights(str(adapter))
                result = pipe(**options, generator=torch.Generator(device="cpu").manual_seed(0))
                if self.family == "wan":
                    frames = result.frames[0]
                    path = out / f"{label}.gif"
                    frames[0].save(path, save_all=True, append_images=frames[1:], duration=GIF_MS, loop=0)
                else:
                    path = out / f"{label}.png"
                    result.images[0].save(path)
                made[label] = str(path)
            del pipe
            return {**made, "prompt": prompt}
        except Exception as exc:                      # noqa: BLE001 - a sample is a courtesy, never the result
            return {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}


__all__ = ["FlowOps", "frame_count", "read_frames", "shifted"]
