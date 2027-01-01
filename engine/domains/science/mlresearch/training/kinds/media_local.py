"""
FEAT-15: an image or video base kept as single files (the ComfyUI layout), not as a diffusers folder: what it is,
read from the files' headers only (the standard library: the training Python imports this module too; no weight is
read here).

The layout: a folder with diffusion_models/, text_encoders/ and vae/ (directly or under split_files/), or the
denoiser as one .gguf / .safetensors file at the top beside them. The family is told by the denoiser's tensor names:
  zimage   Z-Image (Turbo): a 6.2B single-stream transformer (ZImageTransformer2DModel), a Qwen3-4B text encoder
           (its hidden states, second to last layer), the FLUX.1 VAE (16 latent channels); diffusers ZImagePipeline
  wan22    Wan 2.2 TI2V-5B text-to-video: a 5.0B 3D transformer (WanTransformer3DModel, 48 latent channels), the
           UMT5-XXL encoder, the Wan 2.2 VAE (16 x spatial, 4 x temporal, patch 2); diffusers WanPipeline
  flux3    FLUX 3 Image Klein: recognised and refused with its reason (FLUX3_REASON)
The configurations diffusers / transformers need are inferred from the tensor shapes (nothing is downloaded): the
denoiser's (transformer_config), the VAE's (vae_config) and the text encoder's (text_config). The text encoders come
quantised as ComfyUI saves them (fp8 with a scale per tensor; a few NVFP4 tensors): image_local.py dequantises them
to 16 bits on the CPU, where they encode the captions once.

  read_local(folder)     the facts of read_pipeline (image_data.py) plus "local": the files and the configurations;
                         ValueError when the folder holds no single-file base trained here
  wan22_vae_key(name)    the diffusers name of a Wan 2.2 VAE tensor (diffusers 0.43 converts only Wan 2.1's)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training.kinds import single_file

MB = 1024 * 1024
LOCAL_FAMILIES = ("zimage", "wan22")
SUFFIXES = (".safetensors", ".gguf")
PREFIX = "model.diffusion_model."
NATIVE = {"zimage": 1024, "wan22": 704}                 # Z-Image: 1024 px; Wan 2.2 TI2V: 1280 x 704 (square: 704)
NATIVE_FRAMES = {"zimage": 1, "wan22": 121}             # Wan 2.2 TI2V: 121 frames (4k + 1) at 24 fps
SHIFT = {"zimage": 3.0, "wan22": 5.0}                    # the schedulers' static shift (Z-Image-Turbo 3, Wan 2.2 5)
TEXT_TOKENS = {"zimage": 512, "wan22": 512}
FLUX1_VAE = {"scaling_factor": 0.3611, "shift_factor": 0.1159}     # the FLUX.1 autoencoder Z-Image uses
# Wan 2.2's VAE: the per-channel mean and standard deviation of its 48 latent channels (from the model's release)
WAN22_LATENTS_MEAN = [
    -0.2289, -0.0052, -0.1323, -0.2339, -0.2799, 0.0174, 0.1838, 0.1557, -0.1382, 0.0542, 0.2813, 0.0891,
    0.1570, -0.0098, 0.0375, -0.1825, -0.2246, -0.1207, -0.0698, 0.5109, 0.2665, -0.2108, -0.2158, 0.2502,
    -0.2055, -0.0322, 0.1109, 0.1567, -0.0729, 0.0899, -0.2799, -0.1230, -0.0313, -0.1649, 0.0117, 0.0723,
    -0.2839, -0.2083, -0.0520, 0.3748, 0.0152, 0.1957, 0.1433, -0.2944, 0.3573, -0.0548, -0.1681, -0.0667]
WAN22_LATENTS_STD = [
    0.4765, 1.0364, 0.4514, 1.1677, 0.5313, 0.4990, 0.4818, 0.5013, 0.8158, 1.0344, 0.5894, 1.0901,
    0.6885, 0.6165, 0.8454, 0.4978, 0.5759, 0.3523, 0.7135, 0.6804, 0.5833, 1.4146, 0.8986, 0.5659,
    0.7069, 0.5338, 0.4889, 0.4917, 0.4069, 0.4999, 0.6866, 0.4093, 0.5709, 0.6065, 0.6415, 0.4944,
    0.5726, 1.2042, 0.5458, 1.6887, 0.3971, 1.0600, 0.3943, 0.5537, 0.5444, 0.4089, 0.7468, 0.7744]
FLUX3_REASON = (
    "FLUX 3 Image Klein is not trained here: diffusers 0.43 has no single-file loader for its VAE "
    "(AutoencoderKLFlux2) and only modular pipelines for it, and this checkpoint is the 16-step distilled one "
    "(a flow-map model), for which diffusers ships no LoRA training recipe; its undistilled base is not on this "
    "computer")
QWEN3_TOKENIZER = re.compile(r"^qwen3[-_]", re.IGNORECASE)        # Qwen3 (not Qwen3.5: another vocabulary)


def _strip(tensors: dict) -> dict:
    return {name[len(PREFIX):] if name.startswith(PREFIX) else name: value for name, value in tensors.items()}


def _shape(tensors: dict, name: str) -> tuple[int, ...]:
    return tuple(tensors[name][1])


def _count(tensors: dict, prefix: str) -> int:
    pattern = re.compile(rf"^{re.escape(prefix)}\.(\d+)\.")
    found = {int(match.group(1)) for name in tensors for match in [pattern.match(name)] if match}
    return max(found) + 1 if found else 0


def identify(tensors: dict, metadata: dict | None = None) -> str | None:
    """The family of a denoiser's tensors (names without the ComfyUI prefix), None when it is not one of them."""
    names = set(_strip(tensors))
    if "cap_embedder.1.weight" in names and "x_embedder.weight" in names:
        return "zimage"
    if "patch_embedding.weight" in names and "head.head.weight" in names:
        return "wan22" if _shape(_strip(tensors), "patch_embedding.weight")[1] == 48 else "wan21"
    if "txt_in.weight" in names and any(name.startswith(("content_mode_blocks.", "txt_mode_blocks.")) for name in names):
        return "flux3"
    if str((metadata or {}).get("model") or "").startswith("f3-"):
        return "flux3"
    return None


def params(tensors: dict, packed: tuple[str, ...] = ()) -> int:
    """The parameters of a file's tensors (an NVFP4 weight stores two per byte: its names in `packed`)."""
    total = 0
    for name, (_, shape) in tensors.items():
        count = 1
        for size in shape:
            count *= int(size)
        total += count * (2 if name in packed else 1)
    return total


def transformer_config(family: str, tensors: dict) -> dict[str, Any]:
    """The diffusers configuration of the denoiser, from its shapes (what from_single_file reads offline)."""
    tensors = _strip(tensors)
    if family == "zimage":
        dim, patch_in = _shape(tensors, "x_embedder.weight")
        head_dim = _shape(tensors, "layers.0.attention.q_norm.weight")[0]
        return {"_class_name": "ZImageTransformer2DModel", "all_patch_size": [2], "all_f_patch_size": [1],
                "in_channels": patch_in // 4, "dim": dim, "n_layers": _count(tensors, "layers"),
                "n_refiner_layers": _count(tensors, "noise_refiner"), "n_heads": dim // head_dim,
                "n_kv_heads": dim // head_dim, "cap_feat_dim": _shape(tensors, "cap_embedder.1.weight")[1]}
    if family == "wan22":
        dim, channels, *patch = _shape(tensors, "patch_embedding.weight")
        cells = 1
        for size in patch:
            cells *= size
        return {"_class_name": "WanTransformer3DModel", "patch_size": list(patch), "num_attention_heads": dim // 128,
                "attention_head_dim": 128, "in_channels": channels,
                "out_channels": _shape(tensors, "head.head.weight")[0] // cells,
                "text_dim": _shape(tensors, "text_embedding.0.weight")[1],
                "freq_dim": _shape(tensors, "time_embedding.0.weight")[1],
                "ffn_dim": _shape(tensors, "blocks.0.ffn.0.weight")[0], "num_layers": _count(tensors, "blocks"),
                "cross_attn_norm": "blocks.0.norm3.weight" in tensors, "qk_norm": "rms_norm_across_heads",
                "eps": 1e-6, "image_dim": None, "added_kv_proj_dim": None, "rope_max_seq_len": 1024}
    raise ValueError(f"{family}: no single-file configuration")


def vae_config(family: str, tensors: dict) -> dict[str, Any]:
    if family == "zimage":
        levels = _count(tensors, "encoder.down")
        channels = [_shape(tensors, f"encoder.down.{level}.block.0.conv1.weight")[0] for level in range(levels)]
        latent = _shape(tensors, "encoder.conv_out.weight")[0] // 2
        if latent != 16 or "encoder.quant_conv.weight" in tensors or "quant_conv.weight" in tensors:
            raise ValueError("the VAE beside a Z-Image model is the FLUX.1 autoencoder (16 latent channels, no "
                             "quant conv); this one is not")
        return {"_class_name": "AutoencoderKL", "in_channels": 3, "out_channels": 3,
                "down_block_types": ["DownEncoderBlock2D"] * levels, "up_block_types": ["UpDecoderBlock2D"] * levels,
                "block_out_channels": channels, "layers_per_block": 2, "act_fn": "silu", "latent_channels": latent,
                "norm_num_groups": 32, "sample_size": 1024, "use_quant_conv": False, "use_post_quant_conv": False,
                "force_upcast": True, **FLUX1_VAE}
    if family == "wan22":
        if "encoder.downsamples.0.downsamples.0.residual.0.gamma" not in tensors:
            raise ValueError("the VAE beside a Wan 2.2 TI2V model is the Wan 2.2 VAE (residual blocks); this one is "
                             "not")
        base, inputs = _shape(tensors, "encoder.conv1.weight")[:2]
        latent = _shape(tensors, "conv2.weight")[0]
        patch = 2 if inputs == 12 else 1
        return {"_class_name": "AutoencoderKLWan", "base_dim": base,
                "decoder_base_dim": _shape(tensors, "decoder.head.2.weight")[1], "z_dim": latent,
                "dim_mult": [1, 2, 4, 4], "num_res_blocks": 2, "attn_scales": [],
                "temperal_downsample": [False, True, True], "dropout": 0.0, "is_residual": True,
                "in_channels": inputs, "out_channels": _shape(tensors, "decoder.head.2.weight")[0],
                "patch_size": patch, "scale_factor_temporal": 4, "scale_factor_spatial": 8 * patch,
                "latents_mean": WAN22_LATENTS_MEAN[:latent], "latents_std": WAN22_LATENTS_STD[:latent]}
    raise ValueError(f"{family}: no VAE configuration")


def text_config(family: str, tensors: dict) -> dict[str, Any]:
    """The text encoder's transformers configuration (Qwen3 for Z-Image, UMT5 for Wan 2.2), from its shapes."""
    if family == "zimage":
        vocab, hidden = _shape(tensors, "model.embed_tokens.weight")
        head_dim = _shape(tensors, "model.layers.0.self_attn.q_norm.weight")[0]
        return {"model_type": "qwen3", "hidden_size": hidden, "vocab_size": vocab,
                "intermediate_size": _shape(tensors, "model.layers.0.mlp.gate_proj.weight")[0],
                "num_hidden_layers": _count(tensors, "model.layers"), "head_dim": head_dim,
                "num_attention_heads": _shape(tensors, "model.layers.0.self_attn.q_proj.weight")[0] // head_dim,
                "num_key_value_heads": _shape(tensors, "model.layers.0.self_attn.k_proj.weight")[0] // head_dim,
                "rms_norm_eps": 1e-6, "rope_theta": 1000000.0, "max_position_embeddings": 40960,
                "tie_word_embeddings": True}
    if family == "wan22":
        vocab, hidden = _shape(tensors, "shared.weight")
        buckets, heads = _shape(tensors, "encoder.block.0.layer.0.SelfAttention.relative_attention_bias.weight")
        return {"model_type": "umt5", "vocab_size": vocab, "d_model": hidden, "num_heads": heads,
                "d_kv": _shape(tensors, "encoder.block.0.layer.0.SelfAttention.q.weight")[0] // heads,
                "d_ff": _shape(tensors, "encoder.block.0.layer.1.DenseReluDense.wi_0.weight")[0],
                "num_layers": _count(tensors, "encoder.block"), "relative_attention_num_buckets": buckets,
                "dense_act_fn": "gelu_pytorch_tanh", "is_gated_act": True, "feed_forward_proj": "gated-gelu",
                "layer_norm_epsilon": 1e-6, "pad_token_id": 0, "eos_token_id": 1, "decoder_start_token_id": 0}
    raise ValueError(f"{family}: no text encoder configuration")


_WAN22_RESIDUAL = {"residual.0.gamma": "norm1.gamma", "residual.2.": "conv1.", "residual.3.gamma": "norm2.gamma",
                   "residual.6.": "conv2.", "shortcut.": "conv_shortcut."}


def _wan22_block(rest: str) -> str:
    for old, new in _WAN22_RESIDUAL.items():
        if rest.startswith(old):
            return new + rest[len(old):]
    return rest


def wan22_vae_key(name: str, num_res_blocks: int = 2) -> str:
    """A Wan 2.2 VAE tensor's diffusers name (AutoencoderKLWan, is_residual): the original nests its stages
    (encoder.downsamples.I.downsamples.J, J < num_res_blocks a residual block, then the resample)."""
    fixed = {"conv1.": "quant_conv.", "conv2.": "post_quant_conv."}
    for old, new in fixed.items():
        if name.startswith(old):
            return new + name[len(old):]
    match = re.match(r"^(encoder|decoder)\.(.*)$", name)
    if not match:
        return name
    side, rest = match.groups()
    if rest.startswith("conv1."):
        return f"{side}.conv_in.{rest[len('conv1.'):]}"
    if rest.startswith("head.0."):
        return f"{side}.norm_out.{rest[len('head.0.'):]}"
    if rest.startswith("head.2."):
        return f"{side}.conv_out.{rest[len('head.2.'):]}"
    middle = re.match(r"^middle\.(\d)\.(.*)$", rest)
    if middle:
        index, tail = int(middle.group(1)), middle.group(2)
        if index == 1:
            return f"{side}.mid_block.attentions.0.{tail}"
        return f"{side}.mid_block.resnets.{index // 2}.{_wan22_block(tail)}"
    stage = re.match(r"^(downsamples|upsamples)\.(\d+)\.(?:downsamples|upsamples)\.(\d+)\.(.*)$", rest)
    if stage:
        kind, outer, inner, tail = stage.group(1), int(stage.group(2)), int(stage.group(3)), stage.group(4)
        blocks = "down_blocks" if kind == "downsamples" else "up_blocks"
        resnets = num_res_blocks if kind == "downsamples" else num_res_blocks + 1
        if inner < resnets:
            return f"{side}.{blocks}.{outer}.resnets.{inner}.{_wan22_block(tail)}"
        return f"{side}.{blocks}.{outer}.{'downsampler' if kind == 'downsamples' else 'upsampler'}.{tail}"
    return name


def _candidates(folder: Path) -> dict[str, list[Path]]:
    roots = [folder, folder / "split_files"]
    found: dict[str, list[Path]] = {"transformer": [], "text_encoder": [], "vae": []}
    for root in [root for root in roots if root.is_dir()]:
        for part, key in (("diffusion_models", "transformer"), ("text_encoders", "text_encoder"), ("vae", "vae")):
            if (root / part).is_dir():
                found[key] += sorted(path for path in (root / part).iterdir() if path.suffix.lower() in SUFFIXES)
        found["transformer"] += sorted(path for path in root.iterdir()
                                       if path.is_file() and path.suffix.lower() in SUFFIXES)
    return found


def _tokenizer(folder: Path, family: str) -> str:
    """Z-Image's tokenizer: a Qwen3 tokenizer with its chat template (a tokenizer/ folder beside the files, else a
    Qwen3 model folder beside this one, else the Hugging Face cache); "" when there is none."""
    if family != "zimage":
        return ""
    places = [folder / "tokenizer"]
    for parent in (folder.parent, folder.parent.parent):
        if parent.is_dir():
            places += sorted(path for path in parent.iterdir() if QWEN3_TOKENIZER.match(path.name))
    cache = Path.home() / ".cache" / "huggingface" / "hub"
    if cache.is_dir():
        for repo in sorted(cache.glob("models--Qwen--Qwen3-*")):
            places += sorted((repo / "snapshots").glob("*")) if (repo / "snapshots").is_dir() else []
    for place in places:
        templates = [place / "tokenizer_config.json", place / "chat_template.jinja"]
        if (place / "tokenizer.json").is_file() and templates[0].is_file() and any(
                path.is_file() and "enable_thinking" in path.read_text(encoding="utf-8", errors="replace")
                for path in templates):
            return str(place)
    return ""


def _nvfp4(tensors: dict) -> tuple[str, ...]:
    return tuple(name for name, (dtype, _) in tensors.items() if name.endswith(".weight") and dtype == "U8")


def read_local(folder: str | Path) -> dict[str, Any]:
    """The facts of a single-file base (the same keys as image_data.read_pipeline, plus "local")."""
    folder = Path(folder)
    found = _candidates(folder)
    denoiser = family = None
    tensors: dict = {}
    for path in found["transformer"]:
        try:
            tensors, metadata = single_file.header(path)
        except (OSError, ValueError):
            continue
        family = identify(tensors, metadata)
        if family:
            denoiser = path
            break
    if denoiser is None or family is None:
        raise ValueError(f"{folder}: not a diffusers folder (model_index.json missing) nor a single-file Z-Image or "
                         "Wan 2.2 base (diffusion_models/, text_encoders/, vae/)")
    if family == "flux3":
        raise ValueError(FLUX3_REASON)
    if family == "wan21":
        raise ValueError("a single-file Wan 2.1 model: use its diffusers folder (model_index.json), trained as wan")
    parts: dict[str, Any] = {"transformer": str(denoiser)}
    configs: dict[str, Any] = {"transformer": transformer_config(family, tensors)}
    text_params = 0
    for key, reader in (("vae", vae_config), ("text_encoder", text_config)):
        for path in found[key]:
            try:
                own, _ = single_file.header(path)
                configs[key] = reader(family, _strip(own))
            except (OSError, ValueError, KeyError):
                continue
            parts[key] = str(path)
            if key == "text_encoder":
                text_params = params({name: value for name, value in own.items()
                                      if not name.endswith(("_scale", "_scale_2", "scale_weight", "comfy_quant",
                                                            "scaled_fp8", "spiece_model"))}, _nvfp4(own))
            break
        else:
            raise ValueError(f"{folder}: no {key.replace('_', ' ')} for {family} beside {denoiser.name} "
                             f"({'vae' if key == 'vae' else 'text_encoders'}/)")
    tokenizer = _tokenizer(folder, family)
    if family == "zimage" and not tokenizer:
        raise ValueError("Z-Image needs a Qwen3 tokenizer (tokenizer.json + tokenizer_config.json with its chat "
                         f"template): put one in {folder / 'tokenizer'}")
    count = params(_strip(tensors))
    layers = configs["transformer"].get("n_layers") or configs["transformer"].get("num_layers") or 1
    gguf = denoiser.suffix.lower() == ".gguf"
    file_mb = denoiser.stat().st_size / MB
    vae = configs["vae"]
    scale = int(vae.get("scale_factor_spatial") or 2 ** (len(vae.get("block_out_channels") or [1, 2, 3, 4]) - 1))
    return {"path": str(folder), "family": family, "pipeline": "ZImagePipeline" if family == "zimage" else
            "WanPipeline", "media": "video" if family == "wan22" else "image", "params_m": round(count / 1e6, 1),
            "resolution": NATIVE[family], "latent_scale": scale, "temporal_scale": 4, "frames": NATIVE_FRAMES[family],
            "prediction": "flow", "denoiser": "transformer", "text_encoders": ["text_encoder"],
            "text_mb": round(text_params * 2 / MB, 1), "text_tokens": TEXT_TOKENS[family], "guidance": False,
            "shift": SHIFT[family], "dynamic_shift": False,
            "local": {**parts, "tokenizer": tokenizer, "format": "gguf" if gguf else "safetensors",
                      "file_mb": round(file_mb, 1), "block_mb": round(count * 2 / layers / MB, 1),
                      "configs": configs}}


def save_config(config: dict, folder: str | Path) -> Path:
    """config.json in `folder` (what from_single_file reads as `config=`)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.json").write_text(json.dumps(config, indent=1), encoding="utf-8")
    return folder


__all__ = ["FLUX3_REASON", "LOCAL_FAMILIES", "identify", "read_local", "save_config", "text_config",
           "transformer_config", "vae_config", "wan22_vae_key"]
