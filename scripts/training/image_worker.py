"""
FEAT-15: the worker of an image run: runs INSIDE the training Python (torch, diffusers, transformers, peft), started
by the supervisor as `train_kinds.py --worker plan.json [--from-checkpoint DIR]`. Local files only (Hugging Face
offline). The plan: engine/domains/science/mlresearch/training/kinds/image_plan.py; the examples: image_data.py.

  1. the cache: every image resized and centre-cropped to the plan's resolution and encoded by the VAE to a latent,
     every caption encoded by the text encoder(s) (SDXL: both, the pooled embedding and the size conditioning), ONCE;
     then the VAE and the text encoders leave the GPU
  2. the training: a LoRA on the UNet's attention (to_q, to_k, to_v, to_out.0), the UNet frozen in 16 bits with
     gradient checkpointing, the adapter in fp32; the noise objective of the model's scheduler (epsilon or
     v-prediction), min-SNR weighting (gamma 5); AdamW with a short warm-up; every optimizer step through the run's
     StepGuard (pause / stop / duty cycle / caps) and RunMeter; a checkpoint every checkpoint_steps and before every
     pause or stop (the adapter, the optimizer, the position)
  3. the adapter in <run>/lora: pytorch_lora_weights.safetensors (diffusers: pipe.load_lora_weights) and
     <name>_comfyui.safetensors (the kohya format ComfyUI's LoRA loaders read); a before / after sample with the
     first caption and a fixed seed in <run>/samples (a failure there never fails the run); metrics/image.json: the
     denoising loss of the examples at fixed noise and timesteps before and after (probe_loss); each step's loss in
     metrics/history.jsonl (the page's chart, the run's loss chart)
The denoiser's own parts are an "ops" object: UnetOps here (SD / SDXL); image_flow.FlowOps for a transformer trained by
flow matching (Flux, SD3, Wan video: plan denoiser "transformer"). The loop, the guard and the checkpoints are shared.
"""

from __future__ import annotations

import json
import os
import random
import signal
from pathlib import Path
from typing import Any

STATE = "trainer_state.pt"
TARGETS = ["to_q", "to_k", "to_v", "to_out.0"]
SNR_GAMMA = 5.0
WARMUP_STEPS = 20
SAMPLE_STEPS = 25
PROBE_TIMESTEPS = (0.1, 0.3, 0.5, 0.7, 0.9)
PROBE_EXAMPLES = 16


def batches_of(count: int, size: int, seed: int, epoch: int) -> list[list[int]]:
    """The epoch's batches of example indices: a seeded shuffle, the same on every run (pure)."""
    order = list(range(count))
    random.Random(seed * 100003 + epoch).shuffle(order)
    return [order[start:start + size] for start in range(0, len(order), max(1, size))]


def snr_weights(snr: Any, prediction: str, torch: Any) -> Any:
    """Min-SNR-gamma loss weights (Hang et al., 2023): min(SNR, gamma) / SNR, (SNR + 1) for v-prediction."""
    clipped = torch.minimum(snr, torch.full_like(snr, SNR_GAMMA))
    return clipped / (snr + 1) if prediction == "v_prediction" else clipped / snr.clamp(min=1e-8)


def _square(image: Any, size: int) -> Any:
    """Resized so the short side is `size`, then centre-cropped to size x size (RGB)."""
    from PIL import Image

    image = image.convert("RGB")
    scale = size / min(image.size)
    resized = image.resize((max(size, round(image.width * scale)), max(size, round(image.height * scale))),
                           Image.Resampling.BICUBIC)
    left, top = (resized.width - size) // 2, (resized.height - size) // 2
    return resized.crop((left, top, left + size, top + size))


def _components(base: Path, family: str, dtype: Any) -> dict:  # pragma: no cover - a model
    from diffusers import AutoencoderKL, DDPMScheduler, UNet2DConditionModel
    from transformers import AutoTokenizer, CLIPTextModel, CLIPTextModelWithProjection

    found = {"vae": AutoencoderKL.from_pretrained(base / "vae", local_files_only=True),
             "unet": UNet2DConditionModel.from_pretrained(base / "unet", torch_dtype=dtype, local_files_only=True),
             "scheduler": DDPMScheduler.from_pretrained(base / "scheduler", local_files_only=True),
             "tokenizers": [AutoTokenizer.from_pretrained(base / "tokenizer", local_files_only=True)],
             "encoders": [CLIPTextModel.from_pretrained(base / "text_encoder", local_files_only=True)]}
    if family == "sdxl":
        found["tokenizers"].append(AutoTokenizer.from_pretrained(base / "tokenizer_2", local_files_only=True))
        found["encoders"].append(CLIPTextModelWithProjection.from_pretrained(base / "text_encoder_2",
                                                                            local_files_only=True))
    return found


def _encode_text(found: dict, caption: str, family: str, device: str, torch: Any) -> dict:  # pragma: no cover
    states, pooled = [], None
    for tokenizer, encoder in zip(found["tokenizers"], found["encoders"]):
        ids = tokenizer(caption, padding="max_length", max_length=tokenizer.model_max_length, truncation=True,
                        return_tensors="pt").input_ids.to(device)
        out = encoder(ids, output_hidden_states=True)
        if family == "sdxl":
            states.append(out.hidden_states[-2])
            pooled = out[0] if encoder is found["encoders"][-1] else pooled          # the projection's pooled output
        else:
            states.append(out[0])
    return {"text": torch.cat(states, dim=-1)[0].to("cpu", torch.float16),
            **({"pooled": pooled[0].to("cpu", torch.float16)} if pooled is not None else {})}


def build_cache(found: dict, rows: list, plan: dict, device: str, torch: Any, seed: int) -> list[dict]:  # pragma: no cover
    """Every example's latent and text embedding, encoded once (the VAE in fp32: no fp16 overflow)."""
    from PIL import Image

    size, family = int(plan["resolution"]), plan["family"]
    vae = found["vae"].to(device, torch.float32).eval()
    for encoder in found["encoders"]:
        encoder.to(device).eval()
    generator = torch.Generator(device=device).manual_seed(seed)
    scaling = float(getattr(vae.config, "scaling_factor", 0.18215))
    cache = []
    with torch.no_grad():
        for path, caption in rows:
            with Image.open(path) as image:
                square = _square(image, size)
            pixels = torch.tensor(list(square.getdata()), dtype=torch.float32).view(size, size, 3).permute(2, 0, 1)
            pixels = (pixels / 127.5 - 1.0).unsqueeze(0).to(device)
            latent = vae.encode(pixels).latent_dist.sample(generator=generator) * scaling
            item = {"latent": latent[0].to("cpu", torch.float16), **_encode_text(found, caption, family, device, torch)}
            if family == "sdxl":
                item["time_ids"] = torch.tensor([size, size, 0, 0, size, size], dtype=torch.float16)
            cache.append(item)
    found["vae"] = vae.to("cpu")
    for index, encoder in enumerate(found["encoders"]):
        found["encoders"][index] = encoder.to("cpu")
    if device == "cuda":
        torch.cuda.empty_cache()
    return cache


def probe_loss(unet: Any, cache: list[dict], scheduler: Any, family: str, prediction: str, device: str, dtype: Any,
               torch: Any) -> float:  # pragma: no cover - a model
    """The denoising loss of the examples at PROBE_TIMESTEPS fixed timesteps with a fixed noise: the same numbers
    before and after training (a training step's loss is too noisy to compare)."""
    generator = torch.Generator(device="cpu").manual_seed(1234)
    total, count = 0.0, 0
    steps = scheduler.config.num_train_timesteps
    was_training = unet.training
    unet.eval()
    with torch.no_grad():
        for item in cache[:PROBE_EXAMPLES]:
            for fraction in PROBE_TIMESTEPS:
                latent = item["latent"].unsqueeze(0).to(device, dtype)
                noise = torch.randn(latent.shape, generator=generator).to(device, dtype)
                timestep = torch.tensor([min(steps - 1, int(fraction * steps))], device=device)
                noisy = scheduler.add_noise(latent, noise, timestep)
                target = scheduler.get_velocity(latent, noise, timestep) if prediction == "v_prediction" else noise
                extra = {}
                if family == "sdxl":
                    extra = {"added_cond_kwargs": {"text_embeds": item["pooled"].unsqueeze(0).to(device, dtype),
                                                   "time_ids": item["time_ids"].unsqueeze(0).to(device, dtype)}}
                with torch.autocast(device_type=device if device != "mps" else "cpu", dtype=dtype,
                                    enabled=dtype != torch.float32):
                    predicted = unet(noisy, timestep, item["text"].unsqueeze(0).to(device, dtype), **extra).sample
                total += float(torch.nn.functional.mse_loss(predicted.float(), target.float()))
                count += 1
    unet.train(was_training)
    return total / max(1, count)


def _adapter_state(unet: Any) -> dict:  # pragma: no cover - a model
    from peft import get_peft_model_state_dict

    return get_peft_model_state_dict(unet)


def save_adapter(unet: Any, out: Path, family: str, name: str) -> dict:  # pragma: no cover - a model
    """diffusers' pytorch_lora_weights.safetensors and the kohya-format file ComfyUI reads."""
    from diffusers import StableDiffusionPipeline, StableDiffusionXLPipeline
    from diffusers.utils import convert_state_dict_to_diffusers, convert_state_dict_to_kohya
    from safetensors.torch import save_file

    out.mkdir(parents=True, exist_ok=True)
    peft_state = _adapter_state(unet)
    pipeline = StableDiffusionXLPipeline if family == "sdxl" else StableDiffusionPipeline
    pipeline.save_lora_weights(str(out), unet_lora_layers=convert_state_dict_to_diffusers(peft_state),
                               safe_serialization=True)
    kohya = convert_state_dict_to_kohya({f"unet.{key}": value for key, value in peft_state.items()})
    comfy = out / f"{name}_comfyui.safetensors"
    save_file({key: value.contiguous().to("cpu") for key, value in kohya.items()}, str(comfy))
    return {"diffusers": str(out / "pytorch_lora_weights.safetensors"), "comfyui": str(comfy)}


def samples(base: Path, adapter: Path, out: Path, prompt: str, plan: dict, device: str, torch: Any) -> dict:  # pragma: no cover
    """One image without and one with the adapter, the same prompt and seed (never fails the run)."""
    try:
        from diffusers import DiffusionPipeline

        dtype = torch.float16 if device == "cuda" else torch.float32
        pipe = DiffusionPipeline.from_pretrained(str(base), torch_dtype=dtype, local_files_only=True,
                                                 safety_checker=None).to(device)
        out.mkdir(parents=True, exist_ok=True)
        options = {"prompt": prompt, "num_inference_steps": SAMPLE_STEPS, "height": int(plan["resolution"]),
                   "width": int(plan["resolution"])}
        pipe(**options, generator=torch.Generator(device=device).manual_seed(0)).images[0].save(out / "before.png")
        pipe.load_lora_weights(str(adapter))
        pipe(**options, generator=torch.Generator(device=device).manual_seed(0)).images[0].save(out / "after.png")
        del pipe
        return {"before": str(out / "before.png"), "after": str(out / "after.png"), "prompt": prompt}
    except Exception as exc:                          # noqa: BLE001 - a sample is a courtesy, never the result
        return {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}


class UnetOps:  # pragma: no cover - a model (checked through the real worker on tiny pipelines)
    """SD / SDXL: what the loop asks of a denoiser (image_flow.FlowOps is the same for Flux, SD3 and Wan)."""

    def __init__(self, base: Path, rows: list, plan: dict, device: str, dtype: Any, torch: Any, seed: int):
        self.family, self.device, self.dtype, self.torch = plan["family"], device, dtype, torch
        found = _components(base, self.family, dtype)
        self.cache = build_cache(found, rows, plan, device, torch, seed)
        self.model, self.scheduler = found["unet"].to(device), found["scheduler"]
        self.alphas = self.scheduler.alphas_cumprod.to(device)
        self.prediction = str(self.scheduler.config.prediction_type or plan.get("prediction") or "epsilon")

    def loss(self, batch: list[int]) -> Any:
        torch, device, dtype, cache, scheduler = self.torch, self.device, self.dtype, self.cache, self.scheduler
        latents = torch.stack([cache[i]["latent"] for i in batch]).to(device, dtype)
        text = torch.stack([cache[i]["text"] for i in batch]).to(device, dtype)
        noise = torch.randn_like(latents)
        timesteps = torch.randint(0, scheduler.config.num_train_timesteps, (len(batch),), device=device)
        noisy = scheduler.add_noise(latents, noise, timesteps)
        target = scheduler.get_velocity(latents, noise, timesteps) if self.prediction == "v_prediction" else noise
        extra_cond = {}
        if self.family == "sdxl":
            extra_cond = {"added_cond_kwargs": {
                "text_embeds": torch.stack([cache[i]["pooled"] for i in batch]).to(device, dtype),
                "time_ids": torch.stack([cache[i]["time_ids"] for i in batch]).to(device, dtype)}}
        with torch.autocast(device_type=device if device != "mps" else "cpu", dtype=dtype,
                            enabled=dtype != torch.float32):
            predicted = self.model(noisy, timesteps, text, **extra_cond).sample
        snr = self.alphas[timesteps] / (1 - self.alphas[timesteps])
        per_image = torch.nn.functional.mse_loss(predicted.float(), target.float(), reduction="none")
        return (per_image.mean(dim=(1, 2, 3)) * snr_weights(snr, self.prediction, torch)).mean()

    def probe(self) -> float:
        return probe_loss(self.model, self.cache, self.scheduler, self.family, self.prediction, self.device,
                          self.dtype, self.torch)

    def save(self, out: Path, name: str) -> dict:
        return save_adapter(self.model, out, self.family, name)

    def samples(self, base: Path, adapter: Path, out: Path, prompt: str, plan: dict, device: str) -> dict:
        return samples(base, adapter, out, prompt, plan, device, self.torch)


def worker(job_file: Path, resume: Path | None = None) -> int:  # pragma: no cover - needs torch + diffusers
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("DIFFUSERS_OFFLINE", "1")
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    plan, run_dir, base = job["plan"], Path(job["out_dir"]), Path(job["base_model"])
    import torch
    from peft import LoraConfig, set_peft_model_state_dict

    from engine.domains.science.mlresearch.training import run_files as files
    from engine.domains.science.mlresearch.training.kinds import image_data
    from engine.domains.science.mlresearch.training.run_meter import RunMeter
    from engine.domains.science.mlresearch.training.step_guard import GO, Limits, StepGuard

    seed, hyper = int(job.get("seed") or 42), job.get("hyper") or {}
    torch.manual_seed(seed)
    limits, extra = Limits.from_dict(job.get("limits")), job.get("limits") or {}
    guard = StepGuard(run_dir, limits, parent_pid=os.getppid(), resume_from=resume)
    signal.signal(signal.SIGTERM, lambda *_: guard.request("CarlEgid stops: checkpoint and pause"))
    device = plan["device"]
    meter = RunMeter(torch, device)
    dtype = {"bf16": torch.bfloat16, "fp16": torch.float16}.get(plan["dtype"], torch.float32)
    rows, _ = image_data.rows(Path(job["data_dir"]), plan.get("media") or "image")
    if plan.get("denoiser") == "transformer":                       # Flux, SD3, Wan video: flow matching
        from image_flow import FlowOps
        ops: Any = FlowOps(base, rows, plan, device, dtype, torch, seed)
    else:
        ops = UnetOps(base, rows, plan, device, dtype, torch, seed)
    model = ops.model
    model.requires_grad_(False)
    model.enable_gradient_checkpointing()
    model.add_adapter(LoraConfig(r=int(plan["lora_rank"]), lora_alpha=int(plan["lora_alpha"]),
                                 init_lora_weights="gaussian", target_modules=TARGETS))
    trained = [parameter for parameter in model.parameters() if parameter.requires_grad]
    for parameter in trained:
        parameter.data = parameter.data.float()                     # the adapter in fp32, the denoiser in 16 bits
    optimizer = torch.optim.AdamW(trained, lr=float(plan["learning_rate"]),
                                  weight_decay=float(hyper.get("weight_decay") or 1e-2))
    warmup = max(1, min(WARMUP_STEPS, int(plan.get("total_steps") or 1) // 10))
    lr_schedule = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda index: min(1.0, (index + 1) / warmup))
    scaler = torch.amp.GradScaler("cuda") if device == "cuda" and dtype == torch.float16 else None
    step, first_epoch, first_batch = 0, 0, 0
    if resume is not None and (resume / STATE).is_file():
        state = torch.load(resume / STATE, map_location="cpu", weights_only=False)
        set_peft_model_state_dict(model, state["adapter"])
        optimizer.load_state_dict(state["optimizer"])
        lr_schedule.load_state_dict(state["scheduler"])
        step, first_epoch, first_batch = int(state["step"]), int(state["epoch"]), int(state["batch"])
    clip = float(hyper.get("max_grad_norm") if hyper.get("max_grad_norm") is not None else 1.0)
    every = max(1, int(extra.get("checkpoint_steps") or 100))
    losses: list[float] = []
    probe_file = run_dir / files.METRICS / "probe_before.json"
    before = files.read_json(probe_file).get("loss") if resume else None
    if before is None:
        before = ops.probe()
        files.write_json(probe_file, {"loss": before})

    def checkpoint(epoch: int, batch: int):
        folder = run_dir / files.CHECKPOINTS / f"checkpoint-{step}"
        folder.mkdir(parents=True, exist_ok=True)
        torch.save({"adapter": _adapter_state(model), "optimizer": optimizer.state_dict(),
                    "scheduler": lr_schedule.state_dict(), "step": step, "epoch": epoch, "batch": batch},
                   folder / STATE)
        files.write_json(folder / "trainer_state.json", {"global_step": step, "log_history": [
            {"step": index + 1, "loss": value} for index, value in enumerate(losses[-200:])]})
        return guard.checkpoint_saved()

    model.train()
    for epoch in range(first_epoch, int(plan["epochs"])):
        for index, batch in enumerate(batches_of(len(ops.cache), int(plan["batch_size"]), seed, epoch)):
            if epoch == first_epoch and index < first_batch:
                continue
            loss = ops.loss(batch)
            if scaler is not None:
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
            else:
                loss.backward()
            if clip > 0:
                torch.nn.utils.clip_grad_norm_(trained, clip)
            if scaler is not None:
                scaler.step(optimizer)
                scaler.update()
            else:
                optimizer.step()
            lr_schedule.step()
            optimizer.zero_grad(set_to_none=True)
            step += 1
            value = float(loss.detach())
            losses.append(value)
            files.append_line(run_dir / files.METRICS / "history.jsonl", {"step": step, "train/loss": value})
            meter.step(len(batch))
            decision = guard.step(step, len(batch), value)
            saved = checkpoint(epoch, index + 1) if (step % every == 0 or not decision.go) else GO
            if not decision.go or not saved.go:
                files.append_line(run_dir / files.METRICS / files.SEGMENTS, meter.summary())
                return guard.record_exit(decision if not decision.go else saved)
    files.append_line(run_dir / files.METRICS / files.SEGMENTS, meter.summary())
    name = str(job.get("name") or run_dir.name)
    saved_files = ops.save(run_dir / "lora", name)
    after = ops.probe()
    summary = {"steps": step, "probe_loss": {"before": before, "after": after}, "files": saved_files,
               "prediction": ops.prediction, "resolution": plan["resolution"], "family": plan.get("family"),
               **({"frames": plan.get("frames")} if plan.get("media") == "video" else {})}
    if plan.get("samples", True) and rows:
        ops.model = None
        del model, optimizer, trained
        if device == "cuda":
            torch.cuda.empty_cache()
        summary["samples"] = ops.samples(base, run_dir / "lora", run_dir / "samples", rows[0][1], plan, device)
    files.write_json(run_dir / files.METRICS / "image.json", summary)
    print(f"Image adapter saved in {run_dir / 'lora'} (denoising loss on the examples {before:.4f} -> {after:.4f})",
          flush=True)
    return guard.record_exit(GO)


__all__ = ["UnetOps", "batches_of", "build_cache", "save_adapter", "snr_weights", "worker"]
