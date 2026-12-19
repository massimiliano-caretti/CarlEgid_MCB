"""
Trial gpu-media-lora (GPU lane, offered to the runner by plan_cpu_extra.gpu_trials()): mlresearch.training_image_transformer
and mlresearch.training_video, each by one capped tiny LoRA run of the real image worker (scripts/training/
image_worker.py, image_flow.py, image_local.py) on this computer's own single-file models (the owner, 2026-12-11: no
downloads, no conversion on disk):

  zimage   ~/00_MODELLI_LLM/Z-Image-Turbo (6.2B, bf16 file): the transformer in fp8 storage (quantize "fp8"), RUNS's
           256 px, 4 generated images, rank 4, 12 steps; the Qwen3-4B text encoder on the CPU, once
  wan22    ~/00_MODELLI_LLM/Wan2.2-TI2V-5B (Q8_0 GGUF): quantize "gguf", 256 px, 17 frames, 2 generated clips,
           rank 4, 10 steps; the UMT5-XXL encoder on the CPU, once
FLUX-3-Image-Klein is not run: media_local.FLUX3_REASON says why (it is recognised and refused by name).

The rule, written before any run (one verdict per switch, from its family's run):
  adopt         the worker exits 0, writes the adapter (pytorch_lora_weights.safetensors), the denoising loss of the
                examples at fixed noise falls (probe_loss after < before), and the card's peak memory in use stays at
                least MARGIN_MB under its total (a run at the very edge of the card is not adopted)
  keep_off      the run fails (out of memory included, with the figures), the loss does not fall, or the peak is
                within MARGIN_MB of the total
  not_measured  a precondition is missing: the model's files (or their configurations), a training Python with
                torch, diffusers, transformers, peft, safetensors, gguf and sentencepiece, or MIN_FREE_MB free on the
                card after WAIT_S (other GPU work is waited for, never stopped)
What it cannot show: quality. 12 steps on 4 images prove that the base loads, trains within 8 GB and saves an adapter
diffusers / ComfyUI read; a useful style or subject adapter needs hundreds of steps. Flux / SD3 / Wan 2.1 share the
code path but have no model on this computer: the verdicts are measured on Z-Image and Wan 2.2 only (said in them).

    python scripts/trials/trial_media_lora.py --facts F --out DIR [--python P] [--training-python P]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for path in (str(HERE), str(ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

TRIAL = "gpu-media-lora"
MODELS = {"zimage": Path.home() / "00_MODELLI_LLM" / "Z-Image-Turbo",
          "wan22": Path.home() / "00_MODELLI_LLM" / "Wan2.2-TI2V-5B"}
SWITCH = {"zimage": "mlresearch.training_image_transformer", "wan22": "mlresearch.training_video"}
OTHERS = {"zimage": "Flux / SD3 share the path, no model of theirs here",
          "wan22": "Wan 2.1 shares the path, no model of its here"}
RUNS = {"zimage": {"resolution": 256, "frames": 1, "examples": 4, "epochs": 3, "quantize": "fp8"},
        "wan22": {"resolution": 256, "frames": 17, "examples": 2, "epochs": 5, "quantize": "gguf"}}
RANK, LEARNING_RATE = 4, 4e-4
CAPTION = "a photo of sks red square"
MODULES = ("torch", "diffusers", "transformers", "peft", "safetensors", "gguf", "sentencepiece")
MEDIA_PYTHONS = (Path.home() / "miniforge3" / "envs" / "mcb-dev" / "bin" / "python",)
RUN_TIMEOUT_S = 330                     # one family's run; two runs + the wait stay within the trial's cap
WAIT_S, POLL_S = 210, 10                # the card is waited for, never freed by force
MIN_FREE_MB = 7000
MARGIN_MB = 256
SAMPLE_S = 0.5


# --------------------------------------------------------------------------- #
# The examples (generated: nothing is downloaded)
# --------------------------------------------------------------------------- #

def make_examples(folder: Path, media: str, count: int, size: int, frames: int) -> Path:
    """`count` red squares on white (a clip: the square moving right), each with the caption in a .txt beside."""
    from PIL import Image, ImageDraw

    folder.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        images = []
        for frame in range(max(1, frames)):
            image = Image.new("RGB", (size + 8 * index, size), (255, 255, 255))
            left = size // 8 + frame * max(1, size // (4 * max(1, frames))) + 4 * index
            ImageDraw.Draw(image).rectangle((left, size // 4, left + size // 2, size * 3 // 4), fill=(220, 20, 20))
            images.append(image)
        stem = folder / f"{'clip' if media == 'video' else 'img'}{index}"
        if media == "video":
            images[0].save(stem.with_suffix(".gif"), save_all=True, append_images=images[1:], duration=42, loop=0)
        else:
            images[0].save(stem.with_suffix(".png"))
        stem.with_suffix(".txt").write_text(CAPTION, encoding="utf-8")
    return folder


# --------------------------------------------------------------------------- #
# The job (image_worker's own plan, fixed here: the planner's VRAM estimate is recorded, not obeyed)
# --------------------------------------------------------------------------- #

def job_for(family: str, facts: dict, data_dir: Path, run_dir: Path) -> dict:
    run = RUNS[family]
    steps = run["examples"] * run["epochs"]
    plan = {"kind": "image", "family": family, "device": "cuda", "dtype": "bf16", "resolution": run["resolution"],
            "batch_size": 1, "epochs": run["epochs"], "lora_rank": RANK, "lora_alpha": RANK,
            "learning_rate": LEARNING_RATE, "total_steps": steps, "prediction": "flow", "denoiser": "transformer",
            "media": facts["media"], "frames": run["frames"], "text_tokens": int(facts.get("text_tokens") or 512),
            "guidance": False, "shift": float(facts.get("shift") or 1.0), "dynamic_shift": False,
            "quantize": run["quantize"], "text_device": "cpu", "samples": False}
    return {"kind": "image", "plan": plan, "base_model": facts["path"], "data_dir": str(data_dir),
            "out_dir": str(run_dir), "seed": 7, "name": f"trial-{family}",
            "limits": {"keep_checkpoints": 1, "checkpoint_steps": 1000, "disk_margin_mb": 2048}}


def estimate_mb(family: str, facts: dict) -> int:
    """The planner's estimate for this run without the overhead (image_plan.need_mb), for the record."""
    from engine.domains.science.mlresearch.training.kinds import image_plan

    run = RUNS[family]
    return image_plan.need_mb(facts, run["resolution"], 1, RANK, 0, frames=run["frames"], quantize=run["quantize"])


# --------------------------------------------------------------------------- #
# The machine: a training Python, the card
# --------------------------------------------------------------------------- #

def media_python(candidates: list[str], probe: Callable[[str], bool] | None = None) -> str:
    """The first Python that imports MODULES ('' when none does)."""
    def imports(python: str) -> bool:
        try:
            done = subprocess.run([python, "-c", "import " + ", ".join(MODULES)], capture_output=True, timeout=180)
        except (OSError, subprocess.SubprocessError):
            return False
        return done.returncode == 0
    check = probe or imports
    for python in [item for item in candidates if item]:
        if Path(python).is_file() and check(python):
            return python
    return ""


def card(run=subprocess.run) -> dict | None:
    """{"used_mb", "free_mb", "total_mb"} of GPU 0 (nvidia-smi), None without one."""
    try:
        done = run(["nvidia-smi", "--query-gpu=memory.used,memory.free,memory.total", "--format=csv,noheader,nounits"],
                   capture_output=True, text=True, timeout=20)
        used, free, total = (float(value) for value in done.stdout.strip().splitlines()[0].split(","))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return {"used_mb": used, "free_mb": free, "total_mb": total}


def wait_for_card(read: Callable[[], dict | None], sleep=time.sleep, clock=time.monotonic,
                  wait_s: float = WAIT_S) -> tuple[bool, dict | None]:
    """(free enough, the last reading): MIN_FREE_MB free, waited for up to wait_s."""
    started = clock()
    while True:
        reading = read()
        if reading is not None and reading["free_mb"] >= MIN_FREE_MB:
            return True, reading
        if reading is None or clock() - started >= wait_s:
            return False, reading
        sleep(POLL_S)


class PeakSampler:
    """The card's peak memory in use while a run goes (nvidia-smi every SAMPLE_S, in a thread)."""

    def __init__(self, read: Callable[[], dict | None], every: float = SAMPLE_S):
        self.read, self.every, self.peak = read, every, 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            reading = self.read()
            if reading is not None:
                self.peak = max(self.peak, reading["used_mb"])
            self._stop.wait(self.every)

    def __enter__(self) -> PeakSampler:
        self._thread.start()
        return self

    def __exit__(self, *_) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


# --------------------------------------------------------------------------- #
# One run and its verdict
# --------------------------------------------------------------------------- #

def read_run(run_dir: Path) -> dict:
    """What the worker wrote: metrics/image.json (the probe, the files) and the peak torch allocation."""
    found: dict = {}
    summary_file = run_dir / "metrics" / "image.json"
    if summary_file.is_file():
        summary = json.loads(summary_file.read_text(encoding="utf-8"))
        probe = summary.get("probe_loss") or {}
        found.update(steps=summary.get("steps"), probe_before=probe.get("before"), probe_after=probe.get("after"),
                     adapter=(summary.get("files") or {}).get("diffusers"))
    segments = run_dir / "metrics" / "segments.jsonl"
    if segments.is_file():
        peaks = [json.loads(line).get("peak_vram_allocated_mb") for line in
                 segments.read_text(encoding="utf-8").splitlines() if line.strip()]
        numbers = [value for value in peaks if isinstance(value, (int, float))]
        found["peak_allocated_mb"] = max(numbers) if numbers else None
    return found


def run_one(family: str, facts: dict, python: str, work: Path, read: Callable[[], dict | None],
            run=subprocess.run, clock=time.monotonic) -> dict:
    """The family's capped run: {"exit", "seconds", "peak_used_mb", "probe_before", ...}."""
    spec = RUNS[family]
    data = make_examples(work / f"{family}-data", facts["media"], spec["examples"], spec["resolution"] + 32,
                         spec["frames"] + 4 if spec["frames"] > 1 else 1)
    run_dir = work / f"{family}-run"
    run_dir.mkdir(parents=True, exist_ok=True)
    job_file = run_dir / "plan.json"
    job_file.write_text(json.dumps(job_for(family, facts, data, run_dir), indent=1), encoding="utf-8")
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "DIFFUSERS_OFFLINE": "1",
           "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True", "PYTHONUNBUFFERED": "1"}
    started = clock()
    result: dict = {"family": family, "estimate_mb": estimate_mb(family, facts), **{k: spec[k] for k in spec}}
    with PeakSampler(read) as sampler:
        try:
            done = run([python, str(ROOT / "scripts" / "training" / "train_kinds.py"), "--worker", str(job_file)],
                       capture_output=True, text=True, timeout=RUN_TIMEOUT_S, env=env, cwd=str(ROOT))
            result.update(exit=done.returncode, error=(done.stderr or "")[-1500:] if done.returncode else "")
        except subprocess.TimeoutExpired:
            result.update(exit=None, error=f"did not finish within {RUN_TIMEOUT_S} s")
    result.update(seconds=round(clock() - started, 1), peak_used_mb=round(sampler.peak) if sampler.peak else None,
                  **read_run(run_dir))
    (work / f"{family}-run.log").write_text(result.get("error") or "", encoding="utf-8")
    return result


def out_of_memory(text: str) -> bool:
    return "out of memory" in (text or "").lower() or "OutOfMemoryError" in (text or "")


def verdict(family: str, result: dict, total_mb: float, evidence: str) -> dict:
    switch, scope = SWITCH[family], OTHERS[family]
    if result.get("skipped"):
        return vd.row(switch, TRIAL, "not_measured", f"{family}: {result['skipped']}", evidence)
    figures = (f"peak {result.get('peak_used_mb')} MB in use of {total_mb:.0f} MB (estimate without overhead "
               f"{result.get('estimate_mb')} MB), {result.get('seconds')} s")
    if result.get("exit") != 0:
        why = "out of memory" if out_of_memory(result.get("error", "")) else (result.get("error") or "failed")
        return trial_rule.row(switch, TRIAL, no_loss=False, figure=f"{family} run failed: {why[-300:]}; {figures}",
                              evidence=evidence)
    before, after = result.get("probe_before"), result.get("probe_after")
    adapter = result.get("adapter")
    if not adapter or not Path(adapter).is_file():
        return trial_rule.row(switch, TRIAL, no_loss=False, figure=f"{family}: no adapter written; {figures}",
                              evidence=evidence)
    if not isinstance(before, (int, float)) or not isinstance(after, (int, float)) or not after < before:
        return trial_rule.row(switch, TRIAL, no_loss=True, gain=False, evidence=evidence,
                              figure=f"{family}: the loss did not fall ({before} -> {after}); {figures}")
    peak = result.get("peak_used_mb")
    if peak is None or peak > total_mb - MARGIN_MB:
        return trial_rule.row(switch, TRIAL, no_loss=False, evidence=evidence,
                              figure=f"{family}: too close to the card's memory ({figures}; the rule keeps "
                                     f"{MARGIN_MB} MB free)")
    return trial_rule.row(switch, TRIAL, no_loss=True, gain=True, evidence=evidence,
                          figure=f"{family}: {result.get('steps')} steps, loss {before:.4f} -> {after:.4f}, adapter "
                                 f"written; {figures}; {scope}")


# --------------------------------------------------------------------------- #
# The trial
# --------------------------------------------------------------------------- #

def trial(out: Path, pythons: list[str], read: Callable[[], dict | None] = card, run=subprocess.run,
          sleep=time.sleep, clock=time.monotonic, models: dict | None = None,
          probe: Callable[[str], bool] | None = None) -> tuple[list[dict], dict]:
    """(verdict rows, numbers): each family's run in turn, the rows by the rule above."""
    from engine.domains.science.mlresearch.training.kinds import image_data

    models = models or MODELS
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict] = {}
    python = media_python(pythons, probe)
    for family, folder in models.items():
        try:
            facts = image_data.read_pipeline(folder)
        except (OSError, ValueError) as exc:
            results[family] = {"skipped": f"the model: {exc}"}
            continue
        if facts.get("family") != family:
            results[family] = {"skipped": f"{folder} is {facts.get('family')}, not {family}"}
            continue
        if not python:
            results[family] = {"skipped": f"no training Python imports {', '.join(MODULES)} (tried "
                                          f"{', '.join(item for item in pythons if item)}; nothing is installed here)"}
            continue
        free, reading = wait_for_card(read, sleep=sleep, clock=clock)
        if not free:
            results[family] = {"skipped": "the GPU is not free: " + (f"{reading['free_mb']:.0f} MB free after "
                               f"{WAIT_S} s (needs {MIN_FREE_MB})" if reading else "no NVIDIA card readable")}
            continue
        results[family] = {**run_one(family, facts, python, work, read, run=run, clock=clock),
                           "total_mb": reading["total_mb"]}
    evidence = f"{TRIAL}/runs.json"
    (out / "runs.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    rows = [verdict(family, result, float(result.get("total_mb") or 8192), evidence)
            for family, result in results.items()]
    numbers = {family: {key: result.get(key) for key in ("exit", "seconds", "peak_used_mb", "peak_allocated_mb",
                                                          "estimate_mb", "probe_before", "probe_after", "steps",
                                                          "skipped")} for family, result in results.items()}
    return rows, {"python": python, **numbers}


def write_verdicts(folder: Path, rows: list[dict]) -> Path:
    """switch_verdicts.jsonl in the trial's folder, one row a line (as the CPU lane's trials write it)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / vd.FILE
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--facts", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--python", default=sys.executable, help="the runner's Python (unused: kept for the specs)")
    parser.add_argument("--training-python", default="", help="a training Python with diffusers, tried first")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    args.out.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    status, text, numbers = "failed", "", {}
    try:
        rows, numbers = trial(args.out, [args.training_python, *map(str, MEDIA_PYTHONS)])
        status = "passed" if any(row["verdict"] != "not_measured" for row in rows) else "failed"
        text = "; ".join(f"{row['switch']}: {row['verdict']} ({row['reason'][:160]})" for row in rows)
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
        rows = [vd.row(switch, TRIAL, "not_measured", f"the trial broke: {text[:200]}", "")
                for switch in SWITCH.values()]
    finally:
        vd.write_trial(args.facts.parent, TRIAL, rows)               # the runner's reader (trial_collect "file")
        write_verdicts(args.out, rows)                               # <out>/<trial>/switch_verdicts.jsonl
        common.write_facts(args.facts, status, {"verdicts": vd.counts(rows), **numbers}, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
