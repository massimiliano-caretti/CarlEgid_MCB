"""
Operation catalogues of the AI / ML Research tools (ml_stats, ml_arch, ml_budget, ml_inspect, ml_data, ml_runs, ml_log,
ml_train, ml_hub), read by the strict argument check and by find_tools (engine/tools/framework/operations.py). Every
key and default is the one the tool's run() reads; the operations read the keys of `args` they know and ignore the
others, so the schemas stay open. Defaults read from settings (mlresearch.*) are declared with the shipped value.
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import obj
from engine.domains.science.mlresearch.budget import DTYPE_BYTES
from engine.domains.science.mlresearch.training import hyperparams
from engine.tools.framework.operations import OperationSpec

NUMBERS = {"type": "array", "items": {"type": "number"}}
STRINGS = {"type": "array", "items": {"type": "string"}}


def num(description: str, **extra) -> dict:
    return {"type": "number", "description": description, **extra}


def integer(description: str, **extra) -> dict:
    return {"type": "integer", "description": description, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def flag(description: str, default: bool) -> dict:
    return {"type": "boolean", "description": description, "default": default}


ALPHA = num("Significance level of the tests (setting mlresearch.alpha)", default=0.05, minimum=0, maximum=1)
CONFIDENCE = num("Confidence level of the intervals (setting mlresearch.confidence)", default=0.95, minimum=0,
                 maximum=1)
RESAMPLES = integer("Bootstrap / permutation draws (setting mlresearch.bootstrap_resamples)", default=10000, minimum=1)

# --------------------------------------------------------------------------- #
# ml_stats
# --------------------------------------------------------------------------- #

PAIR = {"a": {**NUMBERS, "description": "Metric of method A, one value per seed"},
        "b": {**NUMBERS, "description": "Metric of method B, one value per seed"},
        "alpha": ALPHA, "confidence": CONFIDENCE, "resamples": RESAMPLES,
        "seed": integer("Seed of the resampling generator (reproducible)", default=12345),
        "names": {**STRINGS, "description": "Names of A and B in the report", "default": ["A", "B"]}}

STATS_SPECS = {
    "seeds": OperationSpec("Mean, sd, standard error and Student-t CI of one metric over the seeds", obj({
        "values": {**NUMBERS, "minItems": 2, "description": "The metric, one value per seed (at least 2)"},
        "confidence": CONFIDENCE}, ("values",))),
    "paired": OperationSpec("Same seeds / folds: paired t, Wilcoxon signed-rank (exact up to 50 pairs), sign-flip "
                            "permutation, bootstrap CI of a - b, Cohen's dz",
                            obj({**PAIR, "a": {**PAIR["a"], "description": "Metric of method A per seed (same seeds "
                                                                           "and order as b)"}}, ("a", "b"))),
    "unpaired": OperationSpec("Independent samples: Welch t, permutation test, bootstrap CI, Cohen's d",
                              obj(PAIR, ("a", "b"))),
    "compare": OperationSpec("Every method against a baseline (paired when the seed counts match), Holm-corrected",
                             obj({"methods": {"type": "object", "additionalProperties": NUMBERS,
                                              "description": "{method name: [metric per seed]}"},
                                  "baseline": text("Name of the baseline method (a key of methods)"),
                                  "paired": flag("Pair by seed when both have the same number of values", True),
                                  "alpha": ALPHA, "confidence": CONFIDENCE, "resamples": RESAMPLES},
                                 ("methods", "baseline"))),
    "seeds_needed": OperationSpec("Seeds (pairs) a paired t test needs to detect a difference with a given power",
                                  obj({"sd_difference": num("Standard deviation of the paired differences",
                                                            exclusiveMinimum=0),
                                       "delta": num("Difference to detect (non-zero)"), "alpha": ALPHA,
                                       "power": num("Wanted power", default=0.8, minimum=0, maximum=1)},
                                      ("sd_difference", "delta"))),
}

# --------------------------------------------------------------------------- #
# ml_arch
# --------------------------------------------------------------------------- #

LAYER_TYPES = ["linear", "dense", "conv1d", "conv2d", "maxpool", "avgpool", "maxpool1d", "avgpool1d", "maxpool2d",
               "avgpool2d", "global_avgpool", "flatten", "batchnorm", "layernorm", "rmsnorm", "relu", "gelu", "silu",
               "tanh", "sigmoid", "softmax", "dropout", "identity", "leakyrelu", "embedding", "attention",
               "linear_attention", "mlp", "transformer_block", "ssm", "lstm", "gru", "lm_head", "residual", "repeat"]
LAYER = {"type": "object", "required": ["type"], "description": (
    "One layer and its keys: linear (out, bias); conv1d / conv2d (out, kernel, stride, padding, dilation, groups, "
    "bias); max/avgpool (kernel, stride, padding); embedding (vocab, dim); attention (heads, kv_heads, causal); "
    "linear_attention (heads); mlp (hidden or ratio, gated); transformer_block (heads, kv_heads, hidden or ratio, "
    "gated, causal); ssm (state, expand); lstm / gru (hidden, layers); lm_head (vocab, tied); residual (layers); "
    "repeat (times, layers)"),
    "properties": {"type": text("Layer type", enum=LAYER_TYPES)}}
DESCRIPTION = {"type": "object", "required": ["input", "layers"], "description": "Model description", "properties": {
    "input": {"type": ["array", "object"], "items": {"type": "integer"},
              "description": "Input shape: [C, H, W] / [C, L] / [features], or {seq_len, dim} for a token sequence "
                             "(no dim: token ids, an embedding comes next)"},
    "layers": {"type": "array", "items": LAYER, "description": "The layers in order"}}}
ARCH_SOURCE = {"description": DESCRIPTION,
               "path": text("A .json / .yaml model description file (instead of description)")}

ARCH_SPECS = {
    "analyse": OperationSpec("Layer table: output shapes, params, MACs / FLOPs, activations, receptive field", obj({
        **ARCH_SOURCE, "seq_len": integer("Sequence length (overrides input.seq_len)")})),
    "scaling": OperationSpec("FLOPs and activations at several sequence lengths, the fitted exponents", obj({
        **ARCH_SOURCE, "lengths": {"type": "array", "items": {"type": "integer"}, "description": (
            "Sequence lengths (absent: n/4, n/2, n, 2n, 4n with n = input.seq_len or 1024)")}})),
    "complexity_fit": OperationSpec("cost ~ c * size^k on log-log axes: k with its 95% CI, checked against a claim",
                                    obj({"sizes": {**NUMBERS, "minItems": 3, "description": "Sizes (positive)"},
                                         "costs": {**NUMBERS, "minItems": 3,
                                                   "description": "Measured costs (time, memory) per size, positive"},
                                         "claimed": num("Claimed exponent to check (e.g. 1 for linear)")},
                                        ("sizes", "costs"))),
}

# --------------------------------------------------------------------------- #
# ml_budget
# --------------------------------------------------------------------------- #

MODEL = {
    "model_folder": text("Hugging Face model folder (config.json)"),
    "gguf": text(".gguf file (its size replaces the dtype for the weights)"),
    "architecture": {**DESCRIPTION, "description": "An ml_arch model description (generic model)"},
    "params": num("Total parameters (else computed from layers / hidden...)"),
    "layers": integer("Transformer layers"), "hidden": integer("Hidden size"), "heads": integer("Attention heads"),
    "kv_heads": integer("Key / value heads (GQA)"), "vocab": integer("Vocabulary size"),
    "intermediate": integer("MLP width (absent: 4 x hidden)"), "gated_mlp": flag("Gated (SwiGLU) MLP", False),
    "kind": text("Model kind: transformer or generic (any other value is treated as generic)",
                 default="transformer"),
    "activation_elements": num("Generic models: activation elements of one sample (forward)", default=0.0),
    "name": text("Model name in the report"),
}
SETUP = {
    "mode": text("Run mode", enum=["train", "lora", "qlora", "inference"], default="train"),
    "dtype": text("Weights / activations dtype", enum=sorted(DTYPE_BYTES), default="bf16"),
    "mixed_precision": flag("fp32 master weights + 16-bit activations (AMP)", False),
    "optimizer": text("adamw | adam | adamw8bit | adam8bit | sgd | sgd_momentum | lion | none (case, '-' and '_' "
                      "ignored)", default="adamw"),
    "batch": integer("Micro-batch size", default=1, minimum=1),
    "seq_len": integer("Tokens per sample (transformers)", default=0, minimum=0),
    "checkpointing": flag("Full gradient (activation) checkpointing", False),
    "flash_attention": flag("SDPA / FlashAttention: no s^2 attention scores kept", True),
    "lora_rank": integer("LoRA rank", default=16),
    "trainable_share": num("Share of the model trained in full (clamped to 0..1)", default=1.0),
    "language_model": flag("Logits over the vocabulary counted", True),
    "weights_mb": num("Measured size of the (quantised) weights, MB (0: from params x dtype)", default=0.0),
    "overhead_mb": num("CUDA context + allocator overhead, MB (setting mlresearch.overhead_mb)", default=900.0),
}

BUDGET_SPECS = {
    "gpu": OperationSpec("Free / total VRAM measured with nvidia-smi and the Ollama models holding it", obj({})),
    "estimate": OperationSpec("Peak memory breakdown in MB (weights, gradients, optimizer, activations, logits, KV "
                              "cache, overhead)", obj({**MODEL, **SETUP})),
    "fit_batch": OperationSpec("Largest micro-batch within the budget and the accumulation to an effective batch", obj({
        **MODEL, **SETUP,
        "budget_mb": num("Memory budget, MB (absent: measured free VRAM x mlresearch.vram_usable_share, 0.9)"),
        "effective_batch": integer("Wanted effective batch (0: no accumulation computed; a negative value gives "
                                   "accumulation 1)", default=0)})),
    "savings": OperationSpec("Memory of plain fp32 training vs mixed precision, bf16, checkpointing, 8-bit Adam, "
                             "accumulation, LoRA / QLoRA", obj({**MODEL, **SETUP})),
    "measure": OperationSpec("A toy MLP trained a few steps on the CUDA GPU (training Python, sandboxed): measured "
                             "peak memory", obj({
                                 "sizes": {"type": "array", "items": {"type": "integer"}, "minItems": 2,
                                           "description": "Layer widths of the MLP",
                                           "default": [1024, 4096, 4096, 1024]},
                                 "batch": integer("Batch size", default=64),
                                 "steps": integer("Training steps", default=2)})),
}

# --------------------------------------------------------------------------- #
# ml_inspect, ml_data
# --------------------------------------------------------------------------- #

PATH = {"path": text("The file or folder (or the tool's path argument)")}

INSPECT_SPECS = {
    "file": OperationSpec(".safetensors / .gguf / .onnx / .pt .pth .ckpt .bin / TensorBoard events: tensors, dtypes, "
                          "shapes, params, metadata, flagged code references", obj(PATH)),
    "folder": OperationSpec("Hugging Face model folder (config, shape, weights, licence) or TensorBoard log folder",
                            obj(PATH)),
    "licence": OperationSpec("The licence of a folder / file / identifier and whether the planned use is allowed",
                             obj({**PATH, "id": text("Licence identifier (e.g. apache-2.0) instead of a path"),
                                  "commercial": flag("Commercial use planned", False),
                                  "redistribute": flag("Redistribution planned", False)})),
}

SPLITS = {
    **PATH,
    "splits": {"type": "object", "additionalProperties": {"type": "string"},
               "description": "{split name: data file} instead of path (a folder with train / val / test files)"},
    "fields": {**STRINGS, "description": "Record fields compared (absent: every field)"},
    "near": flag("Near duplicates too (MinHash + Jaccard)", True),
    "threshold": num("Jaccard similarity of a near duplicate", default=0.8, minimum=0, maximum=1),
    "max_records": integer("Records read per split", default=2_000_000),
}

DATA_SPECS = {
    "leakage": OperationSpec("Exact and near duplicates inside and across train / validation / test", obj(SPLITS)),
    "card": OperationSpec("Dataset card (Markdown text): sizes, fields, label balance, hashes, leakage, licence", obj({
        **SPLITS, "name": text("Dataset name (absent: the folder name)"),
        "label": text("Label field (its balance is reported)")})),
    "hash": OperationSpec("sha256 of the data files (for the registry)", obj({
        **PATH, "paths": {**STRINGS, "description": "Files or folders hashed together (instead of path)"}})),
}

# --------------------------------------------------------------------------- #
# ml_runs, ml_log
# --------------------------------------------------------------------------- #

PROJECT = {"project": text("Project folder (absent: the open project)")}
EXPERIMENT = {"experiment": text("Experiment name (absent: every experiment)"), **PROJECT}
METRIC = {"metric": text("Metric name as logged (e.g. val_acc)")}

RUNS_SPECS = {
    "list": OperationSpec("Runs with params, seed, git commit, final metrics", obj(EXPERIMENT)),
    "compare": OperationSpec("Every configuration over its seeds against the baseline (paired by seed, Holm)", obj({
        **EXPERIMENT, **METRIC,
        "baseline": text("Baseline configuration text (e.g. 'method=old'; a unique partial match is accepted; absent: the "
                         "first configuration)"),
        "group_by": {**STRINGS, "description": "Params that define a configuration (absent: every param but seed)"},
        "higher_is_better": flag("Higher metric values are better", True),
        "alpha": ALPHA, "confidence": CONFIDENCE}, ("metric",))),
    "ablation": OperationSpec("Configurations differing from the base in ONE param and their effect", obj({
        **EXPERIMENT, **METRIC, "base": text("Base configuration text"), "alpha": ALPHA}, ("metric", "base"))),
    "curves": OperationSpec("Per-run series of a metric: length, first, last, min, max", obj({**EXPERIMENT, **METRIC},
                                                                                            ("metric",))),
    "repro": OperationSpec("Reproducibility report: environment, package versions, git state, GPUs, the script's "
                           "determinism flags", obj({
                               **PROJECT, "script": text("Training script scanned for determinism settings"),
                               "seeds": {"type": "array", "items": {"type": "integer"}, "description": "Seeds used"}}),
                           path_arguments=("script",)),
}

LOG_SPECS = {
    "log": OperationSpec("A NEW run: config, git commit + dirty flag, seed, metrics, data hash, artefacts, "
                         "reproducibility report", obj({
                             **PROJECT,
                             "experiment": text("Experiment name (absent: the project folder name)"),
                             "run_name": text("Run name", default="run"),
                             "config": {"type": "object", "additionalProperties": {},
                                        "description": "Hyper-parameters (nested keys flattened)"},
                             "seed": integer("Seed of the run"),
                             "metrics": {"type": "object",
                                         "additionalProperties": {"type": ["number", "array"]},
                                         "description": "{name: value | [value per step] | [[step, value], ...]}"},
                             "data": {**STRINGS, "description": "Data files (their sha256 is recorded)"},
                             "artifacts": {**STRINGS, "description": "Files listed with their sha256"},
                             "script": text("Training script scanned for determinism settings")}),
                         path_arguments=("data", "artifacts", "script")),
    "import_tensorboard": OperationSpec("TensorBoard event file / folder imported as a NEW run", obj({
        **PROJECT, "path": text("Event file or log folder"),
        "experiment": text("Experiment name (absent: the project folder name)"),
        "run_name": text("Run name (absent: the file / folder name)")}, ("path",))),
    "import_wandb": OperationSpec("Offline wandb run folder imported as a NEW run", obj({
        **PROJECT, "path": text("wandb offline run folder"),
        "experiment": text("Experiment name (absent: the project folder name)"),
        "run_name": text("Run name (absent: the folder name)")}, ("path",))),
    "chart": OperationSpec("Curves of one metric over every run as a NEW PNG in the outputs folder", obj({
        **EXPERIMENT, **METRIC, "log_y": flag("log10 y axis", False)}, ("metric",))),
}

# --------------------------------------------------------------------------- #
# ml_train (action), ml_hub (action, flat)
# --------------------------------------------------------------------------- #

JOB = {"name": text("Job name (letters, digits, _ and -; the tool prefixes ml_)")}
LORA = {"base_model": text("Local Hugging Face model folder"),
        "data": text("Folder with train.jsonl (and validation.jsonl)"),
        "rank": integer("LoRA rank", default=16), "epochs": integer("Epochs", default=2),
        "max_seq": integer("Maximum sequence length (0: chosen by the plan; below the plan's minimum: "
                                    "raised to it)", default=0),
        # UNS-4: a saved YAML configuration and the optional overrides (absent: the plan's own choice)
        "config": text("Saved fine-tuning configuration (YAML) whose values the other arguments override"),
        "log_to": {"type": "string", "enum": ["none", "tensorboard", "wandb_offline", "both"],
                   "description": "Training logs in the run folder"},
        # PC-5.2: the Devices choice (absent: mlresearch.training_gpus / training_strategy, the run of before)
        "devices": text("this_gpu, all_gpus (every GPU here) or machines (mlresearch.training_machines)",
                        enum=["this_gpu", "all_gpus", "machines"]),
        "strategy": text("all_gpus: ddp (a whole copy per GPU) or fsdp (the weights sharded)", enum=["ddp", "fsdp"]),
        **hyperparams.schema_properties(),
        # UNS-28: other kinds of run (training/kinds): an embedding model on pairs, a Piper voice on recordings;
        # FEAT-15 image (a diffusion LoRA), FEAT-10 vision (a LoRA of a vision-language model)
        "kind": text("lora (default), embedding (sentence-embedding folder, pairs), voice (Piper .ckpt, clips), "
                     "image (diffusers folder, captioned images) or vision", enum=["lora", "embedding", "voice",
                                                                                   "image", "vision"]),
        "consent": text("voice: own (your voice) or given (the person agreed); required", enum=["own", "given"]),
        "voice_name": text("voice: name in the voices store"),
        "voice_language": text("voice: espeak-ng language (it, en-us...)")}

TRAIN_SPECS = {
    "start": OperationSpec("Runs a training script as a background job and records the run", obj({
        **JOB, "script": text("Training script (or the tool's script argument)"),
        "argv": {**STRINGS, "description": "Script arguments", "default": []},
        "project": text("Project folder of the registry (absent: the script's folder)"),
        "experiment": text("Experiment name (absent: the project folder name)"),
        "config": {"type": "object", "additionalProperties": {}, "description": "Hyper-parameters recorded"},
        "seed": integer("Seed (recorded; sets PYTHONHASHSEED)"),
        "needed_mb": num("VRAM the run needs, MB (ml_budget): refused when above the usable free VRAM"),
        "network_reason": text("The download that needs the network (absent: network off; Hugging Face consent "
                               "asked)")})),
    "status": OperationSpec("Process state, metrics, early-stop reason, checkpoints, log tail, loss chart (PNG)",
                            obj(JOB)),
    "stop": OperationSpec("Stops a job (graceful: asks the tracker to stop at its next check; a LoRA run always "
                          "saves a checkpoint, then stops)", obj({
        **JOB, "graceful": flag("Request a stop through the tracker instead of killing the process", False),
        "force": flag("Kill the process now (a LoRA run loses the steps since its last checkpoint)", False)})),
    "list": OperationSpec("The training jobs of this chat", obj({})),
}

HUB_SPECS = {
    "info": OperationSpec("Public metadata: licence, gated, files and sizes, tags, downloads, commit sha", obj({})),
    "download": OperationSpec("Named files downloaded as NEW files (consent + confirmation; pickles refused)",
                              obj({}, ("files",))),
}
