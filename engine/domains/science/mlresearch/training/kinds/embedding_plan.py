"""
The plan of an embedding run (pure: facts in, plan out; read_encoder reads the model folder, torch-free).

The model: a LOCAL sentence-embedding folder (sentence-transformers: modules.json / config_sentence_transformers.json,
or a Hugging Face encoder: BERT, XLM-RoBERTa, MPNet, NomicBERT, ModernBERT...). CarlEgid's own embedding model
(memory.embedding_model) runs in Ollama as a GGUF, which cannot be trained: its Hugging Face weights are named
(OLLAMA_SOURCES) with the download command, never downloaded.

The loss is the in-batch-negatives contrastive loss (every other positive of the batch is a negative; a triplet's
negative is added), which wants LARGE batches. When the wanted batch does not fit, the plan keeps the batch and
computes it in mini-batches with a gradient cache (Gao et al. 2021, "Scaling Deep Contrastive Learning Batch Size
under Memory Limited Setup"): the same loss as the large batch at the memory of the mini-batch, steps about a third
slower. Full fine-tuning when the weights, gradients and Adam states fit, else LoRA on the encoder (peft), merged
back at the end so the result is a plain sentence-embedding folder.

Memory: full = 16 bytes per parameter (fp32 weights, gradients, two Adam moments), LoRA = 2 (bf16 weights) + the
adapter's; activations with gradient checkpointing ~ ACT_FACTOR x sequences x tokens x hidden x layers bytes; plus
mlresearch.overhead_mb. Every number is a labelled estimate until a run on this machine measures it.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

MB = 1024 * 1024
ENCODER_TYPES = {"bert", "xlm-roberta", "roberta", "mpnet", "nomic_bert", "distilbert", "electra", "deberta-v2",
                 "modernbert", "camembert", "new", "gte"}
ST_MARKERS = ("modules.json", "config_sentence_transformers.json", "sentence_bert_config.json")
OLLAMA_SOURCES = {"bge-m3": "BAAI/bge-m3", "nomic-embed-text": "nomic-ai/nomic-embed-text-v1.5",
                  "mxbai-embed-large": "mixedbread-ai/mxbai-embed-large-v1",
                  "all-minilm": "sentence-transformers/all-MiniLM-L6-v2",
                  "snowflake-arctic-embed": "Snowflake/snowflake-arctic-embed-l",
                  "granite-embedding": "ibm-granite/granite-embedding-278m-multilingual",
                  "qwen3-embedding": "Qwen/Qwen3-Embedding-0.6B", "embeddinggemma": "google/embeddinggemma-300m"}
REQUIRED = ("torch", "transformers", "sentence-transformers")
WANTED_BATCH = 64                     # in-batch negatives: 63 per query
MINI_BATCHES = (32, 16, 8, 4, 2, 1)
MIN_TOKENS, DEFAULT_MAX_TOKENS = 64, 512
CHARS_PER_TOKEN = 3.5
ACT_FACTOR = 24                       # bytes per token x hidden x layer kept with checkpointing (estimate)
USABLE_SHARE = 0.90
LEARNING_RATE = {"full": 2e-5, "lora": 1e-4}
TORCH_DEVICE = {"cuda": "cuda", "hip": "cuda", "xpu": "xpu", "mps": "mps"}      # lora_hardware.py's backends


# --------------------------------------------------------------------------- #
# The model folder
# --------------------------------------------------------------------------- #

def _weights_bytes(folder: Path) -> int:
    found = list(folder.glob("*.safetensors")) or list(folder.glob("pytorch_model*.bin"))
    return sum(path.stat().st_size for path in found if path.is_file())


def read_encoder(path: Path) -> dict:
    """The facts of a local sentence-embedding folder; ValueError naming what is wrong with it."""
    folder = Path(path).expanduser()
    if not folder.is_dir():
        raise ValueError(f"{folder}: not a folder (embedding models are local folders, never downloaded)")
    try:
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"{folder}: no readable config.json (a Hugging Face / sentence-transformers folder)") from None
    marked = [name for name in ST_MARKERS if (folder / name).is_file()]
    model_type = str(config.get("model_type") or "")
    if not marked and model_type not in ENCODER_TYPES:
        raise ValueError(f"{folder}: {model_type or 'this model'} is not a sentence-embedding model (no "
                         "modules.json, not an encoder)")
    weights = _weights_bytes(folder)
    if not weights:
        raise ValueError(f"{folder}: no weights (*.safetensors / pytorch_model.bin)")
    dtype = str(config.get("torch_dtype") or config.get("dtype") or "float32")
    params = weights / (4 if "32" in dtype else 2)
    try:
        st = json.loads((folder / "sentence_bert_config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    hidden = int(config.get("hidden_size") or config.get("n_embd") or 768)
    return {"path": str(folder), "model_type": model_type, "sentence_transformers": bool(marked),
            "params_m": round(params / 1e6, 1), "hidden": hidden,
            "layers": int(config.get("num_hidden_layers") or config.get("n_layer") or 12),
            "max_tokens": int(st.get("max_seq_length") or config.get("max_position_embeddings") or 512),
            "weights_mb": round(weights / MB)}


def carlegid_model(settings) -> dict:
    """CarlEgid's own embedding model and where its trainable weights would come from (nothing is downloaded)."""
    name = str(getattr(getattr(settings, "memory", None), "embedding_model", "") or "")
    repo = OLLAMA_SOURCES.get(name.split(":")[0])
    row = {"name": name, "repo": repo or "", "local": ""}
    if repo:
        row["download"] = (f"huggingface-cli download {repo} --local-dir ~/models/hf/{repo.split('/')[-1]} "
                           "(only with your OK: CarlEgid never downloads it)")
    return row


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def _activations_mb(model: dict, sequences: int, tokens: int) -> float:
    return ACT_FACTOR * sequences * tokens * model["hidden"] * model["layers"] / MB


def _static_mb(model: dict, method: str, overhead_mb: float) -> float:
    params = model["params_m"] * 1e6
    per_param = 16 if method == "full" else 2
    adapter = 0 if method == "full" else params * 0.01 * 16            # ~1 % of the weights trained, Adam states
    return (params * per_param + adapter) / MB + overhead_mb


def _need_mb(model: dict, method: str, batch: int, tokens: int, columns: int, overhead_mb: float) -> int:
    return math.ceil(_static_mb(model, method, overhead_mb) + _activations_mb(model, batch * columns, tokens))


def best_gpu(hardware: dict) -> dict | None:
    """The GPU with the most free memory (None without an accelerator)."""
    gpus = hardware.get("gpus") or []
    return max(gpus, key=lambda gpu: gpu.get("free_mb") or 0) if hardware.get("accelerator") and gpus else None


def install_commands(python: str | None, missing: list[str]) -> list[str]:
    if not missing:
        return []
    if python is None:
        return ["conda create -n carlegid_train python=3.11 -y",
                f"conda run -n carlegid_train python -m pip install {' '.join(missing)}",
                "then set mlresearch.python (config/settings.local.yaml) to that environment's python"]
    return [f"{python} -m pip install {' '.join(missing)}"]


def plan(model: dict, data: dict, hardware: dict, python: str | None, packages: dict, *, epochs: int = 1,
         max_tokens: int = 0, seed: int = 42, keep_checkpoints: int = 2, overhead_mb: float = 900.0,
         learning_rate: float | None = None) -> dict:
    """The run's plan: method, loss, batch and mini-batch, tokens, memory and disk, or why it cannot run."""
    result = {"kind": "embedding", "ok": False, "reason": "", "method": "", "loss": "", "device": "cpu",
              "dtype": "fp32", "seq_len": 0, "batch_size": 0, "mini_batch": 0, "grad_accum": 1, "epochs": epochs,
              "learning_rate": learning_rate or 0.0, "seed": seed, "estimated_mb": 0, "estimated_disk_mb": 0,
              "budget_mb": 0, "install": [], "notes": [], "eval": {"held_out": data.get("held_out", 0),
                                                                  "source": data.get("held_out_source", "")}}
    columns = 3 if data.get("triplets") else 2
    wanted = math.ceil((data.get("p95_chars") or 0) / CHARS_PER_TOKEN)
    cap = min(model["max_tokens"], max_tokens or DEFAULT_MAX_TOKENS)
    tokens = max(MIN_TOKENS, min(cap, max(wanted, MIN_TOKENS)))
    result["seq_len"] = tokens
    if not data.get("train"):
        result["reason"] = "no training pairs: train.jsonl needs query / positive rows (or imported chats)"
        return result
    if data.get("held_out", 0) < 1:
        result["reason"] = "no held-out pairs to measure the retrieval before and after (add validation.jsonl)"
        return result
    missing = [name for name in REQUIRED if not packages.get(name)]
    gpu = best_gpu(hardware)
    budget = int(float(gpu["free_mb"]) * USABLE_SHARE) if gpu else int(hardware.get("ram_mb") or 0)
    result["budget_mb"] = budget
    if gpu:
        result["device"] = TORCH_DEVICE.get(hardware["accelerator"], "cuda")
        result["dtype"] = "bf16" if gpu.get("bf16") or (gpu.get("compute_capability") or 0) >= 8.0 else "fp16"
    choice = _choose(model, tokens, columns, budget, overhead_mb, max(2, min(WANTED_BATCH, int(data["train"]))))
    if choice is None:
        smallest = _need_mb(model, "lora", 1, tokens, columns, overhead_mb)
        result["reason"] = (f"not enough memory: even LoRA with a mini-batch of 1 needs about {smallest} MB, "
                            f"{budget} MB usable; use a smaller embedding model")
        return result
    method, batch, mini, need = choice
    if method == "lora" and not packages.get("peft"):
        missing.append("peft")
    result["install"] = install_commands(python, missing)
    if python is None:
        result["reason"] = "no Python environment with PyTorch found (mlresearch.python)"
    elif missing:
        result["reason"] = f"missing in {python}: {', '.join(missing)}"
    steps = math.ceil(data["train"] / batch) * max(1, epochs)
    checkpoint_mb = model["params_m"] * 1e6 * (12 if method == "full" else 2) / MB
    result.update(ok=not result["reason"], method=method, batch_size=batch, mini_batch=mini,
                  loss="cached_in_batch" if mini < batch else "in_batch",
                  learning_rate=learning_rate or LEARNING_RATE[method], estimated_mb=need, total_steps=steps,
                  estimated_disk_mb=math.ceil(keep_checkpoints * checkpoint_mb + model["params_m"] * 4e6 / MB))
    result["notes"] += _notes(model, data, method, batch, mini, gpu is None)
    return result


def _choose(model: dict, tokens: int, columns: int, budget: int, overhead_mb: float, batch: int):
    """(method, batch, mini-batch, MB): the wanted batch whole when it fits, else in the largest mini-batches that
    fit (the same in-batch negatives); full fine-tuning first, LoRA when even a mini-batch of 1 does not fit."""
    for method in ("full", "lora"):
        for mini in (batch, *[size for size in MINI_BATCHES if size < batch]):
            need = _need_mb(model, method, mini, tokens, columns, overhead_mb)
            if need <= budget:
                return method, batch, mini, need
    return None


def _notes(model: dict, data: dict, method: str, batch: int, mini: int, cpu: bool) -> list[str]:
    notes = []
    if mini < batch:
        notes.append(f"gradient cache: the loss of a batch of {batch} computed {mini} at a time (same result, "
                     "steps about a third slower)")
    if method == "lora":
        notes.append("LoRA on the encoder (full fine-tuning does not fit), merged into the model at the end")
    if data.get("held_out", 0) < 20:
        notes.append(f"only {data.get('held_out', 0)} held-out pairs: the before / after measure is noisy")
    if data.get("train", 0) < 500:
        notes.append(f"only {data['train']} training pairs: expect a small change")
    if not data.get("triplets"):
        notes.append("pairs only: the other positives of each batch are the negatives (triplets add hard ones)")
    if cpu:
        notes.append("no GPU: the run trains on the CPU (slow; small models only)")
    if not model.get("sentence_transformers"):
        notes.append("a plain encoder: mean pooling is added (a sentence-transformers folder keeps its own)")
    return notes
