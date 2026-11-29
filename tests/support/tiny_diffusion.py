"""
FEAT-15: a tiny Stable Diffusion (or SDXL) pipeline folder built locally for the image-run tests: random weights from
configurations (a 2-block UNet, a 2-block VAE, a 2-layer CLIP text encoder), a word-level tokenizer saved as a fast
tokenizer, the DDPM scheduler, model_index.json; and a folder of captioned images. Nothing is downloaded; it needs
torch + diffusers + transformers + tokenizers (the training Python), callers skip without them.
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
