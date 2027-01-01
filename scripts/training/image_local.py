"""
FEAT-15: the single-file bases of an image or video run (Z-Image, Wan 2.2 TI2V-5B; media_local.py tells them apart
and infers their configurations), loaded INSIDE the training Python (torch, diffusers, transformers, peft,
safetensors; gguf for a .gguf denoiser; sentencepiece for Wan's tokenizer). image_flow.FlowOps calls it for the
families media_local.LOCAL_FAMILIES; the loop, the guard, the adapter and the checkpoints stay image_worker's.

  the text encoder   on the CPU in bf16, once, then dropped: Qwen3-4B (Z-Image: the second to last hidden states of
                     the prompt in its chat template, as ZImagePipeline) or UMT5-XXL (Wan 2.2: the last hidden states,
                     zero-padded to 512 tokens, as WanPipeline). ComfyUI's files are quantised: fp8 e4m3 with a scale
                     per tensor (weight_scale, scale_weight) and, in Z-Image's Qwen3, a few NVFP4 tensors (two 4-bit
                     e2m1 values per byte, the first in the high nibble; an fp8 scale per 16 values, stored in the
                     cuBLAS block layout; a global scale): dequantize() turns them back into 16 bits
  the VAE            fp32 on the training device, then dropped: Z-Image's is the FLUX.1 autoencoder
                     (AutoencoderKL.from_single_file, latents (z - shift) x scale); Wan 2.2's (AutoencoderKLWan, 48
                     channels, patch 2) is mapped tensor by tensor (media_local.wan22_vae_key: diffusers 0.43 converts
                     only Wan 2.1's), latents normalised by its channels' mean and std
  the denoiser       from_single_file with the inferred configuration (nothing downloaded): Z-Image's 12 GB of bf16
                     weights stored in fp8 and computed in bf16 layer by layer when the plan says quantize fp8
                     (diffusers' layerwise casting: about 5.9 GB); Wan 2.2's Q8_0 GGUF stays quantised (diffusers'
                     GGUF layers dequantise each weight when it is used: about 5.2 GB)
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

E2M1 = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0)      # the magnitudes of the 4-bit floats (the 4th bit is the sign)
NVFP4_BLOCK = 16
DROPPED = ("comfy_quant", "scaled_fp8", "spiece_model")


def unblock_scales(scale: Any, rows: int, cols: int) -> Any:
    """The (rows, cols) block scales of an NVFP4 weight from the cuBLAS block layout they are stored in (128 x 4
    tiles, each kept as 32 x 16: row r of the tile holds rows r, r + 32, r + 64, r + 96)."""
    padded_rows, padded_cols = -(-rows // 128) * 128, -(-cols // 4) * 4
    row_tiles, col_tiles = padded_rows // 128, padded_cols // 4
    plain = scale.reshape(row_tiles * col_tiles, 32, 4, 4).transpose(1, 2).reshape(row_tiles, col_tiles, 128, 4)
    return plain.permute(0, 2, 1, 3).reshape(padded_rows, padded_cols)[:rows, :cols]


def nvfp4(packed: Any, block_scale: Any, global_scale: Any, torch: Any) -> Any:
    """An NVFP4 weight in fp32: (rows, cols / 2) bytes, (rows, cols / 16) fp8 block scales, one fp32 scale."""
    rows, half = packed.shape
    cols = half * 2
    codes = torch.stack([packed >> 4, packed & 0x0F], dim=-1).reshape(rows, cols).long()
    table = torch.tensor(E2M1 + tuple(-value for value in E2M1), dtype=torch.float32)
    values = table[codes]
    scales = unblock_scales(block_scale.float(), rows, cols // NVFP4_BLOCK)
    return (values.view(rows, cols // NVFP4_BLOCK, NVFP4_BLOCK) * scales.unsqueeze(-1)).reshape(rows, cols) * \
        global_scale.float()


def dequantize(state: dict, torch: Any, dtype: Any) -> dict:
    """ComfyUI's quantised tensors back in `dtype`: fp8 x weight_scale or x scale_weight, NVFP4 (U8 weight +
    weight_scale + weight_scale_2); the scales and markers dropped."""
    out = {}
    for name, value in state.items():
        if name.endswith(DROPPED) or name.endswith((".weight_scale", ".weight_scale_2", ".scale_weight")):
            continue
        if not name.endswith(".weight"):
            out[name] = value.to(dtype) if value.is_floating_point() else value
            continue
        stem = name[: -len(".weight")]
        if value.dtype == torch.uint8 and f"{stem}.weight_scale_2" in state:
            out[name] = nvfp4(value, state[f"{stem}.weight_scale"], state[f"{stem}.weight_scale_2"], torch).to(dtype)
        elif value.dtype in (torch.float8_e4m3fn, torch.float8_e5m2):
            scale = state.get(f"{stem}.weight_scale", state.get(f"{stem}.scale_weight"))
            weight = value.float()
            out[name] = (weight * scale.float() if scale is not None else weight).to(dtype)
        else:
            out[name] = value.to(dtype) if value.is_floating_point() else value
    return out


class _Workdir:
    """A temporary folder for the inferred config.json files (from_single_file reads `config=` from a folder)."""

    def __init__(self):
        self.path = Path(tempfile.mkdtemp(prefix="carlegid-media-"))

    def config(self, name: str, config: dict) -> str:
        from engine.domains.science.mlresearch.training.kinds import media_local

        return str(media_local.save_config(config, self.path / name))

    def close(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


class TextEncoder:  # pragma: no cover - a model (checked through the real worker on tiny single files)
    """A caption's embedding as the family's pipeline makes it, on the CPU."""

    def __init__(self, local: dict, family: str, torch: Any, dtype: Any):
        from safetensors.torch import load_file

        self.family, self.torch = family, torch
        raw = load_file(local["text_encoder"], device="cpu")
        config = dict(local["configs"]["text_encoder"])
        config.pop("model_type", None)
        if family == "zimage":
            from transformers import AutoTokenizer, Qwen3Config, Qwen3Model
            from transformers.models.qwen3.modeling_qwen3 import Qwen3RotaryEmbedding

            theta = config.pop("rope_theta", 1000000.0)
            settings = Qwen3Config(**config)
            if isinstance(getattr(settings, "rope_parameters", None), dict):
                settings.rope_parameters["rope_theta"] = theta
            else:
                settings.rope_theta = theta
            with torch.device("meta"):
                model = Qwen3Model(settings)
            state = {name[len("model."):]: value for name, value in dequantize(raw, torch, dtype).items()
                     if name.startswith("model.")}
            model.load_state_dict(state, strict=True, assign=True)
            model.rotary_emb = Qwen3RotaryEmbedding(config=model.config)
            self.tokenizer = AutoTokenizer.from_pretrained(local["tokenizer"], local_files_only=True)
        else:
            import sentencepiece
            from transformers import UMT5Config, UMT5EncoderModel

            self.pieces = sentencepiece.SentencePieceProcessor(model_proto=raw["spiece_model"].numpy().tobytes())
            with torch.device("meta"):
                model = UMT5EncoderModel(UMT5Config(**config))
            state = dequantize(raw, torch, dtype)
            state["encoder.embed_tokens.weight"] = state["shared.weight"]
            model.load_state_dict(state, strict=True, assign=True)
        leftover = [name for name, tensor in [*model.named_parameters(), *model.named_buffers()] if tensor.is_meta]
        if leftover:
            raise RuntimeError(f"text encoder: tensors not loaded: {leftover[:5]}")
        self.model = model.eval()

    def encode(self, caption: str, tokens: int) -> Any:
        torch = self.torch
        with torch.no_grad():
            if self.family == "zimage":
                text = self.tokenizer.apply_chat_template([{"role": "user", "content": caption}], tokenize=False,
                                                          add_generation_prompt=True, enable_thinking=True)
                ids = self.tokenizer(text, max_length=tokens, truncation=True, return_tensors="pt")
                states = self.model(input_ids=ids.input_ids, attention_mask=ids.attention_mask,
                                    output_hidden_states=True).hidden_states[-2]
                return states[0]                                  # (its tokens, hidden): the pads never exist
            ids = self.pieces.encode(caption)[: tokens - 1] + [self.pieces.eos_id()]
            states = self.model(input_ids=torch.tensor([ids])).last_hidden_state[0]
            padded = states.new_zeros(tokens, states.shape[-1])
            padded[: states.shape[0]] = states                    # WanPipeline: zeros after the caption
            return padded


def load_vae(local: dict, family: str, torch: Any, work: _Workdir) -> Any:  # pragma: no cover - a model
    if family == "zimage":
        from diffusers import AutoencoderKL

        return AutoencoderKL.from_single_file(local["vae"], config=work.config("vae", local["configs"]["vae"]),
                                              torch_dtype=torch.float32, local_files_only=True)
    from diffusers import AutoencoderKLWan
    from safetensors.torch import load_file

    from engine.domains.science.mlresearch.training.kinds import media_local

    config = {key: value for key, value in local["configs"]["vae"].items() if not key.startswith("_")}
    with torch.device("meta"):
        vae = AutoencoderKLWan(**config)
    state = {media_local.wan22_vae_key(name, int(config["num_res_blocks"])): value.float()
             for name, value in load_file(local["vae"], device="cpu").items()}
    vae.load_state_dict(state, strict=True, assign=True)
    return vae


def latents(family: str, vae: Any, pixels: Any, generator: Any, torch: Any) -> Any:  # pragma: no cover
    """The VAE's normalised latents of (1, 3, H, W) pixels or (1, 3, F, H, W) frames."""
    sample = vae.encode(pixels).latent_dist.sample(generator=generator)
    if family == "zimage":
        return (sample - float(vae.config.shift_factor)) * float(vae.config.scaling_factor)
    mean = torch.tensor(vae.config.latents_mean, device=sample.device).view(1, -1, 1, 1, 1)
    std = torch.tensor(vae.config.latents_std, device=sample.device).view(1, -1, 1, 1, 1)
    return (sample - mean) / std


def build_cache(local: dict, rows: list, plan: dict, device: str, dtype: Any, torch: Any,
                seed: int) -> list[dict]:  # pragma: no cover - a model
    """Every example's latent and caption embedding, once: the text encoder on the CPU, then the VAE; both leave."""
    from PIL import Image

    from image_flow import _pixels, frame_count, read_frames

    family, size = plan["family"], int(plan["resolution"])
    tokens = int(plan.get("text_tokens") or 512)
    encoder = TextEncoder(local, family, torch, torch.bfloat16)
    texts = {caption: encoder.encode(caption, tokens) for caption in dict.fromkeys(caption for _, caption in rows)}
    del encoder
    work = _Workdir()
    try:
        vae = load_vae(local, family, torch, work).to(device, torch.float32).eval()
    finally:
        work.close()
    generator = torch.Generator(device=device).manual_seed(seed)
    frames_wanted = int(plan.get("frames") or 1)
    cache = []
    with torch.no_grad():
        for path, caption in rows:
            if plan.get("media") == "video":
                frames = read_frames(path, frames_wanted)
                count = frame_count(len(frames), frames_wanted, int(vae.config.scale_factor_temporal or 4))
                pixels = _pixels(frames[:count], size, torch).unsqueeze(0).to(device)
            else:
                with Image.open(path) as image:
                    pixels = _pixels([image.convert("RGB")], size, torch).unsqueeze(0).to(device)
            latent = latents(family, vae, pixels, generator, torch)
            cache.append({"latent": latent[0].to("cpu", dtype), "text": texts[caption].to("cpu", dtype)})
    del vae
    if device == "cuda":
        torch.cuda.empty_cache()
    return cache


def load_transformer(local: dict, plan: dict, dtype: Any, device: str, torch: Any) -> Any:  # pragma: no cover
    """The denoiser from its single file: fp8 storage when the plan says quantize fp8, GGUF kept quantised."""
    import diffusers

    work = _Workdir()
    try:
        config = local["configs"]["transformer"]
        options: dict[str, Any] = {"config": work.config("transformer", config), "torch_dtype": dtype,
                                   "local_files_only": True}
        if local.get("format") == "gguf":
            options["quantization_config"] = diffusers.GGUFQuantizationConfig(compute_dtype=dtype)
        model = getattr(diffusers, config["_class_name"]).from_single_file(local["transformer"], **options)
    finally:
        work.close()
    if plan.get("quantize") == "fp8":
        model.enable_layerwise_casting(storage_dtype=torch.float8_e4m3fn, compute_dtype=dtype)
    return model.to(device)


__all__ = ["TextEncoder", "build_cache", "dequantize", "latents", "load_transformer", "load_vae", "nvfp4",
           "unblock_scales"]
