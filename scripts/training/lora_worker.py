"""
The training worker of train_lora.py: runs INSIDE the training Python (torch, transformers, peft), started by the
supervisor (engine/domains/science/mlresearch/training/supervisor.py) as `train_lora.py --worker plan.json
[--resume checkpoint]`. Local files only (Hugging Face offline); the loss on the assistant turns only, rendered with
the base model's own chat template.

Every optimizer step goes through the run's StepGuard (pause / stop / duty cycle / caps; disk at each checkpoint)
and RunMeter (trained tokens, peak VRAM, RSS, wall time); a pause or a stop saves a checkpoint first. SIGTERM asks
for a pause at the next step. The exit code tells the supervisor what happened (run_files EXIT_*).

The plan's backend options (lora_backends.py) apply here: the allocator variables before torch is imported, the
chunked loss (lora_loss.py) when the model's head allows it, packed rows (lora_packing.py) when the installed
transformers keeps the examples apart (else length-grouped padded batches), selective recomputation
(lora_recompute.py), the optimizer, Liger, Unsloth's loader, or CarlEgid's own kernels (carlegid_triton: the plan's
"kernels", carlegid_kernels/patch.py); a plan without them (older runs) is the plain path. PC-5.1: the plan's
"techniques" (lora_techniques.py; none: the run of before). FEAT-12: hyper "objective" cpt reads raw text (lora_cpt.py:
full windows, every token learned). FEAT-11: grpo writes groups of answers and scores them with checks (lora_grpo.py).
FEAT-13: orpo and simpo (the same pairs, no reference pass) and kto (answers marked good or bad, lora_prefs.py).
FEAT-9: dpo trains on pairs of a chosen and a rejected answer (lora_dpo.py): the reference is the same model with the
adapter off, the rewards are logged beside the loss. With a search (lora_search.py) every epoch's validation loss goes
to metrics/eval_curve.jsonl and a trial worse than the best one so far stops early. UNS-4: the owner's hyperparameter
overrides (plan.json "hyper": dropout, target modules, DoRA, RS-LoRA, LoftQ, schedule, warmup, weight decay,
clipping) apply only when given. UNS-10: plan.json "logging" adds the TensorBoard / offline W&B callback.
"""

from __future__ import annotations

import json
import os
import signal
from pathlib import Path
from typing import Any, Callable

from lora_search import curve_step  # noqa: F401 - the worker's own name of before (lora_search.py holds it now)

# --------------------------------------------------------------------------- #
# Loss mask (assistant tokens only), independent of the tokenizer library
# --------------------------------------------------------------------------- #

def assistant_mask(messages: list[dict], render: Callable[[list[dict], bool], list[int]]) -> tuple[list[int], list[int], bool]:
    """
    (token ids of the whole conversation, 1/0 mask of the assistant tokens, exact). The span of assistant message i
    is render(messages[:i+1]) minus render(messages[:i], add_generation_prompt=True). When a template is not
    prefix-stable (it rewrites earlier turns) the whole conversation is trained on and exact is False.
    """
    full = render(messages, False)
    mask = [0] * len(full)
    for index, message in enumerate(messages):
        if message.get("role") != "assistant":
            continue
        before = render(messages[:index], True)
        upto = render(messages[:index + 1], False)
        if full[:len(before)] != before or full[:len(upto)] != upto:
            return full, [1] * len(full), False
        for position in range(len(before), len(upto)):
            mask[position] = 1
    return full, mask, True


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #

def load_examples(data_dir: Path, name: str) -> list[dict]:
    path = Path(data_dir) / name
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def encode(examples: list[dict], tokenizer: Any, seq_len: int) -> list[dict]:
    """input_ids + labels (-100 outside the assistant turns), cut to seq_len."""
    items, inexact = [], 0
    for example in examples:
        tools = example.get("tools") or None

        def render(messages, generation, tools=tools):
            out = tokenizer.apply_chat_template(messages, tools=tools, tokenize=True, add_generation_prompt=generation)
            return list(out["input_ids"] if hasattr(out, "keys") else out)     # transformers 5: a BatchEncoding
        try:
            ids, mask, exact = assistant_mask(example["messages"], render)
        except Exception as exc:
            print(f"example {example.get('id')} skipped: {exc}", flush=True)
            continue
        inexact += not exact
        ids, mask = ids[:seq_len], mask[:seq_len]
        if any(mask):
            items.append({"input_ids": ids, "labels": [t if m else -100 for t, m in zip(ids, mask)]})
    if inexact:
        print(f"{inexact} example(s): template not prefix-stable, trained on every token", flush=True)
    return items


# --------------------------------------------------------------------------- #
# The run's options (lora_backends.py chose them in the plan; older plans: the plain path)
# --------------------------------------------------------------------------- #

def allocator_settings(plan: dict, environ: dict) -> dict:
    """The allocator variables of the plan, set before torch is imported; a value already set is kept."""
    applied = {}
    for name, value in (plan.get("alloc_env") or {}).items():
        if name not in environ:
            environ[name] = value
            applied[name] = value
    return applied


def batches(train: list[dict], plan: dict, packed: bool) -> tuple[list[dict], int]:
    """(training items, per-device batch size): packed bins of seq_len x batch tokens, or the encoded examples."""
    if not packed:
        return train, plan["batch_size"]
    from lora_packing import packed_items
    return packed_items(train, plan["seq_len"] * plan["batch_size"]), 1


def argument_options(plan: dict, fields: set[str], packing_fallback: bool, hyper: dict | None = None) -> dict:
    """TrainingArguments keywords of the plan's optimizer / Liger / length grouping / warmup and the UNS-4 overrides."""
    hyper = hyper or {}
    options: dict[str, Any] = {}
    warmup = hyper.get("warmup_ratio", 0.05)
    if "warmup_ratio" in fields:                         # transformers 5: a warmup_steps below 1 is the ratio
        options["warmup_ratio"] = warmup
    else:
        options["warmup_steps"] = warmup
    for name in ("weight_decay", "max_grad_norm"):       # absent: the Trainer's own default, as before
        if name in hyper:
            options[name] = hyper[name]
    if plan.get("optim"):
        options["optim"] = plan["optim"]
    if plan.get("liger") and "use_liger_kernel" in fields:
        options["use_liger_kernel"] = True
    if packing_fallback:
        if "train_sampling_strategy" in fields:
            options["train_sampling_strategy"] = "group_by_length"
        elif "group_by_length" in fields:
            options["group_by_length"] = True
    if plan.get("chunked_loss") and "prediction_loss_only" in fields:
        options["prediction_loss_only"] = True           # the evaluation needs only the loss, never the logits
    return options


UNSLOTH_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def lora_options(plan: dict, hyper: dict) -> dict:
    """peft LoraConfig keywords: rank / alpha of the plan, dropout 0.05 on every linear layer, the overrides on top."""
    options = {"r": plan["lora_rank"], "lora_alpha": plan["lora_alpha"], "lora_dropout": hyper.get("lora_dropout", 0.05),
               "target_modules": hyper.get("target_modules", "all-linear"), "task_type": "CAUSAL_LM"}
    options.update({name: True for name in ("use_dora", "use_rslora") if hyper.get(name)})
    if hyper.get("layers"):
        options["layers_to_transform"] = list(hyper["layers"])         # FEAT-14: only the chosen layers
    if hyper.get("lora_init"):
        options["init_lora_weights"] = hyper["lora_init"]              # FEAT-16: pissa / olora (lora_variants.py)
    return options


def quantization_options(hyper: dict, dtype: Any) -> dict:
    """BitsAndBytesConfig keywords of a QLoRA base: NF4 with double quantisation (the plan's own), or FEAT-16's
    hyper "quantization": nf4 / fp4 (4-bit, without double quantisation), fp4_dq, int8 (LLM.int8, 8-bit)."""
    variant = hyper.get("quantization") or "nf4_dq"
    if variant == "int8":
        return {"load_in_8bit": True}
    quant_type, _, nested = variant.partition("_")
    return {"load_in_4bit": True, "bnb_4bit_quant_type": quant_type, "bnb_4bit_use_double_quant": nested == "dq",
            "bnb_4bit_compute_dtype": dtype}


def unsloth_options(plan: dict, hyper: dict, seed: int) -> dict:
    """Unsloth get_peft_model keywords: no dropout on the 7 projections (its fast path), the overrides on top."""
    options = {"r": plan["lora_rank"], "lora_alpha": plan["lora_alpha"], "lora_dropout": hyper.get("lora_dropout", 0),
               "target_modules": hyper.get("target_modules", UNSLOTH_TARGETS), "use_gradient_checkpointing": "unsloth",
               "random_state": seed}
    if hyper.get("use_rslora"):
        options["use_rslora"] = True
    if hyper.get("layers"):
        options["layers_to_transform"] = list(hyper["layers"])
    return options


# --------------------------------------------------------------------------- #
# The worker
# --------------------------------------------------------------------------- #

def remote_code_kwargs(job: dict) -> dict:
    """UNS-23: {"trust_remote_code": True} only when train_lora.py wrote it into the job (the owner approved this base
    model's exact repository + commit); otherwise nothing, and transformers keeps its own default (off)."""
    return {"trust_remote_code": True} if job.get("trust_remote_code") is True else {}


def _from_pretrained(auto: Any, path: str, kwargs: dict, lean: bool) -> Any:   # pragma: no cover - a model
    """The model; lean: without transformers' allocator warm-up, which reserves about the model's bf16 size at
    load time (a 4-bit model never needs that much) and keeps that VRAM reserved for the whole run."""
    if not lean:
        return auto.from_pretrained(path, **kwargs)
    from transformers import modeling_utils
    warmup = modeling_utils.caching_allocator_warmup
    modeling_utils.caching_allocator_warmup = lambda *args, **options: None
    try:
        return auto.from_pretrained(path, **kwargs)
    finally:
        modeling_utils.caching_allocator_warmup = warmup


def _load(job: dict, plan: dict, torch: Any, fresh: bool = True) -> tuple[Any, Any]:   # pragma: no cover - a model
    """(model with its LoRA adapter, tokenizer) through the plan's backend; fresh: not resumed from a checkpoint."""
    hyper = job.get("hyper") or {}
    dtype = {"bf16": torch.bfloat16, "fp16": torch.float16}.get(plan["dtype"], torch.float32)
    if plan.get("vision"):                            # FEAT-10: a vision-language model (its processor)
        from lora_vision import load as load_vision
        return load_vision(job, plan, torch)
    if plan["method"] == "full":                      # FEAT-14: every weight (or the chosen layers'), no adapter
        from lora_full import load as load_full
        return load_full(job, plan, torch)
    if plan.get("backend") == "unsloth":
        from unsloth import FastLanguageModel
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=job["base_model"], max_seq_length=plan["seq_len"], dtype=dtype,
            load_in_4bit=plan["method"] == "qlora", local_files_only=True, **remote_code_kwargs(job))
        model = FastLanguageModel.get_peft_model(model, **unsloth_options(plan, hyper, int(job.get("seed", 0))))
        return model, tokenizer
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(job["base_model"], local_files_only=True, **remote_code_kwargs(job))
    kwargs: dict[str, Any] = {"dtype": dtype, "local_files_only": True, **remote_code_kwargs(job)}
    if plan["method"] == "qlora":
        from transformers import BitsAndBytesConfig
        kwargs["quantization_config"] = BitsAndBytesConfig(**quantization_options(hyper, dtype))
    if plan["device"] in ("cuda", "xpu"):
        from lora_ddp import device_index                          # FEAT-17: this process's GPU under DDP
        kwargs["device_map"] = {"": device_index() if plan["device"] == "cuda" else "xpu:0"}
    lean = plan["method"] == "qlora" and plan.get("base_dtype") == "compute"      # carlegid_triton
    model = _from_pretrained(AutoModelForCausalLM, job["base_model"], kwargs, lean)
    if plan["device"] == "mps":
        model = model.to("mps")
    if plan["method"] == "qlora" and plan.get("base_dtype") == "compute":
        model.requires_grad_(False)                   # prepare_model_for_kbit_training minus its fp32 copy of the
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})   # norms and
        model.enable_input_require_grads()            # embeddings: the residual stream stays in the compute dtype
    elif plan["method"] == "qlora":
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    else:
        model.gradient_checkpointing_enable()
        model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(**lora_options(plan, hyper)))
    if lean and plan["device"] == "cuda":
        torch.cuda.empty_cache()                      # what loading left reserved, before the first step
    if hyper.get("loftq") and fresh:                  # QLoRA only (the plan checked it); a resume loads its weights
        from peft import replace_lora_weights_loftq
        replace_lora_weights_loftq(model, model_path=job["base_model"])
    return model, tokenizer


def worker(job_file: Path, resume: Path | None = None) -> int:      # pragma: no cover - needs torch + a model
    os.environ.setdefault("HF_HUB_OFFLINE", "1")                       # never download anything
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    plan, run_dir = job["plan"], Path(job["out_dir"])
    allocator = allocator_settings(plan, os.environ)                    # before torch reads it
    if plan.get("backend") == "unsloth":
        import unsloth  # noqa: F401 - Unsloth patches transformers: it is imported first
    import dataclasses

    import torch
    from transformers import Trainer, TrainerCallback, TrainingArguments, set_seed

    from engine.domains.science.mlresearch.training import run_files as files
    from engine.domains.science.mlresearch.training.run_meter import RunMeter
    from engine.domains.science.mlresearch.training.step_guard import GO, Decision, Limits, StepGuard

    import lora_ddp                                                     # FEAT-17: several GPUs (DDP)
    limits = Limits.from_dict(job.get("limits"))
    extra = job.get("limits") or {}
    seed = int(job.get("seed", plan.get("seed", 0)))
    set_seed(seed)
    main, distributed = lora_ddp.main(), lora_ddp.world() > 1
    guard = StepGuard(run_dir, limits, parent_pid=os.getppid(), resume_from=resume) if main else lora_ddp.Follower()
    if main:
        signal.signal(signal.SIGTERM, lambda *_: guard.request("CarlEgid stops: checkpoint and pause"))
    else:                                                               # rank 0 decides; the others follow it
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    meter = RunMeter(torch, plan["device"])

    model, tokenizer = _load(job, plan, torch, fresh=resume is None)
    processor, vision = tokenizer, bool(plan.get("vision"))             # FEAT-10: images (lora_vision.py)
    tokenizer = getattr(processor, "tokenizer", processor)
    full = plan["method"] == "full"                                     # FEAT-14 (lora_full.py)
    if not full:
        model.print_trainable_parameters()
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    hyper = job.get("hyper") or {}
    import lora_variants                                                # FEAT-16: the adapter before any step
    lora_variants.keep_initial(model, run_dir, hyper, main)
    objective = hyper.get("objective") or "sft"
    dpo = objective in ("dpo", "orpo", "simpo", "kto", "grpo")           # a preference objective (FEAT-9, 13, 11)
    if dpo:
        import lora_dpo
        import lora_grpo
        import lora_prefs
        plan.update(grpo_rollout_dir=str(run_dir / "rollout"), grpo_base=job["base_model"])   # FEAT-11 (grpo_rollout)
        beta = float(hyper.get("dpo_beta", lora_dpo.DEFAULT_BETA))
        encode_pairs, collate_pairs, preference_loss = {
            "dpo": (lora_dpo.encode_pairs, lora_dpo.collate_pairs,
                    lambda m, batch: lora_dpo.dpo_loss(m, batch, beta, torch)),
            "orpo": (lora_dpo.encode_pairs, lora_dpo.collate_pairs,
                     lambda m, batch: lora_prefs.orpo_loss(m, batch, lora_prefs.DEFAULT_ORPO_LAMBDA, torch)),
            "simpo": (lora_dpo.encode_pairs, lora_dpo.collate_pairs,
                      lambda m, batch: lora_prefs.simpo_loss(m, batch, lora_prefs.DEFAULT_SIMPO_BETA,
                                                             lora_prefs.DEFAULT_SIMPO_GAMMA, torch)),
            "kto": (lora_prefs.encode_kto, lora_prefs.collate_kto,
                    lambda m, batch: lora_prefs.kto_loss(m, batch, beta, torch)),
            "grpo": (lambda rows, tok, seq: lora_grpo.encode_prompts(rows, tok, seq, lora_grpo.max_new(plan)),
                     lora_grpo.collate_prompts, lambda m, batch: lora_grpo.grpo_loss(m, batch, tokenizer, plan, torch)),
        }[objective]
    if vision:
        import lora_vision
        train = lora_vision.encode(load_examples(job["data_dir"], "train.jsonl"), processor, job["data_dir"],
                                   plan["seq_len"])
        validation = lora_vision.encode(load_examples(job["data_dir"], "validation.jsonl"), processor,
                                        job["data_dir"], plan["seq_len"])
    elif hyper.get("objective") == "cpt":                               # FEAT-12: raw text, lora_cpt.py
        from lora_cpt import documents, encode_text
        train = encode_text(documents(job["data_dir"], "train"), tokenizer, plan["seq_len"])
        validation = encode_text(documents(job["data_dir"], "validation"), tokenizer, plan["seq_len"])
    else:
        shape = encode_pairs if dpo else encode
        train = shape(load_examples(job["data_dir"], "train.jsonl"), tokenizer, plan["seq_len"])
        validation = shape(load_examples(job["data_dir"], "validation.jsonl"), tokenizer, plan["seq_len"])
    if not train:
        print("No usable training example after rendering", flush=True)
        return guard.record_exit(Decision(files.STOP, "no usable training example"))
    if full and objective in ("dpo", "kto"):          # FEAT-14: no adapter to switch off, the reference once now
        from lora_full import add_reference
        logps = lora_dpo.answer_logps if objective == "dpo" else (lambda m, i, t: lora_prefs._answer_stats(m, i, t)[0])
        compute = torch.bfloat16 if plan["dtype"] == "bf16" else torch.float16
        for items in (train, validation):
            add_reference(items, model, lambda chunk: collate_pairs(chunk, tokenizer.pad_token_id, torch), logps,
                          torch, plan["batch_size"], objective == "dpo", compute)

    from lora_loss import causal_lm_loss, supports_chunked_loss
    from lora_packing import boundary_aware, flatten
    from lora_recompute import keep_layers, offloaded_layers, out_of_memory, retreat
    from lora_search import PRUNED
    from lora_techniques import Techniques
    chunked, why = supports_chunked_loss(model) if plan.get("chunked_loss") else (False, "")
    techniques = Techniques(plan, torch, distributed)                 # PC-5.1: none on = the run of before
    kernels: list[str] = []
    if plan.get("backend") == "carlegid_triton":
        from carlegid_kernels.patch import apply as apply_kernels, causal_lm_loss as fused_loss
        kernels = apply_kernels(model, plan.get("kernels"))
        if chunked and {"cross_entropy", "varlen"} & set(kernels):
            causal_lm_loss = fused_loss                                 # noqa: F811 - the fused head / packing
    packed = bool(plan.get("packing")) and boundary_aware()
    if why or (plan.get("packing") and not packed):
        print(f"Plain path kept: {why or 'no boundary-aware packed attention in this transformers'}", flush=True)
    bucket = 0                                                       # I213 A4: compiled layers, fixed widths
    if plan.get("compile") and not (packed or vision or dpo):
        from lora_compile import BUCKET, compile_layers
        if compile_layers(model, torch, seq_len=int(plan["seq_len"])):
            bucket = BUCKET
    if packed:
        model.config.use_cache = False                                  # a cache disables the document masks
    train, batch_size = (train, plan["batch_size"]) if dpo else batches(train, plan, packed)
    if main:
        files.update_json(run_dir / files.PROGRESS, options={"chunked_loss": chunked, "packing": packed,
                          "allocator": allocator, "backend": plan.get("backend", "peft"), "kernels": kernels,
                          **({"compile": True} if bucket else {}),
                          **({"gpus": lora_ddp.world()} if distributed else {})})

    def collate(batch: list[dict]) -> dict:
        if vision:
            return lora_vision.collate(batch, processor, job["data_dir"], plan["seq_len"], torch)
        if dpo:
            return collate_pairs(batch, tokenizer.pad_token_id, torch)
        if "examples" in batch[0]:
            return flatten(batch)
        width = max(len(item["input_ids"]) for item in batch)
        if bucket:
            from lora_compile import bucket_width
            width = bucket_width(width, int(plan["seq_len"]), bucket)
        pad = tokenizer.pad_token_id
        return {"input_ids": torch.tensor([i["input_ids"] + [pad] * (width - len(i["input_ids"])) for i in batch]),
                "labels": torch.tensor([i["labels"] + [-100] * (width - len(i["labels"])) for i in batch]),
                "attention_mask": torch.tensor([[1] * len(i["input_ids"]) + [0] * (width - len(i["input_ids"]))
                                                for i in batch])}

    trained = [0]                                                    # tokens with a label since the last step
    preference: dict = {}                                            # DPO: the last step's rewards, logged with it
    pruned, finished = [False], [False]                          # finished: the last evaluate() is not an epoch
    clipped = [None]                                                 # this step's total gradient norm (device)

    class GuardedTrainer(Trainer):
        def _clip_grad_norm(self, model):                            # kept for the finite guard: no second pass
            clipped[0] = super()._clip_grad_norm(model)
            return clipped[0]

        def training_step(self, model, inputs, *args, **kwargs):
            if dpo:                                                  # GRPO counts the answers it writes
                trained[0] += int(inputs["answer_mask"].sum()) if "answer_mask" in inputs else 0
            else:                                                    # shifted labels: the tokens learned
                trained[0] += int((inputs["labels"][..., 1:] != -100).sum())
            while True:                                              # the cache given back first, then layers
                try:
                    return techniques.seen(super().training_step(model, inputs, *args, **kwargs))
                except RuntimeError as error:                        # torch's OutOfMemoryError, Triton's launch
                    given = out_of_memory(error) and not distributed and \
                        retreat(model, [p for p in model.parameters() if p.requires_grad])
                    if not given:
                        raise
                torch.cuda.empty_cache()                             # outside the except: its frames are freed
                step = self.state.global_step + 1
                if given == "cache":
                    print(f"Out of GPU memory at step {step}: the cache of dequantised weights is given back and "
                          "turned off (slightly slower)", flush=True)
                    if main:
                        files.update_json(run_dir / files.PROGRESS, dequant_cache_mb=0, memory_retreat=step)
                    continue
                print(f"Out of GPU memory at step {step} with layers kept: every layer is "
                      "recomputed from now on (slower, as much memory as planned without them)", flush=True)
                if main:
                    files.update_json(run_dir / files.PROGRESS, full_layers=0, offload_layers=offloaded_layers(model),
                                      memory_retreat=step)

        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            if dpo:
                with self.accelerator.autocast():
                    loss, metrics = preference_loss(self.accelerator.unwrap_model(model), inputs)
                written = int(metrics.pop("tokens", 0))                 # GRPO: the answers' tokens written
                if model.training:
                    trained[0] += written
                    preference.update(metrics)                      # an evaluation's never mixed into a step's
                return (loss, {"loss": loss}) if return_outputs else loss
            if not chunked:
                return super().compute_loss(model, inputs, return_outputs, num_items_in_batch)
            items = num_items_in_batch if self.model_accepts_loss_kwargs else None     # as the HF loss would
            with self.accelerator.autocast():
                loss = causal_lm_loss(self.accelerator.unwrap_model(model), inputs, num_items_in_batch=items)
            loss = techniques.across_ranks(self, loss, items)          # the Trainer's scale over the processes
            return (loss, {"loss": loss}) if return_outputs else loss

        def prediction_step(self, model, inputs, prediction_loss_only, ignore_keys=None):
            if not dpo:
                return super().prediction_step(model, inputs, prediction_loss_only, ignore_keys)
            inputs = self._prepare_inputs(inputs)
            with torch.no_grad():
                loss = self.compute_loss(model, inputs)
            return loss.detach(), None, None

        def log(self, logs, *args, **kwargs):
            if dpo and "loss" in logs and preference:
                logs = {**logs, **preference}                        # the rewards beside the loss (charts, logs)
            return super().log(logs, *args, **kwargs)

    from lora_finite import FiniteGuard, all_finite, device_skippable, drop_gradients, nonfinite_flag
    finite = FiniteGuard(techniques.limit) if plan["dtype"] != "fp16" else None     # fp16: GradScaler skips inf steps

    class Guard(TrainerCallback):
        decision = GO
        fused = None                                                 # the fused optimizer given this step's flag
        flag = None                                                  # (step, NaN / inf flag on the device)

        def on_pre_optimizer_step(self, args, state, control, model=None, optimizer=None, **_):
            norm, clipped[0] = clipped[0], None
            if finite is None or model is None:
                return
            trainable = [p for p in model.parameters() if p.requires_grad]
            grads = [p.grad for p in trainable if p.grad is not None]
            self.fused = device_skippable(optimizer, torch)
            if self.fused is not None:                               # no host read: the fused step skips itself
                self.fused.found_inf = techniques.flag(nonfinite_flag(grads, torch, norm))
                self.flag = (state.global_step + 1, self.fused.found_inf)
                return
            action = finite.record(state.global_step + 1, techniques.loss_finite() and all_finite(grads, torch))
            if action:
                drop_gradients(trainable)                            # the optimizer leaves every weight as it was
                self.skipped(action, state.global_step + 1, control)

        def on_optimizer_step(self, args, state, control, **_):
            if self.fused is not None:
                self.fused.__dict__.pop("found_inf", None)           # read by this step only
                self.fused = None

        def skipped(self, action, step, control):
            print(f"Step {step} skipped: NaN or infinite gradients", flush=True)
            if main:
                files.update_json(run_dir / files.PROGRESS, **finite.summary())
            if action == "stop":
                self.decision = Decision(files.STOP, finite.reason())
                control.should_save = True
                control.should_training_stop = True

        def on_train_begin(self, args, state, control, model=None, **_):
            if plan.get("recompute") == "auto" and model is not None:
                kept = keep_layers(model, int(plan.get("full_layers") or 0), plan.get("offload_layers"))
                if main:
                    files.update_json(run_dir / files.PROGRESS, full_layers=kept, offload_layers=offloaded_layers(model))

        def on_step_end(self, args, state, control, **_):
            if self.flag is not None:                                # read after the step, beside the loss's own
                (step, flag), self.flag = self.flag, None
                action = finite.record(step, not bool(flag))
                if action:
                    self.skipped(action, step, control)
            tokens, trained[0] = trained[0], 0
            meter.step(tokens)
            loss = next((item["loss"] for item in reversed(state.log_history) if "loss" in item), None)
            decision = guard.step(state.global_step, tokens, loss)
            if lora_ddp.agree(not decision.go, torch):                   # rank 0's decision, on every rank
                self.decision = decision if not decision.go else Decision(files.PAUSE, "rank 0 stopped the run")
                control.should_save = True                           # the checkpoint comes first
                control.should_training_stop = True

        def on_evaluate(self, args, state, control, metrics=None, **_):
            if finished[0] or not metrics or "eval_loss" not in metrics:
                return
            if lora_ddp.agree(main and curve_step(run_dir, job.get("search"), metrics["eval_loss"]), torch):
                pruned[0] = True
                control.should_training_stop = True

        def on_save(self, args, state, control, **_):
            decision = guard.checkpoint_saved()
            if lora_ddp.agree(not decision.go, torch) and self.decision.go:
                self.decision = decision if not decision.go else Decision(files.STOP, "rank 0 stopped the run")
                control.should_training_stop = True

    callback = Guard()
    logged = []
    if job.get("logging") and main:                                 # UNS-10: the run chose training logs
        from lora_scalars import callbacks as scalar_callbacks
        logged = scalar_callbacks(TrainerCallback, run_dir, job, meter)
    fields = {f.name for f in dataclasses.fields(TrainingArguments)}
    arguments = TrainingArguments(
        output_dir=str(run_dir / files.CHECKPOINTS), per_device_train_batch_size=batch_size,
        per_device_eval_batch_size=plan["batch_size"], gradient_accumulation_steps=plan["grad_accum"],
        num_train_epochs=plan["epochs"], learning_rate=plan["learning_rate"],
        lr_scheduler_type=(job.get("hyper") or {}).get("lr_scheduler", "cosine"), logging_steps=1, save_strategy="steps",
        save_steps=max(1, int(extra.get("checkpoint_steps") or 50)), save_total_limit=max(1, limits.keep_checkpoints),
        eval_strategy="epoch" if validation else "no", bf16=plan["dtype"] == "bf16", fp16=plan["dtype"] == "fp16",
        report_to=[], remove_unused_columns=False, gradient_checkpointing=plan.get("backend") != "unsloth",
        use_cpu=plan["device"] == "cpu", seed=seed, data_seed=seed,
        **lora_ddp.trainer_arguments(plan, job, distributed),          # FEAT-17 DDP, PC-5.2 FSDP / several computers
        **argument_options(plan, fields, bool(plan.get("packing")) and not packed, job.get("hyper")))
    import inspect

    named = "processing_class" if "processing_class" in inspect.signature(Trainer.__init__).parameters else "tokenizer"
    own = {named: tokenizer} if full else {}             # FEAT-14: each checkpoint a whole, convertible model
    logged += techniques.callbacks(TrainerCallback, run_dir, files, trained, main)    # PC-5.1 ([] when none is on)
    trainer = GuardedTrainer(model=model, args=arguments, train_dataset=train, eval_dataset=validation or None,
                             data_collator=collate, callbacks=[callback, *logged], **own)
    techniques.attach(trainer, chunked and not dpo)
    trainer.train(resume_from_checkpoint=str(resume) if resume else None)
    finished[0] = True
    lora_ddp.report(trainer.state.global_step, meter.tokens)        # PC-5.2: every rank's own steps, in the log
    if main:
        files.append_line(run_dir / files.METRICS / files.SEGMENTS, meter.summary())
    if pruned[0]:
        return guard.record_exit(Decision(files.STOP, PRUNED))
    if not callback.decision.go:
        return guard.record_exit(callback.decision)
    import lora_eval_bf16                                           # INF-9: which precision evaluated it
    if validation:                                                  # before a full model is cast to be saved
        evaluated = trainer.evaluate()                              # every rank: it is a collective under DDP
        if main:
            note = lora_eval_bf16.skipped(plan, distributed, full, vision)
            evaluated = {**evaluated, "eval_precision": lora_eval_bf16.precision(plan, job.get("hyper")),
                         **({"eval_bf16": note} if note else {})}
            files.write_json(run_dir / files.METRICS / "eval.json", evaluated)
    adapter_dir, sharded = run_dir / (files.MODEL if full else files.ADAPTER), lora_ddp.sharded(job)
    if sharded:                                                     # PC-5.2 FSDP: every rank gathers, rank 0 writes
        trainer.save_model(str(adapter_dir))
    if not main:
        return guard.record_exit(GO)                                # rank 0 alone writes the result
    if full:
        from lora_full import save as save_full
        save_full(model, tokenizer, adapter_dir, job["base_model"], torch)
    elif not sharded:
        lora_variants.save(model, adapter_dir, run_dir, hyper)      # PiSSA / OLoRA: for the original base
    if not full:
        processor.save_pretrained(str(adapter_dir))                 # a vision model's whole processor
    print(f"{'Model' if full else 'Adapter'} saved in {adapter_dir}", flush=True)
    if validation and lora_eval_bf16.wanted(plan, distributed, full, vision):
        vocab = int(getattr(model.config, "vocab_size", 0) or 0)
        lora_eval_bf16.release(trainer, torch)                      # the NF4 base, its adapter and the optimizer
        model = trainer = None                                      # noqa: F841 - their memory, before the bf16 load
        lora_eval_bf16.release(None, torch)

        def make_trainer(bf16_model):
            return GuardedTrainer(model=bf16_model, args=arguments, eval_dataset=validation, data_collator=collate)
        evaluated = lora_eval_bf16.run(plan, evaluated, make_trainer, job["base_model"], adapter_dir, chunked, vocab,
                                       torch)
        files.write_json(run_dir / files.METRICS / "eval.json", evaluated)
        print(f"Evaluation in {evaluated['eval_precision']}: loss {evaluated.get('eval_loss')}", flush=True)
    return guard.record_exit(GO)
