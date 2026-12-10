"""
PC-5.1: CarlEgid's own training techniques for LoRA / QLoRA, written clean-room from the ideas document
(docs/research/2026-11-30-unsloth-clean-room-ideas.md, section 10) and our own code. Each one has its own setting
(mlresearch.training_<name>), is OFF by default and, off, leaves the run exactly as it was (tests characterise it);
each is KEPT only if the owner's GPU measurement (scripts/training/bench_pc51.py) shows it faster or leaner at an
equal loss.

  compact_rows        rank 2 (3.2): the PyTorch chunked loss (lora_loss.py; backend carlegid, and carlegid_triton
                      whenever its fused head falls back) sends only the labelled rows through the head and the loss.
                      carlegid_triton's fused head (carlegid_kernels/cross_entropy.py) already did.
  precise_loss        ranks 11-12 (3.4, 3.5): the PyTorch chunked loss exact past the softmax cliff, with fp32 logits
                      out of the head's GEMM on CUDA (the fused head already was exact there); the normaliser over the
                      WHOLE optimizer step (the shifted labelled targets of every micro-batch; lora_packing.py already
                      leaves out the first token of each later packed example) also for a model whose forward takes
                      no loss keywords; the Trainer's rank scale under DDP (its own compute_loss multiplies the loss by
                      the number of processes when the count is summed over them; the chunked loss skipped it, so a
                      chunked DDP run trained with gradients 1/processes too small); a step with no target skipped
                      instead of applied (AdamW would still move every weight by its moments and weight decay).
  step_report         rank 14 (7.3): a non-finite LOSS joins lora_finite.py's non-finite gradient check (the step
                      skipped and counted), carlegid_kernels' fallbacks are counted by kernel; both, with the steps
                      skipped, go to progress.json "techniques" and metrics/techniques.json.
  recompute_measured  beyond Unsloth (5.3): after optimizer step MEASURE_AT the room measured on the device
                      (free + reserved-unused - 2 x the step's transient - max(1 GiB, 5 %), within a per-process
                      memory fraction) decides how many MORE decoder layers keep their activations (never fewer than
                      the plan's: an out-of-memory error still retreats to every layer recomputed); the run's report
                      says how many layers were left un-checkpointed and the memory they were estimated to take.

training_nonfinite_limit (default 3, the value of before) is how many skipped steps in a row stop the run.
The merge rounding of an export (rank 15, 7.4) is lora_merge.py's, chosen by mlresearch.training_merge_rounding.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

NAMES = ("compact_rows", "precise_loss", "step_report", "recompute_measured")
OWN = ("carlegid", "carlegid_triton")
LIMIT = 3                               # lora_finite.MAX_IN_A_ROW: the value of before
MEASURE_AT = 2                          # the optimizer step after which the room is measured (step 1 autotunes)
GIB, MB = 1 << 30, 1 << 20
MARGIN_SHARE = 0.05


# --------------------------------------------------------------------------- #
# Planning (pure)
# --------------------------------------------------------------------------- #

def choose(options: Any, backend: str, chunked_loss: bool, recompute: str, accelerator: str, kernels: list,
           notes: list) -> dict:
    """The plan's "techniques": {name: True} for the ones switched on that apply here (a note for the others), and
    "nonfinite_limit" when it is not the default. {} = every technique off, the run of before."""
    own, chosen = backend in OWN, {}
    for name in NAMES:
        if not getattr(options, name, False):
            continue
        why = ""
        if name in ("compact_rows", "precise_loss") and not (own and chunked_loss):
            why = "only on CarlEgid's chunked loss (backend carlegid or carlegid_triton, training_chunked_loss on)"
        elif name == "recompute_measured" and not (own and recompute == "auto" and accelerator == "cuda"):
            why = "needs training_recompute auto on an NVIDIA GPU, backend carlegid or carlegid_triton"
        if why:
            notes.append(f"{name} off: {why}")
            continue
        if name in ("compact_rows", "precise_loss") and "cross_entropy" in (kernels or []):
            notes.append(f"{name}: carlegid_triton's fused head already does it; it applies where that head falls "
                         "back" + (" (the whole-step normaliser applies always)" if name == "precise_loss" else ""))
        chosen[name] = True
    if chosen:
        notes.append(f"own techniques on (PC-5.1, not measured yet on this GPU): {', '.join(chosen)}")
    asked = int(getattr(options, "nonfinite_limit", LIMIT) or LIMIT)
    if asked != LIMIT:
        chosen["nonfinite_limit"] = max(1, asked)
    return chosen


def limit(plan: dict) -> int:
    """Skipped non-finite steps in a row that stop the run (the plan's, else the value of before)."""
    return max(1, int((plan.get("techniques") or {}).get("nonfinite_limit") or LIMIT))


def step_targets(batches: list, ignore: int = -100) -> int:
    """The optimizer step's normaliser: the shifted labelled targets over all its micro-batches (labels [..., 1:])."""
    return int(sum(int((batch["labels"][..., 1:] != ignore).sum()) for batch in batches))


def measured_room(free: float, total: float, reserved: float, allocated: float, peak: float,
                  fraction: float = 1.0) -> float:
    """
    Bytes a step may still spend, read at a safe point (after the optimizer step, the step's activations freed):
    free + (reserved - allocated) - 2 x (peak - allocated) - max(1 GiB, 5 % of the card); with a per-process
    memory fraction below 1, never past that share of the card.
    """
    margin = max(GIB, MARGIN_SHARE * total)
    transient = max(0.0, peak - allocated)
    room = free + max(0.0, reserved - allocated) - 2 * transient - margin
    if 0 < fraction < 1:
        room = min(room, fraction * total - allocated - 2 * transient - margin)
    return room


def measured_keep(n_layers: int, kept: int, per_layer: float, room: float) -> int:
    """Decoder layers to keep without recomputation: the plan's `kept` plus as many as the room holds, at most all;
    never fewer than `kept` (a plan too bold is the out-of-memory retreat's to undo)."""
    if per_layer <= 0 or room < per_layer:
        return kept
    return int(min(n_layers, kept + room // per_layer))


# --------------------------------------------------------------------------- #
# In the worker
# --------------------------------------------------------------------------- #

def device_memory(torch: Any, device: Any = None) -> dict:          # pragma: no cover - needs a GPU
    """measured_room's facts of the current CUDA device (bytes); the allocator's peak is read, never reset."""
    free, total = torch.cuda.mem_get_info(device)
    reader = getattr(torch.cuda, "get_per_process_memory_fraction", None)
    try:
        fraction = float(reader(device)) if reader else 1.0
    except (RuntimeError, TypeError):
        fraction = 1.0
    return {"free": float(free), "total": float(total), "reserved": float(torch.cuda.memory_reserved(device)),
            "allocated": float(torch.cuda.memory_allocated(device)),
            "peak": float(torch.cuda.max_memory_allocated(device)), "fraction": fraction}


class Techniques:
    """The run's techniques in the worker (lora_worker.py): every hook does nothing for a technique that is off."""

    def __init__(self, plan: dict, torch: Any, distributed: bool = False):
        chosen = plan.get("techniques") or {}
        self.on = {name for name in NAMES if chosen.get(name)}
        self.plan, self.torch, self.distributed, self.chunked = plan, torch, distributed, False
        self.limit = limit(plan)
        self.bad_loss = self.last = None                           # this step's loss flag (device), the last one read
        self.counts = {"nonfinite_loss_steps": 0, "empty_steps": 0}
        self.measured: dict = {}
        self.runtime = None
        if self.on & {"compact_rows", "precise_loss"}:
            import lora_loss
            lora_loss.configure("compact_rows" in self.on, "precise_loss" in self.on)
        if "step_report" in self.on:
            from carlegid_kernels import runtime
            runtime.COUNTING, self.runtime = True, runtime

    # -- the loss (training_step, compute_loss) -------------------------------------------------------------- #
    def attach(self, trainer: Any, chunked: bool) -> None:
        """precise_loss on the chunked loss: the Trainer counts the step's shifted targets over every micro-batch
        (and over the processes) and does not divide by the accumulation steps, whatever the model's forward."""
        self.chunked = bool(chunked)
        if "precise_loss" in self.on and chunked:
            trainer.model_accepts_loss_kwargs = True
            if hasattr(trainer, "_loss_shifts_labels"):
                trainer._loss_shifts_labels = True

    def across_ranks(self, trainer: Any, loss: Any, items: Any) -> Any:
        """precise_loss: the scale the Trainer's own compute_loss applies when the count is summed over processes."""
        if "precise_loss" not in self.on or items is None or not getattr(trainer.args, "average_tokens_across_devices",
                                                                             False):
            return loss
        processes = int(getattr(trainer.accelerator, "num_processes", 1) or 1)
        return loss * processes if processes > 1 else loss

    def seen(self, loss: Any) -> Any:
        """A micro-step's loss: step_report keeps its non-finite flag on the device (no host read)."""
        if "step_report" in self.on and self.torch.is_tensor(loss):
            bad = ~self.torch.isfinite(loss.detach()).all()
            self.bad_loss = bad if self.bad_loss is None else self.bad_loss | bad
        return loss

    def flag(self, flag: Any) -> Any:
        """The finite guard's device flag (1.0 = skip the step) with this step's loss flag joined."""
        bad, self.bad_loss = self.bad_loss, None
        if bad is None:
            return flag
        self.last = bad
        return bad.float() if flag is None else self.torch.maximum(flag, bad.float())

    def loss_finite(self) -> bool:
        """The guard's host path: this step's losses finite (one read, beside the gradients')."""
        bad, self.bad_loss = self.bad_loss, None
        self.last = bad
        return bad is None or not bool(bad)

    # -- the step (callbacks) -------------------------------------------------------------------------------- #
    def empty_step(self, model: Any, trained: int, step: int) -> bool:
        """precise_loss: a step with no target is skipped (its gradients dropped), not applied (one process only:
        the processes of a DDP run must agree, so they apply it as before)."""
        if "precise_loss" not in self.on or not self.chunked or self.distributed or model is None or trained:
            return False
        from lora_finite import drop_gradients
        drop_gradients([p for p in model.parameters() if p.requires_grad])
        self.counts["empty_steps"] += 1
        print(f"Step {step} skipped: no token to learn in it", flush=True)
        return True

    def measure(self, model: Any, step: int) -> dict:                 # pragma: no cover - needs a GPU
        """recompute_measured at step MEASURE_AT: more layers kept when the measured room holds them."""
        torch = self.torch
        if "recompute_measured" not in self.on or step != MEASURE_AT or model is None or self.measured or \
                not torch.cuda.is_available():
            return {}
        from lora_memory import layer_working_bytes
        from lora_recompute import keep_layers, recomputed
        flags = recomputed(model)
        config = getattr(getattr(model, "config", None), "text_config", None) or getattr(model, "config", None)
        hidden = int(getattr(config, "hidden_size", 0) or 0)
        tokens = int(self.plan.get("seq_len") or 0) * int(self.plan.get("batch_size") or 1)
        per_layer = layer_working_bytes(SimpleNamespace(hidden=hidden), tokens, self.plan.get("backend", ""))
        facts = device_memory(torch)
        room = measured_room(**facts)
        kept = len(flags) - sum(flags)
        new = measured_keep(len(flags), kept, per_layer, room)
        if new > kept:
            new = keep_layers(model, new, self.plan.get("offload_layers"))
        self.measured = {"at_step": step, "layers": len(flags), "kept_before": kept, "kept": new,
                         "room_mb": round(room / MB), "per_layer_mb": round(per_layer / MB),
                         "estimated_extra_mb": round(max(0, new - kept) * per_layer / MB)}
        print(f"Measured room {self.measured['room_mb']} MB: {new} of {len(flags)} layers keep their activations "
              f"(the plan kept {kept}, about {self.measured['estimated_extra_mb']} MB more)", flush=True)
        return self.measured

    def step_end(self) -> bool:
        """After each optimizer step: the last loss flag read (step_report). True when the report changed."""
        bad, self.last, self.bad_loss = self.last, None, None
        if bad is not None and bool(bad):
            self.counts["nonfinite_loss_steps"] += 1
            return True
        return False

    def report(self) -> dict:
        """progress.json / metrics/techniques.json "techniques" ({} when every technique is off)."""
        if not self.on and limit(self.plan) == LIMIT:
            return {}
        found = {"on": sorted(self.on), "nonfinite_limit": limit(self.plan), **self.counts}
        if self.runtime is not None:
            found["fallbacks"] = dict(sorted(self.runtime.FALLBACKS.items()))
        if self.measured:
            found["recompute_measured"] = dict(self.measured)
        return found

    def callbacks(self, base: type, run_dir: Any, files: Any, trained: list, main: bool) -> list:
        """The TrainerCallback of the techniques ([] when every one is off: the run's callbacks of before)."""
        if not self.on:
            return []
        techniques = self

        def write(final: bool = False) -> None:
            if main and techniques.report():
                files.update_json(run_dir / files.PROGRESS, techniques=techniques.report())
                if final:
                    files.write_json(run_dir / files.METRICS / "techniques.json", techniques.report())

        class TechniquesCallback(base):
            def on_pre_optimizer_step(self, args, state, control, model=None, **_):
                techniques.empty_step(model, trained[0], state.global_step + 1)

            def on_step_end(self, args, state, control, model=None, **_):
                changed = techniques.step_end()
                measured = techniques.measure(model, state.global_step)
                if measured and main:
                    files.update_json(run_dir / files.PROGRESS, full_layers=measured["kept"])
                if changed or measured or (state.global_step % 50 == 0 and techniques.runtime is not None):
                    write()

            def on_train_end(self, args, state, control, **_):
                write(final=True)

        return [TechniquesCallback()]
