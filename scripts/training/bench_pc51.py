"""
PC-5.1: the owner's GPU measurement of CarlEgid's own training techniques (lora_techniques.py) on Qwen3-1.7B QLoRA
rank 16. Each technique runs ALONE against the baseline of its own backend: the same model, token batches
(lora_bench_data.py), seed, steps and layers kept, every variant in a fresh process, the variants in turn for
--rounds rounds. Written: a table of median step time, peak VRAM, final loss and the largest |loss - baseline| of any
step, and a keep verdict per technique. Nothing here runs by itself: the owner starts it when the GPU is free.

    <training python> scripts/training/bench_pc51.py --model ~/00_MODELLI_LLM/<Qwen3-1.7B HF folder> \
        --out data/training/bench_pc51.json            (--dry-run: the runs and the duration estimate only)

  backend carlegid         baseline, compact_rows, precise_loss    (the PyTorch chunked loss they change)
  backend carlegid_triton  baseline, step_report, recompute_measured (the owner's usual engine)
Both with the worker's defaults: QLoRA nf4 + double quantisation, LoRA dropout 0.05, AdamW, bf16 autocast, the
layers kept without recomputation that the plan's rule gives for the free VRAM (train_lora's recompute auto).

Verdict, fixed before any run: the loss is equal when every step's |loss - baseline| <= LOSS_TOLERANCE (0.02, about
3x the run-to-run spread of one step measured in docs/research/2026-11-30-trk2-D.md). Then
  speed techniques (compact_rows, recompute_measured): KEEP when the median step is at least FASTER (2 %) shorter,
    or the peak at least LEANER (3 %) lower while no more than SLOWER (1 %) longer;
  numerics / guard techniques (precise_loss, step_report): KEEP when no more than 1 % slower and 1 % more memory.
Otherwise DROP; a technique that failed to run is ERROR. The merge rounding of an export (rank 15) is not a
training step: TRK2-F measured it (docs/research/2026-11-30-trk2-F.md).
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
DEFAULT_OUT = ROOT / "data" / "training" / "bench_pc51.json"
VARIANTS = (("carlegid", ""), ("carlegid", "compact_rows"), ("carlegid", "precise_loss"),
            ("carlegid_triton", ""), ("carlegid_triton", "step_report"), ("carlegid_triton", "recompute_measured"))
SPEED = ("compact_rows", "recompute_measured")
LOSS_TOLERANCE = 0.02
FASTER, LEANER, SLOWER = 0.02, 0.03, 0.01
LOAD_S = 45                                     # starting a child and loading the 4-bit model (estimate)
STEP_S = {"carlegid": 1.9, "carlegid_triton": 1.3}   # 1,024 x 2 tokens on an 8 GB laptop card (estimate)
MB = 1 << 20


# --------------------------------------------------------------------------- #
# The table and the verdict (pure)
# --------------------------------------------------------------------------- #

def _median(values: list) -> float | None:
    values = [v for v in values if isinstance(v, (int, float))]
    return round(statistics.median(values), 4) if values else None


def summarise(rows: list[dict]) -> list[dict]:
    """One line per variant over the rounds: median step time and peak, the final loss (mean of the last 5 steps)
    and the largest |loss - its baseline's| of any step in the same round."""
    baselines = {(row["round"], row["backend"]): row for row in rows if not row.get("technique") and "losses" in row}
    lines = []
    for backend, technique in VARIANTS:
        mine = [row for row in rows if row.get("backend") == backend and (row.get("technique") or "") == technique]
        good = [row for row in mine if "losses" in row]
        diffs = []
        for row in good:
            base = baselines.get((row["round"], backend))
            if base is not None:
                diffs += [abs(a - b) for a, b in zip(row["losses"], base["losses"])]
        lines.append({"backend": backend, "technique": technique or "baseline", "runs": len(good),
                      "errors": [row["error"] for row in mine if "error" in row][:2],
                      "step_s": _median([row.get("step_s") for row in good]),
                      "peak_mb": _median([row.get("torch_peak_mb") for row in good]),
                      "final_loss": _median([sum(row["losses"][-5:]) / len(row["losses"][-5:]) for row in good
                                             if row["losses"]]),
                      "loss_max_diff": round(max(diffs), 5) if diffs else None,
                      "layers_kept": _median([row.get("full_layers") for row in good])})
    return lines


def verdict(line: dict, base: dict | None) -> str:
    """keep | drop | error for one technique's line against its baseline's (the rule of the module's text)."""
    if line["technique"] == "baseline":
        return ""
    if not line["runs"] or not base or not base["runs"] or line["step_s"] is None or base["step_s"] is None:
        return "error"
    if line["loss_max_diff"] is None or line["loss_max_diff"] > LOSS_TOLERANCE:
        return "drop"
    time_ratio = line["step_s"] / base["step_s"]
    memory_ratio = (line["peak_mb"] or 0) / (base["peak_mb"] or 1)
    if line["technique"] in SPEED:
        faster = time_ratio <= 1 - FASTER
        leaner = memory_ratio <= 1 - LEANER and time_ratio <= 1 + SLOWER
        return "keep" if faster or leaner else "drop"
    return "keep" if time_ratio <= 1 + SLOWER and memory_ratio <= 1 + SLOWER else "drop"


def table(lines: list[dict]) -> list[str]:
    """The Markdown table, with the verdicts."""
    bases = {line["backend"]: line for line in lines if line["technique"] == "baseline"}
    out = ["| backend | technique | runs | median step s | peak VRAM MB | final loss | max abs loss diff | layers kept "
           "| verdict |", "|---|---|---|---|---|---|---|---|---|"]
    for line in lines:
        line["verdict"] = verdict(line, bases.get(line["backend"]))
        cells = [line["backend"], line["technique"], line["runs"], line["step_s"], line["peak_mb"], line["final_loss"],
                 line["loss_max_diff"], line["layers_kept"], line["verdict"]]
        out.append("| " + " | ".join("" if cell is None else str(cell) for cell in cells) + " |")
    return out


def estimate_s(rounds: int, warmup: int, steps: int, seq: int, batch: int) -> int:
    """The whole measurement's duration (seconds, before any wait for a cool or free GPU): a rough upper estimate."""
    scale = seq * batch / 2048
    return int(rounds * sum(LOAD_S + (warmup + steps) * STEP_S[backend] * scale for backend, _ in VARIANTS))


def child_command(python: str, args, data: Path, backend: str, technique: str, limit_c: int) -> list[str]:
    return [python, str(Path(__file__).resolve()), "--child", "--backend", backend, "--technique", technique,
            "--model", args.model, "--data", str(data), "--seq", str(args.seq), "--batch", str(args.batch),
            "--rank", str(args.rank), "--seed", str(args.seed), "--warmup", str(args.warmup), "--steps",
            str(args.steps), "--dropout", str(args.dropout), "--max-temp", str(limit_c)]


# --------------------------------------------------------------------------- #
# One variant (a fresh process of the training Python)
# --------------------------------------------------------------------------- #

def model_facts(folder: str):
    """lora_memory's facts of a local HF folder from config.json and the weight files (torch-free)."""
    from types import SimpleNamespace
    config = json.loads((Path(folder) / "config.json").read_text(encoding="utf-8"))
    text = {**config, **config["text_config"]} if isinstance(config.get("text_config"), dict) else config
    weights = sum(path.stat().st_size for path in Path(folder).glob("*.safetensors"))
    return SimpleNamespace(params_b=weights / 2 / 1e9, n_layers=int(text["num_hidden_layers"]),
                           hidden=int(text["hidden_size"]), vocab=int(text.get("vocab_size") or 32000))


def planned_layers(args, free_mb: float) -> int:
    """The layers a run's plan keeps without recomputation for this free VRAM (train_lora's rule, recompute auto)."""
    from lora_memory import estimate_mb, recompute_plan
    facts = model_facts(args.model)
    need = estimate_mb(facts, "4bit", args.seq, args.batch, args.rank, True, 0, None, False)
    return recompute_plan(facts, args.seq, args.batch, need, int(free_mb * 0.90), args.backend, False)[0]


def child(args) -> dict:                                    # pragma: no cover - needs a GPU and a model
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    import torch

    import lora_bench_child as bench
    from lora_techniques import MEASURE_AT, Techniques
    torch.manual_seed(args.seed)
    data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    load = argparse.Namespace(backend=args.backend, model=args.model, seq=args.seq, method="qlora", rank=args.rank,
                              seed=args.seed, dropout=args.dropout, quantization="", kernels="kept",
                              base_dtype="compute" if args.backend == "carlegid_triton" else "fp32",
                              full_layers=planned_layers(args, torch.cuda.mem_get_info()[0] / MB), offload_layers=-1,
                              compile=False, bucket=0)
    model = bench.load(load, torch)
    bench.reinit_lora(model, args.seed, torch)
    plan = {"techniques": {args.technique: True} if args.technique else {}, "seq_len": args.seq,
            "batch_size": args.batch, "backend": args.backend}
    techniques = Techniques(plan, torch)
    model.train()
    trainable = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=2e-4)
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    losses, times, tokens, kept_at_start = [], [], [], load.full_layers
    for step, batch in enumerate(data["batches"][:args.warmup + args.steps]):
        inputs = {k: v.to("cuda") for k, v in bench.tensors(batch, data["pad_id"], torch).items()}
        torch.cuda.synchronize()
        started = time.perf_counter()
        with torch.autocast("cuda", dtype=torch.bfloat16):
            loss = techniques.seen(bench.loss_of(load, model, inputs, torch))
        loss.backward()
        norm = torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        if "step_report" in techniques.on:                  # the worker's join: device side, read after the step
            flag = techniques.flag((~torch.isfinite(norm)).float())
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        if "step_report" in techniques.on:
            techniques.step_end()
            del flag
        measured = techniques.measure(model, step + 1) if step + 1 == MEASURE_AT else {}
        if measured:
            load.full_layers = measured["kept"]
        torch.cuda.synchronize()
        times.append(time.perf_counter() - started)
        losses.append(float(loss.detach()))
        tokens.append(int((inputs["labels"][..., 1:] != -100).sum()))
        if args.max_temp and step % 5 == 4 and bench._gpu_temp() >= args.max_temp:
            return {"error": f"GPU at {bench._gpu_temp()} C: stopped (limit {args.max_temp})", "losses": losses}
    measured_times = sorted(times[args.warmup:])
    return {"losses": [round(x, 5) for x in losses], "step_times": [round(x, 4) for x in times],
            "step_s": round(measured_times[len(measured_times) // 2], 4),
            "tokens_per_s": round(sum(tokens[args.warmup:]) / sum(times[args.warmup:]), 1),
            "torch_peak_mb": round(torch.cuda.max_memory_allocated() / MB), "full_layers": load.full_layers,
            "full_layers_planned": kept_at_start, "techniques": techniques.report(), "versions": bench.versions()}


# --------------------------------------------------------------------------- #
# The measurement
# --------------------------------------------------------------------------- #

def run_variant(python: str, args, data: Path, backend: str, technique: str, limit_c: int) -> dict:
    """One variant in its own process (pragma: the GPU), with nvidia-smi's per-process peak beside torch's."""
    from lora_backend_bench import PeakSampler, child_env
    command = child_command(python, args, data, backend, technique, limit_c)
    started = time.time()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               env=child_env(argparse.Namespace(alloc="expandable")))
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
        {"error": " | ".join((err.strip().splitlines() or ["no output"])[-3:])}
    row.update(backend=backend, technique=technique, smi_peak_mb=sampler.peak_mb, max_temp_c=sampler.max_temp,
               sm_clock_mhz=sampler.median_clock(), wall_s=round(time.time() - started, 1))
    return row


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True, help="the local Qwen3-1.7B Hugging Face folder (never downloaded)")
    parser.add_argument("--python", default=sys.executable, help="the training Python (default: this one)")
    parser.add_argument("--seq", type=int, default=1024)
    parser.add_argument("--batch", type=int, default=2)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument("--dropout", type=float, default=0.05, help="LoRA dropout (the worker's default)")
    parser.add_argument("--rounds", type=int, default=2, help="every variant this many times, in turn")
    parser.add_argument("--cool-c", type=int, default=60, help="wait for the GPU this cool before each variant")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--dry-run", action="store_true", help="print the runs and the duration estimate, run nothing")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--backend", default="", help=argparse.SUPPRESS)
    parser.add_argument("--technique", default="", help=argparse.SUPPRESS)
    parser.add_argument("--data", default="", help=argparse.SUPPRESS)
    parser.add_argument("--max-temp", type=int, default=0, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.child:                                          # pragma: no cover - needs a GPU
        print(json.dumps(child(args)), flush=True)
        return 0
    minutes = estimate_s(args.rounds, args.warmup, args.steps, args.seq, args.batch) / 60
    runs = [(index, backend, technique) for index in range(args.rounds) for backend, technique in VARIANTS]
    print(f"{len(runs)} runs ({args.rounds} rounds x {len(VARIANTS)} variants), about {minutes:.0f} minutes of GPU "
          "plus the waits for a cool, free GPU", flush=True)
    if args.dry_run:
        for index, backend, technique in runs:
            print(f"round {index + 1}: {backend} {technique or 'baseline'}")
        return 0
    return measure(args, runs)                              # pragma: no cover - needs a GPU


def measure(args, runs: list) -> int:                       # pragma: no cover - needs a GPU and a model
    from lora_backend_bench import slowdown_c, wait_until_free
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = out.parent / f"bench_pc51_batches_{args.seq}x{args.batch}.json"
    if not data.exists():
        done = subprocess.run([args.python, str(HERE / "lora_bench_child.py"), "--backend", "peft", "--model",
                               args.model, "--data", "-", "--prepare", str(data), "--seq", str(args.seq), "--batch",
                               str(args.batch), "--warmup", str(args.warmup), "--steps", str(args.steps)],
                              capture_output=True, text=True, env={**os.environ, "HF_HUB_OFFLINE": "1"})
        print(done.stdout.strip() or done.stderr.strip()[-2000:], flush=True)
    limit_c = slowdown_c()
    rows = []
    for index, backend, technique in runs:
        if not wait_until_free(limit_c, args.cool_c):
            break
        row = {**run_variant(args.python, args, data, backend, technique, limit_c - 2), "round": index}
        print(json.dumps({k: v for k, v in row.items() if k not in ("losses", "step_times", "versions")}), flush=True)
        rows.append(row)
    lines = summarise(rows)
    text = table(lines)
    keys = ("seq", "batch", "rank", "seed", "warmup", "steps", "dropout", "rounds")
    setup = {key: getattr(args, key) for key in keys}
    out.write_text(json.dumps({"model": Path(args.model).name, "setup": setup, "loss_tolerance": LOSS_TOLERANCE,
                               "lines": lines, "rows": rows}, indent=1), encoding="utf-8")
    print("\n".join(text), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
