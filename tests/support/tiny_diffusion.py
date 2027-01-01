"""
FEAT-15: a tiny Stable Diffusion (or SDXL) pipeline folder built locally for the image-run tests: random weights from
configurations (a 2-block UNet, a 2-block VAE, a 2-layer CLIP text encoder), a word-level tokenizer saved as a fast
tokenizer, the DDPM scheduler, model_index.json; and a folder of captioned images. Below, the same for a tiny Flux,
SD3 or Wan (video) pipeline and a folder of captioned GIF clips. Nothing is downloaded; it needs torch + diffusers +
transformers + tokenizers (the training Python), callers skip without them.
"""

from __future__ import annotations

import json
from pathlib import Path

WORDS = "a photo of sks red blue square circle on white background dog cat style painting".split()


def _tokenizer(folder: Path) -> None:
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast

    vocab = {token: index for index, token in enumerate(["<pad>", "<unk>", "<s>", "</s>", *WORDS])}
    core = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    core.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    PreTrainedTokenizerFast(tokenizer_object=core, unk_token="<unk>", pad_token="<pad>", bos_token="<s>",
                            eos_token="</s>", model_max_length=16).save_pretrained(folder)


def pipeline_folder(folder: Path, family: str = "sd", seed: int = 0) -> Path:
    import torch
    from diffusers import AutoencoderKL, DDPMScheduler, UNet2DConditionModel
    from transformers import CLIPTextConfig, CLIPTextModel, CLIPTextModelWithProjection

    torch.manual_seed(seed)
    folder = Path(folder)
    text_dim = 32
    text = CLIPTextConfig(vocab_size=64, hidden_size=text_dim, intermediate_size=64, num_hidden_layers=2,
                          num_attention_heads=2, max_position_embeddings=16, projection_dim=text_dim, eos_token_id=3,
                          pad_token_id=0, bos_token_id=2)
    CLIPTextModel(text).save_pretrained(folder / "text_encoder")
    _tokenizer(folder / "tokenizer")
    unet_options = dict(sample_size=8, in_channels=4, out_channels=4, layers_per_block=1,
                        block_out_channels=(32, 64), down_block_types=("CrossAttnDownBlock2D", "DownBlock2D"),
                        up_block_types=("UpBlock2D", "CrossAttnUpBlock2D"), cross_attention_dim=text_dim,
                        attention_head_dim=8, norm_num_groups=8)
    if family == "sdxl":
        CLIPTextModelWithProjection(text).save_pretrained(folder / "text_encoder_2")
        _tokenizer(folder / "tokenizer_2")
        unet_options.update(cross_attention_dim=2 * text_dim, addition_embed_type="text_time",
                            addition_time_embed_dim=8, projection_class_embeddings_input_dim=text_dim + 6 * 8)
    UNet2DConditionModel(**unet_options).save_pretrained(folder / "unet")
    AutoencoderKL(in_channels=3, out_channels=3, down_block_types=("DownEncoderBlock2D", "DownEncoderBlock2D"),
                  up_block_types=("UpDecoderBlock2D", "UpDecoderBlock2D"), block_out_channels=(16, 32),
                  latent_channels=4, norm_num_groups=8, sample_size=16).save_pretrained(folder / "vae")
    DDPMScheduler(num_train_timesteps=100, beta_schedule="scaled_linear").save_pretrained(folder / "scheduler")
    name = "StableDiffusionXLPipeline" if family == "sdxl" else "StableDiffusionPipeline"
    index = {"_class_name": name, "_diffusers_version": "0.30.0", "unet": ["diffusers", "UNet2DConditionModel"],
             "vae": ["diffusers", "AutoencoderKL"], "scheduler": ["diffusers", "DDPMScheduler"],
             "text_encoder": ["transformers", "CLIPTextModel"], "tokenizer": ["transformers", "PreTrainedTokenizerFast"]}
    if family == "sdxl":
        index.update(text_encoder_2=["transformers", "CLIPTextModelWithProjection"],
                     tokenizer_2=["transformers", "PreTrainedTokenizerFast"], force_zeros_for_empty_prompt=True)
    else:
        index.update(safety_checker=[None, None], feature_extractor=[None, None], requires_safety_checker=False)
    (folder / "model_index.json").write_text(json.dumps(index))
    return folder


def image_folder(folder: Path, count: int = 4) -> Path:
    """Red squares captioned "a photo of sks red square" (one .txt each) and a caption.txt fallback unused."""
    from PIL import Image, ImageDraw

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        image = Image.new("RGB", (40 + index, 32), (255, 255, 255))
        ImageDraw.Draw(image).rectangle((8, 6, 28, 26), fill=(220, 20, 20))
        image.save(folder / f"img{index}.png")
        (folder / f"img{index}.txt").write_text("a photo of sks red square", encoding="utf-8")
    return folder


# --------------------------------------------------------------------------- #
# FEAT-15: tiny transformer-denoiser pipelines (Flux, SD3, Wan video), random weights from configurations
# --------------------------------------------------------------------------- #

def _t5(folder: Path, d_model: int, umt5: bool = False) -> None:
    from transformers import T5Config, T5EncoderModel, UMT5Config, UMT5EncoderModel

    options = dict(vocab_size=64, d_model=d_model, d_kv=8, d_ff=64, num_layers=1, num_heads=2, pad_token_id=0,
                   eos_token_id=3, decoder_start_token_id=0, relative_attention_num_buckets=8)
    (UMT5EncoderModel(UMT5Config(**options)) if umt5 else T5EncoderModel(T5Config(**options))).save_pretrained(folder)


def _clip(folder: Path, projection: bool) -> None:
    from transformers import CLIPTextConfig, CLIPTextModel, CLIPTextModelWithProjection

    text = CLIPTextConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                          num_attention_heads=2, max_position_embeddings=16, projection_dim=32, eos_token_id=3,
                          pad_token_id=0, bos_token_id=2)
    (CLIPTextModelWithProjection(text) if projection else CLIPTextModel(text)).save_pretrained(folder)


def _image_vae(folder: Path, shift: float, scaling: float) -> None:
    from diffusers import AutoencoderKL

    AutoencoderKL(in_channels=3, out_channels=3, down_block_types=("DownEncoderBlock2D", "DownEncoderBlock2D"),
                  up_block_types=("UpDecoderBlock2D", "UpDecoderBlock2D"), block_out_channels=(16, 32),
                  latent_channels=4, norm_num_groups=8, sample_size=32, shift_factor=shift,
                  scaling_factor=scaling).save_pretrained(folder)


FAST = ["transformers", "PreTrainedTokenizerFast"]


def flow_pipeline_folder(folder: Path, family: str, seed: int = 0) -> Path:
    """A tiny FluxPipeline ("flux"), StableDiffusion3Pipeline ("sd3") or WanPipeline ("wan") folder: 32 px images
    (a VAE that halves the side; Wan's video VAE divides it by 8 and the frames by 4)."""
    import torch
    from diffusers import (AutoencoderKLWan, FlowMatchEulerDiscreteScheduler, FluxTransformer2DModel,
                           SD3Transformer2DModel, WanTransformer3DModel)

    torch.manual_seed(seed)
    folder = Path(folder)
    index: dict = {"_diffusers_version": "0.43.0", "scheduler": ["diffusers", "FlowMatchEulerDiscreteScheduler"]}
    if family == "flux":
        _clip(folder / "text_encoder", projection=False)
        _t5(folder / "text_encoder_2", 32)
        for name in ("tokenizer", "tokenizer_2"):
            _tokenizer(folder / name)
        FluxTransformer2DModel(patch_size=1, in_channels=16, num_layers=1, num_single_layers=1, attention_head_dim=16,
                               num_attention_heads=2, joint_attention_dim=32, pooled_projection_dim=32,
                               axes_dims_rope=(4, 6, 6)).save_pretrained(folder / "transformer")
        _image_vae(folder / "vae", 0.1, 0.4)
        FlowMatchEulerDiscreteScheduler(shift=3.0, use_dynamic_shifting=True).save_pretrained(folder / "scheduler")
        index.update(_class_name="FluxPipeline", text_encoder=["transformers", "CLIPTextModel"],
                     text_encoder_2=["transformers", "T5EncoderModel"], tokenizer=FAST, tokenizer_2=FAST,
                     transformer=["diffusers", "FluxTransformer2DModel"], vae=["diffusers", "AutoencoderKL"],
                     image_encoder=[None, None], feature_extractor=[None, None])
    elif family == "sd3":
        _clip(folder / "text_encoder", projection=True)
        _clip(folder / "text_encoder_2", projection=True)
        _t5(folder / "text_encoder_3", 64)
        for name in ("tokenizer", "tokenizer_2", "tokenizer_3"):
            _tokenizer(folder / name)
        SD3Transformer2DModel(sample_size=16, patch_size=2, in_channels=4, num_layers=1, attention_head_dim=8,
                              num_attention_heads=2, joint_attention_dim=64, caption_projection_dim=16,
                              pooled_projection_dim=64, out_channels=4,
                              pos_embed_max_size=16).save_pretrained(folder / "transformer")
        _image_vae(folder / "vae", 0.06, 1.5)
        FlowMatchEulerDiscreteScheduler(shift=3.0).save_pretrained(folder / "scheduler")
        index.update(_class_name="StableDiffusion3Pipeline",
                     text_encoder=["transformers", "CLIPTextModelWithProjection"],
                     text_encoder_2=["transformers", "CLIPTextModelWithProjection"],
                     text_encoder_3=["transformers", "T5EncoderModel"], tokenizer=FAST, tokenizer_2=FAST,
                     tokenizer_3=FAST, transformer=["diffusers", "SD3Transformer2DModel"],
                     vae=["diffusers", "AutoencoderKL"], image_encoder=[None, None], feature_extractor=[None, None])
    else:
        _t5(folder / "text_encoder", 32, umt5=True)
        _tokenizer(folder / "tokenizer")
        WanTransformer3DModel(patch_size=(1, 2, 2), num_attention_heads=2, attention_head_dim=12, in_channels=16,
                              out_channels=16, text_dim=32, freq_dim=256, ffn_dim=32, num_layers=2,
                              cross_attn_norm=True, qk_norm="rms_norm_across_heads",
                              rope_max_seq_len=32).save_pretrained(folder / "transformer")
        AutoencoderKLWan(base_dim=3, z_dim=16, dim_mult=[1, 1, 1, 1], num_res_blocks=1,
                         temperal_downsample=[False, True, True]).save_pretrained(folder / "vae")
        FlowMatchEulerDiscreteScheduler(shift=3.0).save_pretrained(folder / "scheduler")
        index.update(_class_name="WanPipeline", text_encoder=["transformers", "UMT5EncoderModel"], tokenizer=FAST,
                     transformer=["diffusers", "WanTransformer3DModel"], vae=["diffusers", "AutoencoderKLWan"])
    (folder / "model_index.json").write_text(json.dumps(index))
    return folder


def clip_folder(folder: Path, count: int = 3, frames: int = 6) -> Path:
    """Animated GIFs of a red square moving right, captioned "a photo of sks red square" (one .txt each)."""
    from PIL import Image, ImageDraw

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        images = []
        for frame in range(frames):
            image = Image.new("RGB", (40 + index, 32), (255, 255, 255))
            ImageDraw.Draw(image).rectangle((4 + 2 * frame, 6, 20 + 2 * frame, 26), fill=(220, 20, 20))
            images.append(image)
        images[0].save(folder / f"clip{index}.gif", save_all=True, append_images=images[1:], duration=62, loop=0)
        (folder / f"clip{index}.txt").write_text("a photo of sks red square", encoding="utf-8")
    return folder
