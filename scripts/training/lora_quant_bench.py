"""
FEAT-16: the QLoRA base variants measured on THIS machine, against the plan's own (NF4 with double quantisation).
Each variant (hyperparams.QUANTIZATIONS: nf4_dq, nf4, fp4_dq, fp4, int8) trains the same base model on the same token
batches, rank, seed and backend in a fresh process (lora_bench_child.py --quantization, the worker's own loader), and
records the median step time, trained tokens/s, torch's peak allocated memory, nvidia-smi's per-process peak and the
loss of every step; the losses are compared with the reference's (the same batches, the same adapter start).

    ~/miniforge3/bin/python scripts/training/lora_quant_bench.py --model <HF folder> --out rows.json

The GPU is shared: before each variant it waits while a chat is in progress (CarlEgid's /api/chat-active/all), while
ComfyUI holds the GPU busy and while the GPU is hot (lora_backend_bench.py's checks), and while a variant runs it
looks for a chat every few seconds: a chat stops the variant at once (it yields), and the variant runs again once the
chat is over (at most --retries times). Nothing is installed, downloaded or written outside --out and --work.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

VARIANTS = ("nf4_dq", "nf4", "fp4_dq", "fp4", "int8")     # engine hyperparams.QUANTIZATIONS, the reference first
CHAT_POLL_S = 3


def compare(rows: list[dict]) -> list[dict]:
    """Each row with its gaps to the first one that trained (the reference): loss, speed, memory."""
    reference = next((row for row in rows if row.get("losses") and not row.get("error")), None)
    if reference is None:
        return rows
    for row in rows:
        if row is reference or not row.get("losses") or row.get("error"):
            continue
        pairs = list(zip(row["losses"], reference["losses"]))
        tail = min(5, len(pairs))
        row["loss_max_diff"] = round(max(abs(a - b) for a, b in pairs), 5)
        row["loss_tail_diff"] = round(sum(a - b for a, b in pairs[-tail:]) / tail, 5)
        row["speed_vs_reference"] = round(row["tokens_per_s"] / reference["tokens_per_s"], 3)
        row["peak_mb_vs_reference"] = row["torch_peak_mb"] - reference["torch_peak_mb"]
    return rows


def command(args, variant: str) -> list[str]:
    line = [sys.executable, str(HERE / "lora_bench_child.py"), "--backend", args.backend, "--model", args.model,
            "--data", str(args.data), "--method", "qlora", "--seq", str(args.seq), "--batch", str(args.batch),
            "--rank", str(args.rank), "--seed", str(args.seed), "--warmup", str(args.warmup), "--steps",
            str(args.steps), "--dropout", str(args.dropout), "--quantization", variant]
    if args.backend == "carlegid_triton":
        line += ["--kernels", "kept", "--base-dtype", "compute"]
    return line


def run_variant(args, variant: str, limit_c: int) -> dict:                 # pragma: no cover - needs the GPU
    from lora_backend_bench import FEAR_HEADROOM_C, PeakSampler, chats_active

    line = command(args, variant) + ["--max-temp", str(limit_c - FEAR_HEADROOM_C)]
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONNOUSERSITE": "1",
           "PYTORCH_ALLOC_CONF": "expandable_segments:True"}
    started = time.time()
    process = subprocess.Popen(line, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                               cwd=str(args.work))
    sampler = PeakSampler(process.pid)
    sampler.start()
    yielded = False
    while process.poll() is None:
        if chats_active():
            process.kill()                               # a chat started: the GPU goes back to it at once
            yielded = True
            break
        if time.time() - started > args.timeout:
            process.kill()
            break
        time.sleep(CHAT_POLL_S)
    out, err = process.communicate()
    sampler.stop()
    lines = [text for text in out.splitlines() if text.startswith("{")]
    if yielded:
        row = {"variant": variant, "error": "yielded: a chat started"}
    elif process.returncode == 0 and lines:
        row = {"variant": variant, **json.loads(lines[-1])}
    else:
        row = {"variant": variant, "error": (err.strip().splitlines() or ["no output"])[-3:]}
    row.update(smi_peak_mb=sampler.peak_mb, max_temp_c=sampler.max_temp, sm_clock_mhz=sampler.median_clock(),
               wall_s=round(time.time() - started, 1), yielded=yielded)
    return row


def main(argv: list[str] | None = None) -> int:                           # pragma: no cover - needs the GPU
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True, help="a local Hugging Face folder (nothing is downloaded)")
    parser.add_argument("--variants", default=",".join(VARIANTS), help="comma-separated, the reference first")
    parser.add_argument("--backend", default="carlegid_triton", help="the backend every variant trains with")
    parser.add_argument("--seq", type=int, default=1024)
    parser.add_argument("--batch", type=int, default=2)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--dropout", type=float, default=0.0)
    parser.add_argument("--cool-c", type=int, default=60, help="wait until the GPU is this cool before each variant")
    parser.add_argument("--retries", type=int, default=2, help="runs again of a variant that yielded to a chat")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per variant")
    parser.add_argument("--data", default="", help="the token batches (lora_bench_data.py; made when absent)")
    parser.add_argument("--work", default="", help="working folder")
    parser.add_argument("--out", required=True, help="the rows (JSON) to write")
    parser.add_argument("--dry-run", action="store_true", help="print the commands and stop")
    args = parser.parse_args(argv)
    variants = [name.strip() for name in args.variants.split(",") if name.strip()]
    unknown = [name for name in variants if name not in VARIANTS]
    if unknown:
        parser.error(f"unknown variant(s): {', '.join(unknown)} (known: {', '.join(VARIANTS)})")
    # absolute paths: every child runs with --work as its folder
    args.work = Path(args.work or Path(args.out).parent / "quant_bench_work").resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    args.data = Path(args.data).resolve() if args.data else args.work / f"batches_{args.seq}x{args.batch}.json"
    args.model = str(Path(args.model).expanduser().resolve()) if Path(args.model).expanduser().exists() else args.model
    if args.dry_run:
        for name in variants:
            print(" ".join(command(args, name)), flush=True)
        return 0
    from lora_backend_bench import slowdown_c, wait_until_free
    if not args.data.exists():
        done = subprocess.run([sys.executable, str(HERE / "lora_bench_child.py"), "--backend", "peft", "--model",
                               args.model, "--data", "-", "--prepare", str(args.data), "--seq", str(args.seq),
                               "--batch", str(args.batch), "--warmup", str(args.warmup), "--steps", str(args.steps)],
                              capture_output=True, text=True, env={**os.environ, "HF_HUB_OFFLINE": "1"})
        print(done.stdout.strip() or done.stderr.strip()[-2000:], flush=True)
    limit_c = slowdown_c()
    rows = []
    for name in variants:
        row = {"variant": name, "error": "the GPU did not become free"}
        for _attempt in range(args.retries + 1):
            if not wait_until_free(limit_c, args.cool_c):
                break
            row = run_variant(args, name, limit_c)
            if not row["yielded"]:
                break
            print(json.dumps({"variant": name, "yielded": True}), flush=True)
        else:
            row = {"variant": name, "error": "yielded to chats every time"}
        rows.append(row)
        print(json.dumps({k: v for k, v in row.items() if k not in ("losses", "step_times", "versions")}), flush=True)
    rows = compare(rows)
    setup = {"model": Path(args.model).name, "backend": args.backend, "seq_len": args.seq, "batch": args.batch,
             "rank": args.rank, "seed": args.seed, "warmup": args.warmup, "steps": args.steps}
    Path(args.out).write_text(json.dumps({"setup": setup, "rows": rows}, indent=1), encoding="utf-8")
    for row in rows:
        print(json.dumps({k: row.get(k) for k in ("variant", "tokens_per_s", "step_s", "torch_peak_mb", "smi_peak_mb",
                                                  "speed_vs_reference", "peak_mb_vs_reference", "loss_max_diff",
                                                  "loss_tail_diff", "error")}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
