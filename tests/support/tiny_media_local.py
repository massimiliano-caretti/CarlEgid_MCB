"""
FEAT-15: tiny single-file bases in the ComfyUI layout for the image-run tests (media_local.py, image_local.py): random
weights from configurations, saved under the ORIGINAL tensor names the real files use (the inverse of diffusers'
single-file converters and of media_local.wan22_vae_key), the text encoders quantised as ComfyUI saves them (fp8 with
a scale per tensor; one NVFP4 tensor in the Qwen3, its block scales in the cuBLAS block layout).

  zimage_folder(folder)   split_files/{diffusion_models,text_encoders,vae}/ + tokenizer/ (a Qwen3-style chat
                          template): a 2-layer Z-Image (width 256, 2 heads of 128), a 2-layer Qwen3, the FLUX.1-style
                          AE (16 latent channels, LDM names)
  wan22_folder(folder)    a Q8_0 GGUF Wan 2.2 TI2V-style transformer (48 channels, width 256) at the top, a 2-layer
                          UMT5 (scaled fp8, its SentencePiece model inside as spiece_model), the Wan 2.2 VAE (residual,
                          patch 2, 48 latent channels, base 16)
Needs torch, diffusers, transformers, tokenizers, safetensors, gguf and sentencepiece (the training Python); callers
skip without them. Nothing is downloaded.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

WORDS = "a photo of sks red blue square circle on white background dog cat style painting".split()
CAPTION = "a photo of sks red square"
E2M1 = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0)


# --------------------------------------------------------------------------- #
# Quantisation as ComfyUI stores it
# --------------------------------------------------------------------------- #

def to_blocked(matrix):
    """(rows, cols) -> the cuBLAS block layout (128 x 4 tiles, each 32 x 16), padded to whole tiles."""
    import torch

    rows, cols = matrix.shape
    padded_rows, padded_cols = -(-rows // 128) * 128, -(-cols // 4) * 4
    padded = torch.zeros(padded_rows, padded_cols, dtype=matrix.dtype)
    padded[:rows, :cols] = matrix
    tiles = padded.view(padded_rows // 128, 128, padded_cols // 4, 4).permute(0, 2, 1, 3)
    return tiles.reshape(-1, 4, 32, 4).transpose(1, 2).reshape(padded_rows, padded_cols)


def fp8(weight):
    """(fp8 weight, its fp32 scale): weight ~ fp8 x scale."""
    import torch

    scale = weight.abs().max().clamp(min=1e-8) / 448.0
    return (weight / scale).to(torch.float8_e4m3fn), scale.float().reshape(())


def nvfp4(weight):
    """(packed bytes, fp8 block scales in the block layout, fp32 global scale): two e2m1 codes a byte, the first in
    the high nibble; a scale per 16 values."""
    import torch

    rows, cols = weight.shape
    global_scale = (weight.abs().max() / (448.0 * 6.0)).clamp(min=1e-12).float()
    blocks = weight.float().view(rows, cols // 16, 16)
    block_scale = (blocks.abs().amax(-1) / 6.0 / global_scale).to(torch.float8_e4m3fn)
    scaled = blocks / (block_scale.float() * global_scale).unsqueeze(-1).clamp(min=1e-12)
    table = torch.tensor(E2M1)
    codes = (scaled.abs().unsqueeze(-1) - table).abs().argmin(-1) + 8 * (scaled < 0).long()
    codes = codes.view(rows, cols).to(torch.uint8)
    packed = (codes[:, 0::2] << 4) | codes[:, 1::2]
    return packed, to_blocked(block_scale), global_scale.reshape(())


def _marker(text: str):
    import torch

    return torch.frombuffer(bytearray(json.dumps(text).encode() if not text.startswith("{") else text.encode()),
                            dtype=torch.uint8).clone()


# --------------------------------------------------------------------------- #
# Z-Image
# --------------------------------------------------------------------------- #

def zimage_original(state: dict) -> dict:
    """diffusers' ZImageTransformer2DModel names -> the original checkpoint's (qkv fused, out, q_norm / k_norm)."""
    import torch

    out = {}
    for name, value in state.items():
        new = name.replace("all_final_layer.2-1.", "final_layer.").replace("all_x_embedder.2-1.", "x_embedder.")
        new = new.replace(".attention.to_out.0.", ".attention.out.").replace(".attention.norm_k.", ".attention.k_norm.")
        out[new.replace(".attention.norm_q.", ".attention.q_norm.")] = value
    for name in [name for name in out if name.endswith(".attention.to_q.weight")]:
        stem = name[: -len(".to_q.weight")]
        out[f"{stem}.qkv.weight"] = torch.cat([out.pop(f"{stem}.to_q.weight"), out.pop(f"{stem}.to_k.weight"),
                                               out.pop(f"{stem}.to_v.weight")])
    return out


def ldm_vae(state: dict, levels: int) -> dict:
    """diffusers' AutoencoderKL names -> the LDM / FLUX.1 autoencoder's (what the real ae.safetensors uses)."""
    out = {}
    for name, value in state.items():
        new = re.sub(r"^encoder\.down_blocks\.(\d+)\.resnets\.(\d+)\.", r"encoder.down.\1.block.\2.", name)
        new = re.sub(r"^encoder\.down_blocks\.(\d+)\.downsamplers\.0\.conv\.", r"encoder.down.\1.downsample.conv.", new)
        match = re.match(r"^decoder\.up_blocks\.(\d+)\.(.*)$", new)
        if match:
            rest = re.sub(r"^resnets\.(\d+)\.", r"block.\1.", match.group(2)).replace("upsamplers.0.conv.",
                                                                                   "upsample.conv.")
            new = f"decoder.up.{levels - 1 - int(match.group(1))}.{rest}"
        new = re.sub(r"^(encoder|decoder)\.mid_block\.resnets\.(\d)\.",
                     lambda found: f"{found.group(1)}.mid.block_{int(found.group(2)) + 1}.", new)
        new = re.sub(r"^(encoder|decoder)\.mid_block\.attentions\.0\.", r"\1.mid.attn_1.", new)
        for old, replacement in ((".attn_1.group_norm.", ".attn_1.norm."), (".attn_1.to_q.", ".attn_1.q."),
                                 (".attn_1.to_k.", ".attn_1.k."), (".attn_1.to_v.", ".attn_1.v."),
                                 (".attn_1.to_out.0.", ".attn_1.proj_out."), (".conv_shortcut.", ".nin_shortcut."),
                                 ("conv_norm_out.", "norm_out.")):
            new = new.replace(old, replacement)
        if ".attn_1." in new and new.endswith(".weight") and value.ndim == 2:
            value = value[:, :, None, None]
        out[new] = value
    return out


def _qwen_tokenizer(folder: Path) -> None:
    from tokenizers import AddedToken, Tokenizer, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast

    specials = ["<|endoftext|>", "<|im_start|>", "<|im_end|>", "<think>", "</think>"]
    vocab = {token: index for index, token in enumerate([*specials, "<unk>", "user", "assistant", *WORDS])}
    core = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    core.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    core.add_special_tokens([AddedToken(token, special=True) for token in specials])
    template = ("{% for message in messages %}<|im_start|>{{ message['role'] }}\n{{ message['content'] }}<|im_end|>\n"
                "{% endfor %}{% if add_generation_prompt %}<|im_start|>assistant\n{% if enable_thinking is defined "
                "and enable_thinking is false %}<think>\n\n</think>\n\n{% endif %}{% endif %}")
    tokenizer = PreTrainedTokenizerFast(tokenizer_object=core, unk_token="<unk>", pad_token="<|endoftext|>",
                                        eos_token="<|im_end|>", model_max_length=64)
    tokenizer.chat_template = template
    tokenizer.save_pretrained(folder)
    config = folder / "tokenizer_config.json"                       # the template where the real one keeps it
    data = json.loads(config.read_text(encoding="utf-8"))
    data["chat_template"] = template
    config.write_text(json.dumps(data), encoding="utf-8")


def zimage_folder(folder: Path, seed: int = 0) -> Path:
    import torch
    from diffusers import AutoencoderKL, ZImageTransformer2DModel
    from safetensors.torch import save_file
    from transformers import Qwen3Config, Qwen3Model

    torch.manual_seed(seed)
    folder, split = Path(folder), Path(folder) / "split_files"
    for part in ("diffusion_models", "text_encoders", "vae"):
        (split / part).mkdir(parents=True, exist_ok=True)
    model = ZImageTransformer2DModel(all_patch_size=(2,), all_f_patch_size=(1,), in_channels=16, dim=256, n_layers=2,
                                     n_refiner_layers=1, n_heads=2, n_kv_heads=2, cap_feat_dim=32)
    save_file({name: value.to(torch.bfloat16).contiguous() for name, value in
               zimage_original(model.state_dict()).items()}, str(split / "diffusion_models" / "z_tiny_bf16.safetensors"))
    vae = AutoencoderKL(in_channels=3, out_channels=3, down_block_types=["DownEncoderBlock2D"] * 2,
                        up_block_types=["UpDecoderBlock2D"] * 2, block_out_channels=(32, 64), layers_per_block=2,
                        latent_channels=16, norm_num_groups=32, use_quant_conv=False, use_post_quant_conv=False)
    save_file({name: value.contiguous() for name, value in ldm_vae(vae.state_dict(), 2).items()},
              str(split / "vae" / "ae.safetensors"))
    text = Qwen3Model(Qwen3Config(hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=2,
                                  num_key_value_heads=1, head_dim=16, vocab_size=64, tie_word_embeddings=True))
    state: dict = {}
    for name, value in text.state_dict().items():
        name = f"model.{name}"
        stem = name[: -len(".weight")]
        if name.endswith("layers.1.self_attn.q_proj.weight"):
            packed, block, global_scale = nvfp4(value)
            state.update({name: packed, f"{stem}.weight_scale": block, f"{stem}.weight_scale_2": global_scale,
                          f"{stem}.comfy_quant": _marker('{"format": "nvfp4"}')})
        elif name.endswith("_proj.weight"):
            weight, scale = fp8(value)
            state.update({name: weight, f"{stem}.weight_scale": scale,
                          f"{stem}.comfy_quant": _marker('{"format": "float8_e4m3fn"}')})
        elif "rotary" not in name:
            state[name] = value.to(torch.bfloat16)
    save_file({name: value.contiguous() for name, value in state.items()},
              str(split / "text_encoders" / "qwen_tiny_fp8_mixed.safetensors"))
    _qwen_tokenizer(folder / "tokenizer")
    return folder


# --------------------------------------------------------------------------- #
# Wan 2.2
# --------------------------------------------------------------------------- #

WAN_PAIRS = (("condition_embedder.time_embedder.linear_1", "time_embedding.0"),
             ("condition_embedder.time_embedder.linear_2", "time_embedding.2"),
             ("condition_embedder.text_embedder.linear_1", "text_embedding.0"),
             ("condition_embedder.text_embedder.linear_2", "text_embedding.2"),
             ("condition_embedder.time_proj", "time_projection.1"), ("attn2", "cross_attn"), ("attn1", "self_attn"),
             (".to_out.0.", ".o."), (".to_q.", ".q."), (".to_k.", ".k."), (".to_v.", ".v."),
             ("proj_out", "head.head"), ("ffn.net.0.proj", "ffn.0"), ("ffn.net.2", "ffn.2"), (".norm2.", ".norm3."))


def wan_original(state: dict) -> dict:
    """diffusers' WanTransformer3DModel names -> the original checkpoint's."""
    out = {}
    for name, value in state.items():
        new = name
        for old, replacement in WAN_PAIRS:
            new = new.replace(old, replacement)
        new = "head.modulation" if new == "scale_shift_table" else new.replace(".scale_shift_table", ".modulation")
        out[new] = value
    return out


def wan22_vae_original(name: str, num_res_blocks: int = 2) -> str:
    """The inverse of media_local.wan22_vae_key."""
    residual = (("norm1.gamma", "residual.0.gamma"), ("conv1.", "residual.2."), ("norm2.gamma", "residual.3.gamma"),
                ("conv2.", "residual.6."), ("conv_shortcut.", "shortcut."))

    def block(rest: str) -> str:
        for old, new in residual:
            if rest.startswith(old):
                return new + rest[len(old):]
        return rest

    for old, new in (("quant_conv.", "conv1."), ("post_quant_conv.", "conv2.")):
        if name.startswith(old):
            return new + name[len(old):]
    side, _, rest = name.partition(".")
    for old, new in (("conv_in.", "conv1."), ("norm_out.", "head.0."), ("conv_out.", "head.2."),
                     ("mid_block.attentions.0.", "middle.1.")):
        if rest.startswith(old):
            return f"{side}.{new}{rest[len(old):]}"
    match = re.match(r"^mid_block\.resnets\.(\d)\.(.*)$", rest)
    if match:
        return f"{side}.middle.{2 * int(match.group(1))}.{block(match.group(2))}"
    match = re.match(r"^(down|up)_blocks\.(\d+)\.(resnets\.(\d+)\.|downsampler\.|upsampler\.)(.*)$", rest)
    if match:
        kind, outer, which, inner, tail = match.groups()
        stage = "downsamples" if kind == "down" else "upsamples"
        if inner is not None:
            return f"{side}.{stage}.{outer}.{stage}.{inner}.{block(tail)}"
        index = num_res_blocks if kind == "down" else num_res_blocks + 1
        return f"{side}.{stage}.{outer}.{stage}.{index}.{tail}"
    return name


def _spiece() -> bytes:
    import sentencepiece

    model = io.BytesIO()
    sentences = [" ".join(WORDS[index:] + WORDS[:index]) for index in range(len(WORDS))] * 4
    sentencepiece.SentencePieceTrainer.train(sentence_iterator=iter(sentences), model_writer=model, vocab_size=40,
                                             model_type="word", pad_id=0, eos_id=1, unk_id=2, bos_id=-1,
                                             hard_vocab_limit=False, character_coverage=1.0,
                                             minloglevel=2)
    return model.getvalue()


def _write_gguf(path: Path, state: dict) -> None:
    import gguf

    writer = gguf.GGUFWriter(str(path), "wan")
    for name, value in state.items():
        array = value.float().numpy()
        if array.ndim == 2 and array.shape[-1] % 32 == 0 and name.endswith(".weight"):
            writer.add_tensor(name, gguf.quants.quantize(array, gguf.GGMLQuantizationType.Q8_0),
                              raw_dtype=gguf.GGMLQuantizationType.Q8_0)
        else:
            writer.add_tensor(name, array)
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()


def wan22_folder(folder: Path, seed: int = 0) -> Path:
    import torch
    from diffusers import AutoencoderKLWan, WanTransformer3DModel
    from safetensors.torch import save_file
    from transformers import UMT5Config, UMT5EncoderModel

    from engine.domains.science.mlresearch.training.kinds import media_local

    torch.manual_seed(seed)
    folder, split = Path(folder), Path(folder) / "split_files"
    for part in ("text_encoders", "vae"):
        (split / part).mkdir(parents=True, exist_ok=True)
    model = WanTransformer3DModel(patch_size=(1, 2, 2), num_attention_heads=2, attention_head_dim=128, in_channels=48,
                                  out_channels=48, text_dim=32, freq_dim=256, ffn_dim=64, num_layers=2,
                                  cross_attn_norm=True, qk_norm="rms_norm_across_heads")
    _write_gguf(folder / "wan22-tiny-Q8_0.gguf", wan_original(model.state_dict()))
    vae = AutoencoderKLWan(base_dim=16, decoder_base_dim=16, z_dim=48, dim_mult=[1, 2, 4, 4], num_res_blocks=2,
                           temperal_downsample=[False, True, True], is_residual=True, in_channels=12, out_channels=12,
                           patch_size=2, scale_factor_spatial=16, latents_mean=media_local.WAN22_LATENTS_MEAN,
                           latents_std=media_local.WAN22_LATENTS_STD)
    save_file({wan22_vae_original(name): value.to(torch.float16).contiguous() for name, value in
               vae.state_dict().items()}, str(split / "vae" / "wan2.2_vae.safetensors"))
    text = UMT5EncoderModel(UMT5Config(vocab_size=64, d_model=32, d_kv=16, d_ff=64, num_layers=2, num_heads=2,
                                       relative_attention_num_buckets=8, dense_act_fn="gelu_pytorch_tanh",
                                       is_gated_act=True, feed_forward_proj="gated-gelu", pad_token_id=0,
                                       eos_token_id=1, decoder_start_token_id=0))
    state: dict = {"scaled_fp8": torch.zeros(2, dtype=torch.float8_e4m3fn),
                   "spiece_model": torch.frombuffer(bytearray(_spiece()), dtype=torch.uint8).clone()}
    for name, value in text.state_dict().items():
        if name == "encoder.embed_tokens.weight":
            continue                                               # the real file keeps only shared.weight
        if value.ndim == 2 and re.search(r"\.(q|k|v|o|wi_0|wi_1|wo)\.weight$", name):
            weight, scale = fp8(value)
            state.update({name: weight, name.replace(".weight", ".scale_weight"): scale})
        else:
            state[name] = value.to(torch.float16)
    save_file({name: value.contiguous() for name, value in state.items()},
              str(split / "text_encoders" / "umt5_tiny_fp8_scaled.safetensors"))
    return folder


__all__ = ["CAPTION", "fp8", "ldm_vae", "nvfp4", "to_blocked", "wan22_folder", "wan22_vae_original", "wan_original",
           "zimage_folder", "zimage_original"]
