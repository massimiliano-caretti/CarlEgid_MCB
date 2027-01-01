"""
The worker of an embedding run (UNS-28): runs INSIDE the training Python (torch, sentence-transformers, peft for the
LoRA method), started by the supervisor as `train_kinds.py --worker plan.json [--from-checkpoint DIR]`. Local files
only (Hugging Face offline); trust_remote_code stays off (a model that needs it does not load).

  1. the retrieval of the base model is measured on the held-out split (pairs.py: recall@1/5/10, MRR@10, nDCG@10),
     once: a resume reads the measure of its start
  2. the training: the in-batch-negatives contrastive loss over shuffled batches (a seeded order per epoch), in
     mini-batches with a gradient cache when the plan says so (loss cached_in_batch); AdamW with a linear warm-up and
     decay; every optimizer step through the run's StepGuard (pause / stop / duty cycle / caps) and RunMeter; a
     checkpoint every checkpoint_steps and before every pause or stop (the model, the optimizer, the scheduler and the
     position in the data, so a resume goes on from the same batch)
  3. the same measure on the trained model; metrics/retrieval.json keeps both and their difference; the model is
     saved in <run>/model (a LoRA adapter merged into it first)
"""

from __future__ import annotations

import json
import os
import random
import signal
from pathlib import Path
from typing import Any

STATE = "trainer_state.pt"
ENCODE_BATCH = 64


# --------------------------------------------------------------------------- #
# Batches (pure: tested without torch)
# --------------------------------------------------------------------------- #

def batches_of(rows: list[dict], size: int, seed: int, epoch: int) -> list[list[dict]]:
    """The epoch's batches: a seeded shuffle, the same on every run; a last partial batch is kept when it has 2 rows
    (one row alone has no in-batch negative)."""
    order = list(rows)
    random.Random(seed * 100003 + epoch).shuffle(order)
    batches = [order[start:start + size] for start in range(0, len(order), max(1, size))]
    return [batch for batch in batches if len(batch) >= 2]


def columns(batch: list[dict]) -> list[list[str]]:
    """[anchors, positives] or [anchors, positives, negatives] when every row of the batch has a negative."""
    found = [[row["anchor"] for row in batch], [row["positive"] for row in batch]]
    if all(row.get("negative") for row in batch):
        found.append([row["negative"] for row in batch])
    return found


def schedule(step: int, total: int, warmup_ratio: float) -> float:
    """The learning-rate factor: a linear warm-up, then a linear decay to zero."""
    warm = max(1, int(total * warmup_ratio))
    if step < warm:
        return (step + 1) / warm
    return max(0.0, (total - step) / max(1, total - warm))


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def measure(model: Any, torch: Any, queries: list[str], corpus: list[str], relevant: list[set[int]]) -> dict:  # pragma: no cover - a model
    from engine.domains.science.mlresearch.training.kinds import pairs

    if not queries:
        return {"queries": 0}
    with torch.no_grad():
        q = model.encode(queries, batch_size=ENCODE_BATCH, convert_to_tensor=True, normalize_embeddings=True)
        d = model.encode(corpus, batch_size=ENCODE_BATCH, convert_to_tensor=True, normalize_embeddings=True)
        ranked = (q @ d.T).topk(min(10, len(corpus)), dim=1).indices.tolist()
    return pairs.scores(ranked, relevant)


def _load(job: dict, plan: dict, resume: Path | None) -> Any:  # pragma: no cover - a model
    from sentence_transformers import SentenceTransformer

    half = {"bf16": "bfloat16", "fp16": "float16"}.get(plan["dtype"]) if plan["method"] == "lora" else None
    model = SentenceTransformer(job["base_model"], device=plan["device"], local_files_only=True,
                                trust_remote_code=False, model_kwargs={"torch_dtype": half} if half else None)
    model.max_seq_length = int(plan["seq_len"])
    if plan["method"] == "lora":
        if resume is not None:
            model.load_adapter(str(resume / "model"))
        else:
            from peft import LoraConfig, TaskType
            model.add_adapter(LoraConfig(task_type=TaskType.FEATURE_EXTRACTION, r=16, lora_alpha=32,
                                         lora_dropout=0.05, target_modules="all-linear"))
    elif resume is not None:
        model = SentenceTransformer(str(resume / "model"), device=plan["device"], local_files_only=True)
        model.max_seq_length = int(plan["seq_len"])
    return model


def _save(model: Any, folder: Path, plan: dict, merge: bool) -> None:  # pragma: no cover - a model
    if plan["method"] == "lora" and merge:
        transformer = model[0]
        transformer.auto_model = transformer.auto_model.merge_and_unload()
    model.save(str(folder))


def worker(job_file: Path, resume: Path | None = None) -> int:  # pragma: no cover - needs torch + a model
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    plan, run_dir = job["plan"], Path(job["out_dir"])
    import torch
    from sentence_transformers import losses

    from engine.domains.science.mlresearch.training import run_files as files
    from engine.domains.science.mlresearch.training.kinds import pairs
    from engine.domains.science.mlresearch.training.run_meter import RunMeter
    from engine.domains.science.mlresearch.training.step_guard import GO, Limits, StepGuard

    seed, hyper = int(job.get("seed") or 42), job.get("hyper") or {}
    torch.manual_seed(seed)
    limits, extra = Limits.from_dict(job.get("limits")), job.get("limits") or {}
    guard = StepGuard(run_dir, limits, parent_pid=os.getppid(), resume_from=resume)
    signal.signal(signal.SIGTERM, lambda *_: guard.request("CarlEgid stops: checkpoint and pause"))
    meter = RunMeter(torch, plan["device"])
    model = _load(job, plan, resume)
    train, held, _, _ = pairs.split(Path(job["data_dir"]), seed)
    queries, corpus, relevant = pairs.eval_set(held)
    before_file = run_dir / files.METRICS / "retrieval_before.json"
    before = files.read_json(before_file) if resume else {}
    if not before:
        before = measure(model, torch, queries, corpus, relevant)
        files.write_json(before_file, before)
    cached = plan.get("loss") == "cached_in_batch"
    loss_fn = losses.CachedMultipleNegativesRankingLoss(model, mini_batch_size=int(plan["mini_batch"])) if cached \
        else losses.MultipleNegativesRankingLoss(model)
    trained = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trained, lr=float(plan["learning_rate"]),
                                  weight_decay=float(hyper.get("weight_decay") or 0.0))
    total = max(1, int(plan.get("total_steps") or 1))
    warmup = float(hyper.get("warmup_ratio") if hyper.get("warmup_ratio") is not None else 0.1)
    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda step: schedule(step, total, warmup))
    step, first_epoch, first_batch = 0, 0, 0
    if resume is not None and (resume / STATE).is_file():
        state = torch.load(resume / STATE, map_location="cpu", weights_only=False)
        optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"])
        step, first_epoch, first_batch = int(state["step"]), int(state["epoch"]), int(state["batch"])
    clip = float(hyper.get("max_grad_norm") if hyper.get("max_grad_norm") is not None else 1.0)
    every = max(1, int(extra.get("checkpoint_steps") or 50))
    autocast = plan["device"] == "cuda" and plan["dtype"] in ("bf16", "fp16")
    dtype = torch.bfloat16 if plan["dtype"] == "bf16" else torch.float16

    def checkpoint(epoch: int, batch: int):
        folder = run_dir / files.CHECKPOINTS / f"checkpoint-{step}"
        model.save(str(folder / "model"))
        torch.save({"optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(), "step": step,
                    "epoch": epoch, "batch": batch}, folder / STATE)
        return guard.checkpoint_saved()

    model.train()
    for epoch in range(first_epoch, int(plan["epochs"])):
        for index, batch in enumerate(batches_of(train, int(plan["batch_size"]), seed, epoch)):
            if epoch == first_epoch and index < first_batch:
                continue
            features = [model.tokenize(texts) for texts in columns(batch)]
            features = [{key: value.to(model.device) for key, value in feature.items()} for feature in features]
            tokens = int(sum(int(feature["attention_mask"].sum()) for feature in features))
            with torch.autocast(device_type="cuda", dtype=dtype, enabled=autocast):
                loss = loss_fn(features, None)
            loss.backward()
            if clip > 0:
                torch.nn.utils.clip_grad_norm_(trained, clip)
            optimizer.step()
            scheduler.step()
            optimizer.zero_grad(set_to_none=True)
            step += 1
            meter.step(tokens)
            decision = guard.step(step, tokens, float(loss.detach()))
            saved = checkpoint(epoch, index + 1) if (step % every == 0 or not decision.go) else GO
            if not decision.go or not saved.go:
                files.append_line(run_dir / files.METRICS / files.SEGMENTS, meter.summary())
                return guard.record_exit(decision if not decision.go else saved)
    files.append_line(run_dir / files.METRICS / files.SEGMENTS, meter.summary())
    model.eval()
    after = measure(model, torch, queries, corpus, relevant)
    files.write_json(run_dir / files.METRICS / "retrieval.json", pairs.compared(before, after))
    _save(model, run_dir / "model", plan, merge=True)
    print(f"Embedding model saved in {run_dir / 'model'}: nDCG@10 {before.get('ndcg@10')} -> {after.get('ndcg@10')}",
          flush=True)
    return guard.record_exit(GO)
