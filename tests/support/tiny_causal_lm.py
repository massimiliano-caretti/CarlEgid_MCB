"""
A tiny causal LM built locally for the CPU tests of the fine-tuning worker (scripts/training): random weights from a
config (Llama or Qwen2 shape), a word-level tokenizer made from a fixed word list and a minimal chat template. Nothing
is downloaded; it needs torch + transformers + tokenizers (the training Python), callers skip without them.
"""

from __future__ import annotations

import json
from pathlib import Path

WORDS = ("hello world how are you fine thanks list the files run tests ok done error fix the bug in main read write "
         "open close file folder python code test pass fail yes no").split()
SPECIAL = ["<pad>", "<unk>", "<s>", "</s>", "<|user|>", "<|assistant|>", "<|system|>"]
TEMPLATE = ("{% for m in messages %}<|{{ m['role'] }}|> {{ m['content'] }} </s> {% endfor %}"
            "{% if add_generation_prompt %}<|assistant|> {% endif %}")


def tokenizer():
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast

    vocab = {token: index for index, token in enumerate(SPECIAL + list(dict.fromkeys(WORDS)))}
    core = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    core.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    fast = PreTrainedTokenizerFast(tokenizer_object=core, unk_token="<unk>", pad_token="<pad>", bos_token="<s>",
                                   eos_token="</s>", additional_special_tokens=SPECIAL[4:])
    fast.chat_template = TEMPLATE
    return fast


def model(kind: str = "llama", vocab: int = 64, hidden: int = 32, layers: int = 2, seed: int = 0, **extra):
    import torch
    from transformers import LlamaConfig, LlamaForCausalLM, Qwen2Config, Qwen2ForCausalLM

    torch.manual_seed(seed)
    config_class, model_class = {"llama": (LlamaConfig, LlamaForCausalLM), "qwen2": (Qwen2Config, Qwen2ForCausalLM)}[kind]
    config = config_class(vocab_size=vocab, hidden_size=hidden, intermediate_size=2 * hidden, num_hidden_layers=layers,
                          num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=256, **extra)
    return model_class(config)


def model_folder(folder: Path, kind: str = "llama") -> Path:
    """A saved tiny model + tokenizer: what AutoModelForCausalLM / AutoTokenizer load with local_files_only."""
    folder = Path(folder)
    words = tokenizer()
    built = model(kind, vocab=len(words))
    built.save_pretrained(folder)
    words.save_pretrained(folder)
    return folder


def conversations(count: int, seed: int = 0) -> list[dict]:
    import random

    rng = random.Random(seed)
    rows = []
    for index in range(count):
        user = " ".join(rng.choice(WORDS) for _ in range(rng.randint(2, 6)))
        answer = " ".join(rng.choice(WORDS) for _ in range(rng.randint(2, 9)))
        rows.append({"id": f"c{index}", "messages": [{"role": "user", "content": user},
                                                     {"role": "assistant", "content": answer}]})
    return rows


def write_dataset(folder: Path, train: int = 12, validation: int = 4) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, count, seed in (("train.jsonl", train, 1), ("validation.jsonl", validation, 2)):
        (folder / name).write_text("".join(json.dumps(row) + "\n" for row in conversations(count, seed)),
                                   encoding="utf-8")
    return folder


VISION_TEMPLATE = ("{% for m in messages %}<|{{ m['role'] }}|> {% if m['content'] is string %}{{ m['content'] }}"
                   "{% else %}{% for c in m['content'] %}{% if c['type'] == 'image' %}<image> {% else %}{{ c['text'] }} "
                   "{% endif %}{% endfor %}{% endif %} </s> {% endfor %}"
                   "{% if add_generation_prompt %}<|assistant|> {% endif %}")


def vision_model_folder(folder: Path, seed: int = 0) -> Path:
    """FEAT-10: a saved tiny LLaVA (a 1-layer CLIP tower on 28 x 28 images, the tiny Llama) and its processor."""
    import torch
    from transformers import (CLIPImageProcessor, CLIPVisionConfig, LlamaConfig, LlavaConfig,
                              LlavaForConditionalGeneration, LlavaProcessor)

    folder = Path(folder)
    words = tokenizer()
    words.add_tokens(["<image>"], special_tokens=True)
    torch.manual_seed(seed)
    vision = CLIPVisionConfig(hidden_size=16, intermediate_size=32, num_hidden_layers=1, num_attention_heads=2,
                              image_size=28, patch_size=14, projection_dim=16)
    text = LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=2,
                       num_key_value_heads=2, max_position_embeddings=256, initializer_range=0.3)  # a frozen head that
    # can still reach confident answers (at 0.02 its logits stay within about +-0.6: a loss floor near ln 33)
    config = LlavaConfig(vision_config=vision, text_config=text, image_token_index=words.convert_tokens_to_ids("<image>"),
                         vision_feature_layer=-1, vision_feature_select_strategy="full")
    LlavaForConditionalGeneration(config).save_pretrained(folder)
    images = CLIPImageProcessor(size={"shortest_edge": 28}, crop_size={"height": 28, "width": 28})
    LlavaProcessor(image_processor=images, tokenizer=words, patch_size=14, vision_feature_select_strategy="full",
                   chat_template=VISION_TEMPLATE, num_additional_image_tokens=1).save_pretrained(folder)
    return folder


def write_vision_dataset(folder: Path, train: int = 8, validation: int = 2) -> Path:
    """Red images answered "fine thanks", blue ones "error fail" (files inside the folder, named relative to it)."""
    from PIL import Image

    folder = Path(folder)
    (folder / "images").mkdir(parents=True, exist_ok=True)
    for name, colour in (("red.png", (220, 20, 20)), ("blue.png", (20, 20, 220))):
        Image.new("RGB", (40, 30), colour).save(folder / "images" / name)
    for name, count in (("train.jsonl", train), ("validation.jsonl", validation)):
        rows = []
        for index in range(count):
            red = index % 2 == 0
            rows.append({"image": f"images/{'red' if red else 'blue'}.png", "prompt": "hello",
                         "answer": "fine thanks" if red else "error fail"})
        (folder / name).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return folder
