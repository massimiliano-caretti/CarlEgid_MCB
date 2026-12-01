"""
The photo preset measurement (TODO PHT-1): which steps and size the FLUX 3 Image Klein photo preset can afford on
THIS machine's GPU (engine/integrations/comfyui/photo_preset.py TIERS). The same prompt, reference and seed 42 for
every image, through ComfyUI's API and CarlEgid's own graphs (engine/integrations/comfyui/flux3.py):

  reference   one picture of an object (no person), text -> image, 1024x1024: the reference every run keeps
  steps       the reference run (flux3.with_references) at 20, 24 and 28 steps, 1024x1024
  sizes       the same at --size-steps (default 20, the preset in force) at 1152x1152, 1280x1280 and 1024x1280

Recorded per image: the time ComfyUI took (its execution_start .. execution_success), the GPU memory peak of the
ComfyUI process and of the whole card (nvidia-smi, every 0.5 s), whether ComfyUI ran out of memory or had to keep
part of the model outside the GPU ("loaded partially" in its log), and the picture (PNG kept in the work folder,
a JPEG copy in --out for the owner to look at). The GPU memory peak does not depend on the steps and the time of a
step is (t28 - t20) / 8, so the owner's visual choice of the steps never needs the sizes measured again.

The GPU is shared: the bench holds --gpu-lock (flock) for the whole measurement, waits while a chat is in progress
on the live CarlEgid (/api/chat-active/all), while another process holds more than --other-mb of the GPU, and while
the GPU is hot; a chat that starts during an image interrupts it (ComfyUI /interrupt), the image is run again
after the chat. --max-minutes stops before an image that would not fit in the budget.

ComfyUI runs as a process of its own started here, on a free local port, with its own output / input / temp / user
folders in --work: nothing is written into ComfyUI's folders and the shared models are only read (its
extra_model_paths.yaml). Nothing is downloaded or installed. The results go to --out (README.md, results.json,
the JPEG copies), never into CarlEgid's live data folder.

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/bench/photo_preset_bench.py --gpu-lock <gpu.lock> [--dry-run]
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.integrations.comfyui import flux3  # noqa: E402
from photo_preset_comfy import Comfy, graph_problems, history_error, history_seconds, output_file  # noqa: E402

MODEL = {"family": "flux3", "clip_type": "flux3", "unet": "flux-3-image-klein-Q8_0.gguf",
         "clip": "qwen3vl_4b_fp8_scaled.safetensors", "vae": "flux3-klein-vae.safetensors",
         "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "reference_megapixels": 1.0}
SEED, REFERENCE_SEED = 42, 42
REFERENCE_PROMPT = ("Studio product photograph of a vintage brass pocket watch with an engraved lid, lid open, white "
                    "enamel dial with black Roman numerals, on a plain light grey background, soft even light, sharp "
                    "focus, natural colours.")
PROMPT = ("A photograph of the pocket watch from the reference image lying on a weathered oak desk next to an open "
          "leather notebook and a fountain pen, warm window light from the left, shallow depth of field, 50 mm lens, "
          "natural colours, fine detail in the engraving and the wood grain.")
STEPS = (20, 24, 28)
SIZES = ((1152, 1152), (1280, 1280), (1024, 1280))
CARLEGID = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")
WORRY_HEADROOM_C = 5                                   # as scripts/training/lora_backend_bench.py
OOM_WORDS = ("out of memory", "outofmemory", "cuda error: out of memory", "allocation on device")


# --------------------------------------------------------------------------- #
# The plan (pure: tested offline)
# --------------------------------------------------------------------------- #

def parse_sizes(text: str) -> tuple[tuple[int, int], ...]:
    sizes = []
    for item in filter(None, (part.strip() for part in text.split(","))):
        width, _, height = item.lower().partition("x")
        sizes.append((int(width), int(height or width)))
    return tuple(sizes)


def plan_runs(steps: tuple[int, ...] = STEPS, sizes: tuple[tuple[int, int], ...] = SIZES, size_steps: int = 20,
              only: str = "all") -> list[dict]:
    """The images, in order: the reference first (every other run needs it), then the steps, then the sizes."""
    runs = [{"name": "reference", "kind": "reference", "steps": 20, "width": 1024, "height": 1024}]
    if only in ("all", "steps"):
        runs += [{"name": f"steps{n}_1024x1024", "kind": "steps", "steps": n, "width": 1024, "height": 1024}
                 for n in steps]
    if only in ("all", "sizes"):
        runs += [{"name": f"steps{size_steps}_{w}x{h}", "kind": "size", "steps": size_steps, "width": w, "height": h}
                 for w, h in sizes]
    return runs


def workflow_for(run: dict, prefix: str) -> dict:
    config = {**MODEL, "steps": run["steps"]}
    if run["kind"] == "reference":
        return flux3.text_to_image(config, REFERENCE_PROMPT, run["width"], run["height"], REFERENCE_SEED,
                                   run["steps"], prefix)
    workflow = flux3.with_references(config, PROMPT, ("20",), run["width"], run["height"], SEED, prefix)
    workflow["20"]["inputs"]["image"] = "reference.png"
    return workflow


def is_oom(text: str) -> bool:
    low = (text or "").lower()
    return any(word in low for word in OOM_WORDS)


def offload_of(log_text: str) -> str:
    """'partial' when ComfyUI kept part of a model outside the GPU during the run, 'full' when it loaded them whole."""
    if "loaded partially" in log_text:
        return "partial"
    return "full" if "loaded completely" in log_text else ""


def step_time(rows: list[dict]) -> float | None:
    """Seconds per sampling step at 1024x1024, from the slowest and fastest step counts measured."""
    done = sorted((row["steps"], row["seconds"]) for row in rows
                  if row.get("kind") == "steps" and row.get("status") == "ok" and row.get("seconds"))
    if len(done) < 2 or done[-1][0] == done[0][0]:
        return None
    return round((done[-1][1] - done[0][1]) / (done[-1][0] - done[0][0]), 3)


def table(rows: list[dict]) -> str:
    lines = ["| Image | Steps | Size | Status | Seconds | ComfyUI peak MB | GPU peak MB | Model in GPU | File |",
             "|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {row['name']} | {row['steps']} | {row['width']}x{row['height']} | {row['status']} | "
                     f"{row.get('seconds') or ''} | {row.get('comfy_peak_mb') or ''} | {row.get('gpu_peak_mb') or ''} | "
                     f"{row.get('offload') or ''} | {row.get('file') or ''} |")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The shared GPU
# --------------------------------------------------------------------------- #

def _carlegid(path: str, timeout: int = 10) -> dict:
    context = ssl._create_unverified_context()          # CarlEgid's own self-signed certificate, local only
    for number, base in enumerate(CARLEGID):
        try:
            with urllib.request.urlopen(base + path, timeout=timeout, context=context) as response:
                return json.loads(response.read().decode())
        except urllib.error.URLError as exc:
            if number == len(CARLEGID) - 1 or not isinstance(exc.reason, ssl.SSLError):
                raise
    return {}


def chats_active() -> list:
    try:
        return list(_carlegid("/api/chat-active/all").get("conversation_ids") or [])
    except Exception:
        return []                                        # CarlEgid not running: nobody chats


def smi(query: str, kind: str = "gpu") -> list[list[str]]:
    flag = "--query-gpu" if kind == "gpu" else "--query-compute-apps"
    try:
        out = subprocess.run(["nvidia-smi", f"{flag}={query}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [[cell.strip() for cell in line.split(",")] for line in out.splitlines() if line.strip()]


def gpu_state() -> dict:
    row = (smi("temperature.gpu,memory.used,memory.total,name") or [["0", "0", "0", ""]])[0]
    apps = [{"pid": int(a[0]), "name": a[1], "mb": int(a[2])} for a in smi("pid,process_name,used_memory", "apps")
            if a and a[0].isdigit() and a[2].isdigit()]
    return {"temp": int(row[0]), "used_mb": int(row[1]), "total_mb": int(row[2]), "name": row[3], "apps": apps}


def slowdown_c() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "-q", "-d", "TEMPERATURE"], capture_output=True, text=True,
                             timeout=20).stdout
        for line in out.splitlines():
            if "Slowdown Temp" in line and "N/A" not in line:
                return int(line.split(":")[1].split()[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return 90


def busy_reason(own: set[int], other_mb: int, limit_c: int) -> str:
    """'' when the GPU may be used now, else why not."""
    chats = chats_active()
    if chats:
        return f"{len(chats)} chat(s) in progress on CarlEgid"
    state = gpu_state()
    if state["temp"] >= limit_c - WORRY_HEADROOM_C:
        return f"GPU at {state['temp']} C (pause from {limit_c - WORRY_HEADROOM_C} C)"
    others = sum(app["mb"] for app in state["apps"] if app["pid"] not in own)
    if others > other_mb:
        names = ", ".join(f"{Path(app['name']).name} {app['mb']} MB" for app in state["apps"] if app["pid"] not in own)
        return f"other processes hold {others} MB of the GPU ({names})"
    return ""


def wait_free(own: set[int], other_mb: int, limit_c: int, deadline: float) -> str:
    """Waits until the GPU may be used; '' when it may, else the last reason at the deadline."""
    while True:
        reason = busy_reason(own, other_mb, limit_c)
        if not reason or time.monotonic() >= deadline:
            return reason
        print(f"  waiting: {reason}", flush=True)
        time.sleep(15)


class Watch(threading.Thread):
    """Samples the GPU memory (ComfyUI's process and the card) and whether a chat started, until stopped."""

    def __init__(self, pid: int, on_chat) -> None:
        super().__init__(daemon=True)
        self.pid, self.on_chat = pid, on_chat
        self.comfy_peak = self.gpu_peak = 0
        self.chat = False
        self._halt = threading.Event()          # not _stop: threading.Thread.join calls its own _stop()

    def run(self) -> None:
        last_chat = 0.0
        while not self._halt.is_set():
            state = gpu_state()
            self.gpu_peak = max(self.gpu_peak, state["used_mb"])
            self.comfy_peak = max([self.comfy_peak] + [a["mb"] for a in state["apps"] if a["pid"] == self.pid])
            if time.monotonic() - last_chat >= 5:
                last_chat = time.monotonic()
                if chats_active() and not self.chat:
                    self.chat = True
                    self.on_chat()
            self._halt.wait(0.5)

    def stop(self) -> None:
        self._halt.set()
        self.join(timeout=5)


# --------------------------------------------------------------------------- #
# The measurement
# --------------------------------------------------------------------------- #

def check_models(comfy_root: Path) -> list[str]:
    """The FLUX 3 files ComfyUI cannot find through extra_model_paths.yaml (read only)."""
    try:
        import yaml
        extra = yaml.safe_load((comfy_root / "extra_model_paths.yaml").read_text()) or {}
    except Exception:
        extra = {}
    folders = [comfy_root / "models" / kind for kind in ("diffusion_models", "unet", "text_encoders", "clip", "vae")]
    for section in extra.values():
        if isinstance(section, dict) and section.get("base_path"):
            base = Path(os.path.expanduser(section["base_path"]))
            folders += [base / str(value) for key, value in section.items() if key != "base_path"]
    return [name for name in (MODEL["unet"], MODEL["clip"], MODEL["vae"])
            if not any((folder / name).is_file() for folder in folders)]


def save_jpeg(png: Path, out: Path) -> str:
    try:
        from PIL import Image
        with Image.open(png) as image:
            image.convert("RGB").save(out, "JPEG", quality=92)
        return out.name
    except Exception as exc:
        return f"(not saved: {exc})"


def write_readme(out: Path, meta: dict, rows: list[dict]) -> None:
    per_step = step_time(rows)
    text = f"""# Photo preset measurement, {meta['date']}

TODO PHT-1. Made by `scripts/bench/photo_preset_bench.py`; the method and the reading are in
`docs/research/2026-12-01-artifacts_media-photo-preset.md`.

- GPU: {meta['gpu']} ({meta['total_mb']} MB); ComfyUI started by the bench, own folders, shared models read only
- Model: FLUX 3 Image Klein `{MODEL['unet']}`, text encoder `{MODEL['clip']}`, VAE `{MODEL['vae']}`
- Sampler: KSampler euler / simple, CFG 1, seed {SEED} (CarlEgid's graph `flux3.with_references`)
- Reference (no person), text -> image, 1024x1024, 20 steps, seed {REFERENCE_SEED}: "{REFERENCE_PROMPT}"
- Prompt of every measured image: "{PROMPT}"
- Size runs at {meta['size_steps']} steps (the preset in force); the GPU memory peak does not depend on the steps
- Time of one sampling step at 1024x1024: {per_step if per_step is not None else 'not measured'} s

{table(rows)}

Seconds: ComfyUI's own execution time of the image (model loads included when a model had to be loaded again).
ComfyUI peak: its process on the GPU (nvidia-smi, CUDA context included); GPU peak: the whole card.
Model in GPU: "partial" = ComfyUI kept part of a model outside the GPU ("loaded partially" in its log).

The owner looks at the JPEG copies and chooses the steps; only then `TIERS` in
`engine/integrations/comfyui/photo_preset.py` change. The PNG originals: `{meta['work']}/output`.
"""
    (out / "README.md").write_text(text, encoding="utf-8")


def measure(args: argparse.Namespace) -> int:
    started = time.monotonic()
    out = Path(args.out)
    work = Path(args.work) if args.work else Path(tempfile.mkdtemp(prefix="photo_preset_bench_"))
    work.mkdir(parents=True, exist_ok=True)
    try:
        return _measure(args, started, out, work)
    finally:
        if args.dry_run and not args.work:
            shutil.rmtree(work, ignore_errors=True)           # a dry run's own temporary folder


def _measure(args: argparse.Namespace, started: float, out: Path, work: Path) -> int:
    runs = plan_runs(tuple(args.steps), parse_sizes(args.sizes), args.size_steps, args.only)
    missing = check_models(Path(args.comfy_root).expanduser())
    print(f"plan: {len(runs)} images: " + ", ".join(run["name"] for run in runs))
    print(f"models missing: {missing or 'none'}; chats in progress: {len(chats_active())}; GPU: {gpu_state()}")
    for run in runs:
        workflow_for(run, f"bench/{run['name']}")              # every graph builds
    if missing:
        print("stop: the FLUX 3 files are not where ComfyUI looks for them")
        return 2
    if args.dry_run:
        return dry_comfy(args, runs, work) if args.start_comfy else _say("dry run: nothing started")
    budget_end = time.monotonic() + args.max_minutes * 60
    lock = open(args.gpu_lock, "w") if args.gpu_lock else None   # noqa: SIM115 (held until the end)
    if lock is not None:
        print(f"waiting for {args.gpu_lock} (up to {args.lock_wait_minutes} min)", flush=True)
        lock_end = time.monotonic() + args.lock_wait_minutes * 60
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= lock_end:
                    print("stop: the GPU lock stayed held")
                    return 3
                time.sleep(10)
        budget_end = time.monotonic() + args.max_minutes * 60
    limit_c = slowdown_c()
    reason = wait_free(set(), args.other_mb, limit_c, time.monotonic() + args.wait_minutes * 60)
    if reason:
        print(f"stop: {reason}")
        return 3
    out.mkdir(parents=True, exist_ok=True)
    comfy = Comfy(Path(args.comfy_root).expanduser(), Path(args.comfy_python).expanduser(), work)
    state = gpu_state()
    meta = {"date": dt.date.today().isoformat(), "gpu": state["name"], "total_mb": state["total_mb"],
            "size_steps": args.size_steps, "work": str(work), "comfyui_port": comfy.port}
    rows: list[dict] = []
    try:
        comfy.start()
        print(f"ComfyUI ready on port {comfy.port} (pid {comfy.process.pid})", flush=True)
        reference = None
        for run in runs:
            estimate = args.estimate_s * (run["width"] * run["height"]) / (1024 * 1024) * run["steps"] / 20
            if time.monotonic() + estimate > budget_end:
                rows.append({**run, "status": "skipped (time budget)"})
                continue
            if run["kind"] != "reference" and reference is None:
                rows.append({**run, "status": "skipped (no reference)"})
                continue
            row = one_image(comfy, run, args, limit_c, budget_end)
            rows.append(row)
            print(f"  {row['name']}: {row['status']} {row.get('seconds')} s, ComfyUI {row.get('comfy_peak_mb')} MB, "
                  f"GPU {row.get('gpu_peak_mb')} MB {row.get('offload') or ''}", flush=True)
            if row.get("png") and row["status"] == "ok":
                row["file"] = save_jpeg(Path(row["png"]), out / f"{row['name']}.jpg")
                if run["kind"] == "reference":
                    reference = Path(row["png"])
                    comfy.upload(reference, "reference.png")
            if row["status"] == "yielded":
                break
    finally:
        comfy.stop()
        if lock is not None:
            lock.close()
    meta["minutes"] = round((time.monotonic() - started) / 60, 1)
    meta["seconds_per_step_1024"] = step_time(rows)
    (out / "results.json").write_text(json.dumps({"meta": meta, "model": MODEL, "seed": SEED, "prompt": PROMPT,
                                                  "reference_prompt": REFERENCE_PROMPT, "rows": rows}, indent=2),
                                      encoding="utf-8")
    write_readme(out, meta, rows)
    print(f"done in {meta['minutes']} min: {out}")
    return 0


def _say(text: str) -> int:
    print(text)
    return 0


def dry_comfy(args: argparse.Namespace, runs: list[dict], work: Path) -> int:
    """ComfyUI started on the CPU (no GPU memory taken, no lock needed), every graph checked against its
    /object_info (node types and the model files it offers), then stopped."""
    comfy = Comfy(Path(args.comfy_root).expanduser(), Path(args.comfy_python).expanduser(), work)
    began = time.monotonic()
    try:
        comfy.start(cpu=True)
        print(f"ComfyUI (CPU) answered on port {comfy.port} after {time.monotonic() - began:.0f} s", flush=True)
        info = comfy.get("/object_info")
        problems = sorted({problem for run in runs for problem in graph_problems(workflow_for(run, "bench/x"), info)})
    finally:
        comfy.stop()
    alive = comfy.process is not None and comfy.process.poll() is None
    print(f"graphs: {'; '.join(problems) or 'every node and model file offered'}; ComfyUI stopped: {not alive}")
    return 1 if problems or alive else 0


def one_image(comfy: Comfy, run: dict, args: argparse.Namespace, limit_c: int, budget_end: float) -> dict:
    """One image, run again once after a chat that interrupted it."""
    row = dict(run)
    for _attempt in range(2):
        reason = wait_free({comfy.process.pid}, args.other_mb, limit_c, budget_end)
        if reason:
            return {**row, "status": f"skipped ({reason})"}
        offset = comfy.log_size()
        watch = Watch(comfy.process.pid, lambda: comfy.post("/interrupt"))
        watch.start()
        try:
            history = comfy.run(workflow_for(run, f"bench/{run['name']}"), args.image_timeout_s)
        except Exception as exc:
            history = {"status": {"messages": [["execution_error", {"exception_type": type(exc).__name__,
                                                                    "exception_message": str(exc)}]]}}
        finally:
            watch.stop()
        log_text = comfy.log_since(offset)
        error = history_error(history)
        row.update({"seconds": history_seconds(history), "comfy_peak_mb": watch.comfy_peak,
                    "gpu_peak_mb": watch.gpu_peak, "offload": offload_of(log_text),
                    "oom": is_oom(error) or is_oom(log_text), "error": error[:500]})
        if watch.chat:
            row["status"] = "yielded"
            continue                                            # wait_free waits for the chat to end
        png = output_file(history, comfy)
        row["status"] = "ok" if png and png.is_file() and not error else ("OOM" if row["oom"] else "error")
        row["png"] = str(png) if png else ""
        return row
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT / "eval" / "results" / "photo_preset" / dt.date.today().isoformat()))
    parser.add_argument("--work", default="", help="ComfyUI's own folders and the PNG originals (default: a new "
                                                     "temporary folder)")
    parser.add_argument("--comfy-root", default="~/ComfyUI")
    parser.add_argument("--comfy-python", default="~/miniforge3/envs/comfyui/bin/python")
    parser.add_argument("--gpu-lock", default="", help="flock file held for the whole measurement")
    parser.add_argument("--steps", type=int, nargs="+", default=list(STEPS))
    parser.add_argument("--sizes", default=",".join(f"{w}x{h}" for w, h in SIZES))
    parser.add_argument("--size-steps", type=int, default=20)
    parser.add_argument("--only", choices=("all", "steps", "sizes"), default="all")
    parser.add_argument("--max-minutes", type=float, default=30)
    parser.add_argument("--lock-wait-minutes", type=float, default=30)
    parser.add_argument("--wait-minutes", type=float, default=10, help="waiting for a free GPU before starting")
    parser.add_argument("--other-mb", type=int, default=1000, help="GPU memory other processes may hold")
    parser.add_argument("--estimate-s", type=float, default=150, help="expected seconds of a 1024x1024 20-step image")
    parser.add_argument("--image-timeout-s", type=int, default=900)
    parser.add_argument("--dry-run", action="store_true", help="check the models and build every graph; nothing runs")
    parser.add_argument("--start-comfy", action="store_true", help="with --dry-run: start ComfyUI and stop it")
    return measure(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
