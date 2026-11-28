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
