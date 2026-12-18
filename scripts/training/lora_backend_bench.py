"""
The end-to-end measurement of the fine-tuning backends on THIS machine (I213 A6, TRK-0): the same small base model,
the same token batches, rank, sequence length, batch and seed for peft, carlegid, liger, unsloth and carlegid_triton,
each in a fresh process of its own Python (lora_bench_child.py). Recorded per backend: trained tokens/s, median step
time, peak VRAM (torch's max allocated and nvidia-smi's per-process peak, CUDA context included) and the loss of
every step; the losses are compared with the plain peft reference (lora_tuning.mark_equal_loss). The result is the
per-machine tuning.json that `training_backend: auto` reads (lora_tuning.py).

    ~/miniforge3/bin/python scripts/training/lora_backend_bench.py --model <HF folder> \
        --unsloth-python ~/.unsloth/studio/unsloth_studio/bin/python --out data/training/tuning.json

I213 A5 ablation: --optimizer adamw | 8bit | paged_8bit and --alloc expandable | default (rows written to their own
--out, never into the tuning.json `auto` reads).

The GPU is shared, so before each backend it waits while a chat is in progress (CarlEgid's /api/chat-active/all),
while another compute process holds the GPU busy (ComfyUI), and while the GPU is hot (the thermal ladder of the
training guard: pause at 5 °C from the slowdown temperature, stop at 2 °C); it can ask CarlEgid to release its idle
models first (POST /api/system/release, --release). Nothing is installed or downloaded.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
DEFAULT_OUT = ROOT / "data" / "training" / "tuning.json"
CarlEgid = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")      # TLS or not, as server.tls set it
WORRY_HEADROOM_C, FEAR_HEADROOM_C = 5, 2          # as the retired personality runtime's HEAT_HEADROOM_C
WAIT_S, MAX_WAIT_S = 15, 1800
OPTIMIZERS = ("adamw", "8bit", "paged_8bit")     # lora_bench_child.py --optimizer
ALLOCATORS = ("expandable", "default")


# --------------------------------------------------------------------------- #
# The shared GPU: chats, other compute processes, heat
# --------------------------------------------------------------------------- #

def _get(path: str, method: str = "GET", timeout: int = 20):
    """CarlEgid's answer, over https or plain http (an https call to a plain engine fails at once, before it runs)."""
    context = ssl._create_unverified_context()               # CarlEgid's own self-signed certificate, local only
    for number, base in enumerate(CarlEgid):
        request = urllib.request.Request(base + path, method=method, data=b"" if method == "POST" else None)
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                return json.loads(response.read().decode())
        except urllib.error.URLError as exc:
            if number == len(CarlEgid) - 1 or not isinstance(exc.reason, ssl.SSLError):
                raise


def owner_paused() -> bool:
    """The trials runner's control file exists (CARLEGID_TRIALS_PAUSE_FILE, set for its GPU trials only): the owner
    paused the trials with scripts/trials/pause.py, which every wait on a live chat honours."""
    path = os.environ.get("CARLEGID_TRIALS_PAUSE_FILE", "")
    return bool(path) and os.path.exists(path)


def chats_active() -> list:
    if owner_paused():
        return ["paused-by-the-owner"]
    try:
        return list(_get("/api/chat-active/all").get("conversation_ids") or [])
    except Exception:
        return []                                             # CarlEgid not running: nobody chats


def release_idle() -> object:
    try:
        return _get("/api/system/release", "POST", timeout=120).get("released")
    except Exception as exc:
        return f"not released: {exc}"


def smi(query: str, kind: str = "gpu") -> list[list[str]]:
    flag = "--query-gpu" if kind == "gpu" else "--query-compute-apps"
    try:
        out = subprocess.run(["nvidia-smi", f"{flag}={query}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [[cell.strip() for cell in line.split(",")] for line in out.splitlines() if line.strip()]


def slowdown_c() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "-q", "-d", "TEMPERATURE"], capture_output=True, text=True, timeout=20).stdout
        for line in out.splitlines():
            if "Slowdown Temp" in line and "N/A" not in line:
                return int(line.split(":")[1].split()[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return 90


def gpu_state() -> dict:
    row = (smi("temperature.gpu,memory.used,memory.total,utilization.gpu") or [["0", "0", "0", "0"]])[0]
    apps = smi("pid,process_name,used_memory", "apps")
    return {"temp": int(row[0]), "used_mb": int(row[1]), "total_mb": int(row[2]), "util": int(row[3]),
            "apps": [{"pid": int(a[0]), "name": a[1], "mb": int(a[2])} for a in apps if a[0].isdigit()]}


def busy_reason(limit_c: int, own: set[int] = frozenset(), cool_c: int = 0) -> str:
    """'' when the GPU may be used now, else why not (cool_c: every run starts from the same temperature)."""
    if owner_paused():
        return "paused by the owner (scripts/trials/pause.py)"
    chats = chats_active()
    if chats:
        return f"{len(chats)} chat(s) in progress"
    state = gpu_state()
    if state["temp"] >= limit_c - WORRY_HEADROOM_C:
        return f"GPU at {state['temp']} C (pause from {limit_c - WORRY_HEADROOM_C} C)"
    if cool_c and state["temp"] > cool_c:
        return f"GPU at {state['temp']} C: cooling to {cool_c} C so every backend starts alike"
    others = [a for a in state["apps"] if a["pid"] not in own and "comfy" in a["name"].lower()]
    if others and state["util"] > 20:
        return f"ComfyUI busy on the GPU ({state['util']}%)"
    return ""


def wait_until_free(limit_c: int, cool_c: int = 0, log=print) -> bool:
    waited = 0
    while True:
        reason = busy_reason(limit_c, cool_c=cool_c)
        if not reason:
            return True
        if waited >= MAX_WAIT_S:
            log(f"gave up after {waited} s: {reason}")
            return False
        log(f"waiting: {reason}")
        time.sleep(WAIT_S)
        waited += WAIT_S


class PeakSampler(threading.Thread):
    """nvidia-smi's used memory of one process, the temperature and the SM clock, sampled twice a second (a laptop
    GPU at its target temperature lowers its clock: the clock says whether two runs were measured alike)."""

    def __init__(self, pid: int):
        super().__init__(daemon=True)
        self.pid, self.peak_mb, self.max_temp, self._stop = pid, 0, 0, threading.Event()
        self.clocks: list[int] = []

    def run(self):
        while not self._stop.is_set():
            for app in gpu_state()["apps"]:
                if app["pid"] == self.pid:
                    self.peak_mb = max(self.peak_mb, app["mb"])
            row = (smi("temperature.gpu,clocks.sm,utilization.gpu") or [["0", "0", "0"]])[0]
            self.max_temp = max(self.max_temp, int(row[0]))
            if row[2].isdigit() and int(row[2]) > 50 and row[1].isdigit():
                self.clocks.append(int(row[1]))                  # only while the GPU is busy (not loading)
            self._stop.wait(0.5)

    def median_clock(self) -> int:
        ordered = sorted(self.clocks)
        return ordered[len(ordered) // 2] if ordered else 0

    def stop(self):
        self._stop.set()


# --------------------------------------------------------------------------- #
# Runs
# --------------------------------------------------------------------------- #

def child_command(python: str, backend: str, args, data: Path, limit_c: int) -> list[str]:
    command = [python, str(HERE / "lora_bench_child.py"), "--backend", backend, "--model", args.model,
               "--data", str(data), "--method", args.method, "--seq", str(args.seq), "--rank", str(args.rank),
               "--seed", str(args.seed), "--warmup", str(args.warmup), "--steps", str(args.steps),
               "--max-temp", str(limit_c - FEAR_HEADROOM_C), "--full-layers", str(args.full_layers),
               "--offload-layers", str(args.offload_layers), "--dropout", str(args.dropout),
               "--optimizer", getattr(args, "optimizer", "adamw"),
               *(["--compile"] if getattr(args, "compile", False) else []),
               *(["--bucket", str(args.bucket)] if getattr(args, "bucket", 0) else [])]
    if backend == "carlegid_triton":
        command += ["--kernels", args.kernels or "kept", "--base-dtype", args.base_dtype]
    return command


def child_env(args, environ: dict | None = None) -> dict:
    """The child's environment: offline, and the allocator of --alloc (expandable segments, what the worker sets on
    NVIDIA, or PyTorch's default allocator: both variable names removed)."""
    env = {**(os.environ if environ is None else environ), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
           "PYTHONNOUSERSITE": "1", "UNSLOTH_DISABLE_STATISTICS": "1"}
    env.pop("PYTORCH_CUDA_ALLOC_CONF", None)
    if getattr(args, "alloc", "expandable") == "expandable":
        env["PYTORCH_ALLOC_CONF"] = "expandable_segments:True"
    else:
        env.pop("PYTORCH_ALLOC_CONF", None)
    return env


def run_backend(python: str, backend: str, args, data: Path, limit_c: int) -> dict:
    command, env = child_command(python, backend, args, data, limit_c), child_env(args)
    started = time.time()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                               cwd=str(args.work))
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
        {"backend": backend, "error": (err.strip().splitlines() or ["no output"])[-3:]}
    if len(lines) > 1 and "kernels" in lines[0]:
        row["kernels"] = json.loads(lines[0])["kernels"]
    if backend == "carlegid_triton":
        row["base_dtype"] = args.base_dtype
    row.update(optimizer=getattr(args, "optimizer", "adamw"), alloc=getattr(args, "alloc", "expandable"))
    row.update(smi_peak_mb=sampler.peak_mb, max_temp_c=sampler.max_temp, sm_clock_mhz=sampler.median_clock(),
               wall_s=round(time.time() - started, 1))
    return row


def variant(row: dict) -> tuple:
    """What tells two rows of one backend apart (carlegid_triton: its kernels and the dtype of norms / embeddings;
    any backend: how many layers were not recomputed, the LoRA dropout, how many layer inputs waited in RAM, whether
    the layers were compiled and the batches padded to buckets, I213 A4, the optimizer and the allocator)."""
    return (row.get("backend"), tuple(sorted(row.get("kernels") or [])), row.get("base_dtype") or "",
            int(row.get("full_layers") or 0), float(row.get("dropout") or 0.0), int(row.get("offload_layers") or 0),
            bool(row.get("compile")), int(row.get("bucket") or 0), row.get("optimizer") or "adamw",
            row.get("alloc") or "expandable")


def hardware_facts(python: str):
    from lora_hardware import detect_hardware
    return detect_hardware(python)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs the GPU
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True, help="a local Hugging Face folder (nothing is downloaded)")
    parser.add_argument("--backends", default="peft,carlegid,liger,unsloth")
    parser.add_argument("--unsloth-python", default="", help="the Python Unsloth is installed in")
    parser.add_argument("--method", default="qlora", choices=("qlora", "lora"))
    parser.add_argument("--seq", type=int, default=1024)
    parser.add_argument("--batch", type=int, default=2)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--steps", type=int, default=25)
    parser.add_argument("--kernels", default="", help="carlegid_triton: the kernels to switch on, comma-separated, or none (default: the kept ones)")
    parser.add_argument("--dropout", type=float, default=0.0, help="LoRA dropout of every backend (worker default 0.05)")
    parser.add_argument("--full-layers", type=int, default=0,
                        help="the last N decoder layers are not recomputed in the backward (more memory, less work)")
    parser.add_argument("--offload-layers", type=int, default=-1,
                        help="carlegid_triton: the inputs of the first N recomputed layers wait in RAM (-1: all but the "
                             "last layer's with none kept, none with layers kept)")
    parser.add_argument("--base-dtype", default="compute", choices=("fp32", "compute"),
                        help="carlegid_triton, QLoRA: norms / embeddings in fp32 (as peft prepares them) or bf16")
    parser.add_argument("--compile", action="store_true", help="I213 A4: every decoder layer through torch.compile, "
                        "batches padded to --bucket widths (first-step compile time counted in wall_s / warmup_s)")
    parser.add_argument("--bucket", type=int, default=0, help="pad every batch to a multiple of this many tokens "
                        "(0: the longest row; with --compile: lora_compile.BUCKET)")
    parser.add_argument("--optimizer", default="adamw", choices=OPTIMIZERS,
                        help="I213 A5 ablation: torch AdamW (the bench's default), bitsandbytes' 8-bit AdamW (the "
                             "worker's training_optimizer 8bit) or its paged variant (paged_8bit)")
    parser.add_argument("--alloc", default="expandable", choices=ALLOCATORS,
                        help="I213 A5 ablation: expandable segments (what the worker sets on NVIDIA) or PyTorch's "
                             "default caching allocator")
    parser.add_argument("--cool-c", type=int, default=60, help="wait until the GPU is this cool before each backend "
                        "(0 = no wait): a hot laptop GPU runs at a lower clock and would bias the later backends")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--release", action="store_true", help="ask CarlEgid to release its idle models first")
    parser.add_argument("--work", default="", help="working folder (Unsloth writes its compiled cache there)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="the tuning.json to write")
    parser.add_argument("--rows", default="", help="also write every row (with step times) to this JSON file")
    parser.add_argument("--merge", action="store_true", help="keep the rows of other backends already in --out")
    args = parser.parse_args(argv)
    if (args.optimizer, args.alloc) != ("adamw", "expandable") and Path(args.out) == DEFAULT_OUT:
        parser.error("an optimizer / allocator ablation writes its own --out: the tuning.json `auto` reads holds the "
                     "worker's settings only")
    import lora_tuning
    args.work = Path(args.work or Path(args.out).parent / "bench_work")
    args.work.mkdir(parents=True, exist_ok=True)
    limit_c = slowdown_c()
    data = args.work / f"batches_{args.seq}x{args.batch}.json"
    if not data.exists():
        done = subprocess.run([sys.executable, str(HERE / "lora_bench_child.py"), "--backend", "peft", "--model",
                               args.model, "--data", "-", "--prepare", str(data), "--seq", str(args.seq),
                               "--batch", str(args.batch), "--warmup", str(args.warmup), "--steps", str(args.steps)],
                              capture_output=True, text=True, env={**os.environ, "HF_HUB_OFFLINE": "1"})
        print(done.stdout.strip() or done.stderr.strip()[-2000:], flush=True)
    if args.release:
        print(json.dumps({"released": release_idle()}), flush=True)
    rows = []
    for backend in args.backends.split(","):
        python = args.unsloth_python if backend == "unsloth" else sys.executable
        if not python:
            rows.append({"backend": backend, "error": "no --unsloth-python given"})
            continue
        if not wait_until_free(limit_c, args.cool_c):
            break
        if args.release:
            release_idle()
        row = run_backend(python, backend, args, data, limit_c)
        print(json.dumps({k: v for k, v in row.items() if k not in ("losses", "step_times")}), flush=True)
        rows.append(row)
    if args.merge and lora_tuning.read(Path(args.out)):
        names = {variant(row) for row in rows}
        rows = [row for row in lora_tuning.read(Path(args.out))["rows"] if variant(row) not in names] + rows
    setup = {"model": Path(args.model).name, "method": args.method, "seq_len": args.seq, "batch": args.batch,
             "rank": args.rank, "seed": args.seed, "warmup": args.warmup, "steps": args.steps,
             "cool_start_c": args.cool_c, **({"compile": True} if args.compile else {}),
             **({"bucket": args.bucket} if args.bucket else {})}
    for row in rows:
        row["peak_mb"] = row.get("torch_peak_mb")
    tuning = lora_tuning.build(hardware_facts(sys.executable), rows, setup)
    lora_tuning.write(Path(args.out), {**tuning, "rows": [{k: v for k, v in r.items() if k != "step_times"}
                                                         for r in tuning["rows"]]})
    if args.rows:
        Path(args.rows).write_text(json.dumps(tuning, indent=1), encoding="utf-8")
    for row in tuning["rows"]:
        print(json.dumps({k: row.get(k) for k in ("backend", "tokens_per_s", "step_s", "torch_peak_mb", "smi_peak_mb",
                                                  "loss_max_diff", "loss_ok", "error")}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
