"""
CA-9: SimPO against DPO on this machine's GPU, on the SAME preference pairs: the held-out preference accuracy and the
peak VRAM of each objective, as the worker trains them (lora_dpo.dpo_loss, lora_prefs.simpo_loss). SimPO becomes the
proposed preference objective on 8 GB only if its held-out accuracy is at least DPO's at no more than DPO's peak VRAM
(the pre-registered rule, decide()); the switch is proposed, never flipped here.

The pairs (offline, deterministic, no download): one per docs section (lora_bench_data.sections, docs/**/*.md) -
"What does the section H of F say?" -> chosen = that section's text, rejected = the text of a section of ANOTHER file
(a plausible, well-formed but wrong answer; both cut to MAX_ANSWER_CHARS so length tells nothing). Held out: every
section of the files whose name hashes into HELD_SHARE (crc32), so a held-out prompt never comes from a trained file.
The pairs are written once to <work>/pairs.json and reused (their sha256 is in every row: rows of other pairs are
never compared).

Each objective runs in a fresh process of this Python (--child): the base model in QLoRA through the worker's own
loader (lora_bench_child.load, the LoRA start re-initialised from the seed per module name), the same seed, steps,
pairs per step, rank and learning rate (5e-5: lora_dpo.MAX_LEARNING_RATE, what the planner gives both objectives);
before and after training the held-out pairs are scored (mean and sum of the answer tokens' log-probabilities).

  held-out accuracy   share of held-out pairs whose chosen answer has the higher MEAN log-probability (the measure
                      rewards/accuracy uses); reward_accuracy: DPO's implicit reward (the sums' change from the
                      base) of the chosen above the rejected's
  peak VRAM           torch.cuda.max_memory_allocated over the training steps (and nvidia-smi's per-process peak)

The GPU is shared: before each objective it waits while a chat is in progress, ComfyUI is busy or the GPU is hot
(lora_backend_bench.busy_reason / wait_until_free); it never asks CarlEgid to release its models.

    ~/miniforge3/bin/python scripts/training/pref_objective_bench.py --model <HF folder> --objectives dpo,simpo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
DEFAULT_OUT = ROOT / "data" / "training" / "pref_objective_bench.json"
OBJECTIVES = ("dpo", "simpo")
MAX_ANSWER_CHARS = 480
HELD_SHARE = 0.2
TRAIN_PAIRS, HELD_PAIRS = 240, 120


# --------------------------------------------------------------------------- #
# The pairs (pure)
# --------------------------------------------------------------------------- #

def _cut(text: str, limit: int = MAX_ANSWER_CHARS) -> str:
    return text[:limit].rstrip()


def held_file(name: str, share: float = HELD_SHARE) -> bool:
    return zlib.crc32(name.encode("utf-8")) % 1000 < share * 1000


def build_pairs(sections: list[tuple[str, str, str]], train_count: int = TRAIN_PAIRS, held_count: int = HELD_PAIRS,
                share: float = HELD_SHARE) -> tuple[list[dict], list[dict]]:
    """(train pairs, held-out pairs) from (file, heading, body) sections; rejected = another file's section, chosen
    from the same side of the split (a held-out pair never shows a trained answer)."""
    seen, unique = set(), []
    for name, heading, body in sections:
        key = (heading.strip().lower(), _cut(body))
        if key not in seen:
            seen.add(key)
            unique.append((name, heading, _cut(body)))
    sides: dict[bool, list[tuple[str, str, str]]] = {False: [], True: []}
    for row in unique:
        sides[held_file(row[0], share)].append(row)
    out: dict[bool, list[dict]] = {False: [], True: []}
    for held, rows in sides.items():
        order = sorted(range(len(rows)), key=lambda i: zlib.crc32(f"{rows[i][0]}#{rows[i][1]}".encode()))
        for position, index in enumerate(order):
            name, heading, body = rows[index]
            for step in range(1, len(order)):
                other = rows[order[(position + step) % len(order)]]
                if other[0] != name and other[2] != body:
                    out[held].append({"id": f"{'held' if held else 'train'}-{len(out[held])}", "file": name,
                                      "prompt": f"What does the section \"{heading}\" of {name} say?",
                                      "chosen": body, "rejected": other[2]})
                    break
    return out[False][:train_count], out[True][:held_count]


def pairs_digest(train: list[dict], held: list[dict]) -> str:
    return hashlib.sha256(json.dumps([train, held], sort_keys=True).encode("utf-8")).hexdigest()


def load_or_build(path: Path, root: Path = ROOT, train_count: int = TRAIN_PAIRS,
                  held_count: int = HELD_PAIRS) -> dict:
    """The pairs written once (later runs reuse them: the docs may change between two objectives)."""
    if Path(path).is_file():
        return json.loads(Path(path).read_text(encoding="utf-8"))
    from lora_bench_data import sections
    train, held = build_pairs(sections(root), train_count, held_count)
    data = {"source": "docs/**/*.md sections (lora_bench_data.sections)", "train": train, "held": held,
            "sha256": pairs_digest(train, held)}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


# --------------------------------------------------------------------------- #
# Scores and the decision (pure)
# --------------------------------------------------------------------------- #

def accuracy(scores: list[dict]) -> float | None:
    """Share of pairs whose chosen answer has the higher mean log-probability (rewards/accuracy's measure)."""
    if not scores:
        return None
    return sum(1 for s in scores if s["chosen_mean"] > s["rejected_mean"]) / len(scores)


def reward_accuracy(before: list[dict], after: list[dict]) -> float | None:
    """Share of pairs whose chosen answer gained more log-probability (sum) than the rejected one: DPO's reward."""
    if not before or len(before) != len(after):
        return None
    wins = sum(1 for b, a in zip(before, after)
               if (a["chosen_sum"] - b["chosen_sum"]) > (a["rejected_sum"] - b["rejected_sum"]))
    return wins / len(before)


def outcomes(scores: list[dict]) -> list[bool]:
    return [s["chosen_mean"] > s["rejected_mean"] for s in scores]


def decide(rows: list[dict]) -> dict:
    """The pre-registered rule: propose SimPO only if its held-out accuracy >= DPO's and its peak VRAM <= DPO's.
    'not measured' when either run is missing, failed or scored other pairs (never a proposal then)."""
    by = {row.get("objective"): row for row in rows}
    dpo, simpo = by.get("dpo"), by.get("simpo")
    missing = [name for name, row in (("dpo", dpo), ("simpo", simpo))
               if not row or row.get("error") or row.get("held_accuracy") is None or not row.get("torch_peak_mb")]
    if missing:
        return {"verdict": "not measured", "reason": f"no complete run of {', '.join(missing)}", "proposed": None}
    if dpo.get("pairs_sha256") != simpo.get("pairs_sha256"):
        return {"verdict": "not measured", "reason": "the two runs scored different pairs", "proposed": None}
    accurate = simpo["held_accuracy"] >= dpo["held_accuracy"]
    lean = simpo["torch_peak_mb"] <= dpo["torch_peak_mb"]
    facts = (f"held-out accuracy SimPO {simpo['held_accuracy']:.3f} vs DPO {dpo['held_accuracy']:.3f}; "
             f"peak VRAM SimPO {simpo['torch_peak_mb']} MB vs DPO {dpo['torch_peak_mb']} MB")
    a, b = paired_discordance(dpo.get("held_after") or [], simpo.get("held_after") or [])
    stats = {"dpo_only": a, "simpo_only": b, "mcnemar_p": _mcnemar(a, b)}
    if accurate and lean:
        return {"verdict": "propose simpo", "reason": facts, "proposed": "simpo", "paired": stats,
                "note": "proposed to the owner: the default objective is not changed here"}
    why = [] if accurate else ["lower accuracy"]
    why += [] if lean else ["more VRAM"]
    return {"verdict": "keep dpo", "reason": f"SimPO has {' and '.join(why)}: {facts}", "proposed": None,
            "paired": stats}


def paired_discordance(dpo_scores: list[dict], simpo_scores: list[dict]) -> tuple[int, int]:
    """(pairs only DPO ranks right, pairs only SimPO ranks right) over the same held-out pairs."""
    if len(dpo_scores) != len(simpo_scores):
        return 0, 0
    left, right = outcomes(dpo_scores), outcomes(simpo_scores)
    return sum(1 for x, y in zip(left, right) if x and not y), sum(1 for x, y in zip(left, right) if y and not x)


def _mcnemar(b: int, c: int) -> float:
    sys.path.insert(0, str(HERE.parent / "bench"))
    from paired_stats import mcnemar_exact
    return round(mcnemar_exact(b, c), 4)


def summary_row(row: dict) -> dict:
    return {key: row.get(key) for key in ("objective", "held_accuracy", "held_accuracy_before", "reward_accuracy",
                                          "torch_peak_mb", "smi_peak_mb", "step_s", "first_loss", "last_loss",
                                          "wall_s", "error")}


# --------------------------------------------------------------------------- #
# One objective, in a fresh process (needs torch, a GPU and the model)
# --------------------------------------------------------------------------- #

def _score(model, items: list[dict], pad: int, torch) -> list[dict]:   # pragma: no cover - needs a model
    import lora_dpo
    import lora_prefs
    model.eval()
    out = []
    with torch.no_grad(), torch.autocast("cuda", dtype=torch.bfloat16):
        for item in items:
            inputs = {k: v.to("cuda") for k, v in lora_dpo.collate_pairs([item], pad, torch).items()}
            total, mean = lora_prefs._answer_stats(model, inputs, torch)
            out.append({"chosen_mean": float(mean[0]), "rejected_mean": float(mean[1]),
                        "chosen_sum": float(total[0]), "rejected_sum": float(total[1])})
    model.train()
    return out


def child(args) -> dict:                                     # pragma: no cover - needs a GPU and a model
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    import torch
    from transformers import AutoTokenizer

    import lora_dpo
    import lora_prefs
    from lora_bench_child import load, reinit_lora
    torch.manual_seed(args.seed)
    data = json.loads(Path(args.pairs).read_text(encoding="utf-8"))
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
    train = lora_dpo.encode_pairs(data["train"], tokenizer, args.seq)
    held = lora_dpo.encode_pairs(data["held"], tokenizer, args.seq)
    loader = argparse.Namespace(backend="peft", model=args.model, method="qlora", seq=args.seq, rank=args.rank,
                                seed=args.seed, dropout=0.0, base_dtype=args.base_dtype, full_layers=0,
                                offload_layers=-1, kernels="")
    model = load(loader, torch)
    reinit_lora(model, args.seed, torch)
    before = _score(model, held, pad, torch)                 # a fresh LoRA (B = 0): the base model
    model.train()
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    loss_of = {"dpo": lambda m, b: lora_dpo.dpo_loss(m, b, lora_dpo.DEFAULT_BETA, torch),
               "simpo": lambda m, b: lora_prefs.simpo_loss(m, b, lora_prefs.DEFAULT_SIMPO_BETA,
                                                           lora_prefs.DEFAULT_SIMPO_GAMMA, torch)}[args.child]
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    losses, times, accuracies = [], [], []
    for step in range(args.steps):
        batch = [train[(step * args.pairs_per_step + row) % len(train)] for row in range(args.pairs_per_step)]
        inputs = {k: v.to("cuda") for k, v in lora_dpo.collate_pairs(batch, pad, torch).items()}
        started = time.perf_counter()
        with torch.autocast("cuda", dtype=torch.bfloat16):
            loss, metrics = loss_of(model, inputs)
        loss.backward()
        torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        torch.cuda.synchronize()
        times.append(time.perf_counter() - started)
        losses.append(round(float(loss.detach()), 5))
        accuracies.append(metrics.get("rewards/accuracy"))
    peak = round(torch.cuda.max_memory_allocated() / 2 ** 20)
    reserved = round(torch.cuda.max_memory_reserved() / 2 ** 20)
    after = _score(model, held, pad, torch)
    ordered = sorted(times[1:] or times)
    return {"objective": args.child, "pairs_sha256": data.get("sha256"), "train_pairs": len(train),
            "held_pairs": len(held), "steps": args.steps, "pairs_per_step": args.pairs_per_step, "lr": args.lr,
            "seq": args.seq, "rank": args.rank, "seed": args.seed, "base_dtype": args.base_dtype,
            "losses": losses, "train_accuracy": accuracies, "first_loss": losses[0] if losses else None,
            "last_loss": losses[-1] if losses else None, "step_s": round(ordered[len(ordered) // 2], 4),
            "torch_peak_mb": peak, "torch_reserved_mb": reserved,
            "held_accuracy_before": accuracy(before), "held_accuracy": accuracy(after),
            "reward_accuracy": reward_accuracy(before, after), "held_before": before, "held_after": after}


# --------------------------------------------------------------------------- #
# The measurement
# --------------------------------------------------------------------------- #

def run_objective(objective: str, args, pairs: Path, limit_c: int) -> dict:   # pragma: no cover - needs the GPU
    from lora_backend_bench import FEAR_HEADROOM_C, PeakSampler
    command = [sys.executable, str(Path(__file__).resolve()), "--child", objective, "--model", args.model,
               "--pairs", str(pairs), "--seq", str(args.seq), "--rank", str(args.rank), "--seed", str(args.seed),
               "--steps", str(args.steps), "--pairs-per-step", str(args.pairs_per_step), "--lr", str(args.lr),
               "--base-dtype", args.base_dtype]
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONNOUSERSITE": "1",
           "PYTORCH_ALLOC_CONF": "expandable_segments:True"}
    started = time.time()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                               cwd=str(ROOT))
    sampler = PeakSampler(process.pid)
    sampler.start()
    try:
        out, err = process.communicate(timeout=args.timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        out, err = process.communicate()
        err += f"\nover {args.timeout} s"
    sampler.stop()
    lines = [line for line in out.splitlines() if line.startswith("{")]
    row = json.loads(lines[-1]) if process.returncode == 0 and lines else \
        {"objective": objective, "error": (err.strip().splitlines() or ["no output"])[-3:]}
    if sampler.max_temp >= limit_c - FEAR_HEADROOM_C:
        row["hot"] = f"the GPU reached {sampler.max_temp} C"
    row.update(smi_peak_mb=sampler.peak_mb, max_temp_c=sampler.max_temp, sm_clock_mhz=sampler.median_clock(),
               wall_s=round(time.time() - started, 1))
    return row


def main(argv: list[str] | None = None) -> int:              # pragma: no cover - needs the GPU
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True, help="a local Hugging Face folder (nothing is downloaded)")
    parser.add_argument("--objectives", default="dpo,simpo")
    parser.add_argument("--seq", type=int, default=256)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--steps", type=int, default=120)
    parser.add_argument("--pairs-per-step", type=int, default=2)
    parser.add_argument("--lr", type=float, default=5e-5, help="both objectives (lora_dpo.MAX_LEARNING_RATE)")
    parser.add_argument("--base-dtype", default="compute", choices=("fp32", "compute"),
                        help="QLoRA: norms / embeddings in fp32 (peft's preparation) or bf16 (less VRAM)")
    parser.add_argument("--cool-c", type=int, default=0, help="wait until the GPU is this cool before each run")
    parser.add_argument("--timeout", type=int, default=560)
    parser.add_argument("--work", default="", help="where pairs.json is written once (default: beside --out)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="the report (rows of the other objectives kept)")
    parser.add_argument("--child", choices=OBJECTIVES, help=argparse.SUPPRESS)
    parser.add_argument("--pairs", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        print(json.dumps(child(args)), flush=True)
        return 0
    from lora_backend_bench import slowdown_c, wait_until_free
    work = Path(args.work or Path(args.out).parent / "pref_bench_work")
    pairs_file = work / "pairs.json"
    data = load_or_build(pairs_file)
    print(json.dumps({"pairs": pairs_file.as_posix(), "train": len(data["train"]), "held": len(data["held"]),
                      "sha256": data["sha256"][:16]}), flush=True)
    limit_c = slowdown_c()
    rows = []
    for objective in args.objectives.split(","):
        if not wait_until_free(limit_c, args.cool_c):
            rows.append({"objective": objective, "error": "the GPU stayed busy (chat, ComfyUI or heat): not run"})
            break
        row = run_objective(objective, args, pairs_file, limit_c)
        print(json.dumps(summary_row(row)), flush=True)
        rows.append(row)
    out = Path(args.out)
    kept = []
    if out.is_file():
        names = {row["objective"] for row in rows}
        kept = [row for row in json.loads(out.read_text(encoding="utf-8")).get("rows", [])
                if row.get("objective") not in names and row.get("pairs_sha256") == data["sha256"]]
    rows = kept + rows
    report = {"model": Path(args.model).name, "pairs_sha256": data["sha256"], "rule": decide.__doc__.split("\n")[0],
              "decision": decide(rows), "summary": [summary_row(row) for row in rows], "rows": rows}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report["decision"]), flush=True)
    return 0


__all__ = ["accuracy", "build_pairs", "decide", "held_file", "load_or_build", "outcomes", "pairs_digest",
           "paired_discordance", "reward_accuracy"]


if __name__ == "__main__":
    sys.exit(main())
