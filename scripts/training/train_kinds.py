"""
UNS-28: the supervisor and the workers of the fine-tuning runs that are not a chat model's LoRA (train_lora.py keeps
those): an embedding model on pairs (embedding_worker.py) and a Piper voice on recordings (voice_worker.py). The
engine plans the run and writes its plan.json (engine/domains/science/mlresearch/training/kinds: finetune_run start
with args.kind), then starts this script; nothing here plans, downloads or installs anything.

  --supervise RUN_DIR     the run's supervisor in the engine's Python (training/supervisor.py: disk first, heat guard,
                          the engine's GPU lease, time / energy / step caps, stop and pause at a checkpoint); it starts
                          the worker below in the training Python, Hugging Face offline
  --resume RUN_DIR        the same supervisor for a stopped or interrupted run (finetune_run resume): the worker goes
                          on from the run's last checkpoint
  --worker PLAN_JSON [--from-checkpoint DIR]   the worker of the plan's kind (started by the supervisor only)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))
WORKERS = {"embedding": "embedding_worker", "voice": "voice_worker", "image": "image_worker"}   # FEAT-15: image


def read_job(run_dir: Path) -> dict:
    path = Path(run_dir) / "plan.json"
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return job if isinstance(job, dict) and job.get("kind") in WORKERS and job.get("limits") else {}


def supervise_run(run_dir: Path, fresh: bool) -> int:
    from engine.domains.science.mlresearch.training import run_record
    from engine.domains.science.mlresearch.training.supervisor import live_probes, supervise, worker_launcher

    job = read_job(run_dir)
    if not job:
        print(f"{run_dir}: not a run folder of an embedding / voice run (plan.json with kind and limits)",
              file=sys.stderr)
        return 2
    active = run_record.active_run(run_dir.parent)
    if active and active["handle"] != run_dir.name:
        print(f"Not started: {active['handle']} is running (one GPU job at a time)", file=sys.stderr)
        return 2
    if fresh and not (run_dir / "reproducibility.json").is_file():
        try:
            run_record.write_reproducibility(run_dir, job["python"], job, job.get("hardware") or {})
        except Exception as exc:                  # noqa: BLE001 - the record never stops the run
            print(f"reproducibility record not written: {exc}", flush=True)
    print(f"{job['kind']} run in {job['python']}; run folder: {run_dir}", flush=True)
    launch = worker_launcher(job["python"], Path(__file__).resolve(), run_dir / "plan.json")
    return supervise(run_dir, job, launch, live_probes(run_dir))


def run_worker(job_file: Path, checkpoint: Path | None) -> int:
    import importlib

    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    module = importlib.import_module(WORKERS[job["kind"]])
    return module.worker(Path(job_file), checkpoint)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Supervisor and workers of the embedding / voice fine-tuning runs "
                                                 "(started by CarlEgid: finetune_run start with kind)")
    parser.add_argument("--supervise", metavar="RUN_DIR", help="supervise a new run the engine planned")
    parser.add_argument("--resume", metavar="RUN_DIR", help="supervise a stopped / interrupted run again")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--from-checkpoint", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        return run_worker(Path(args.worker), Path(args.from_checkpoint) if args.from_checkpoint else None)
    target = args.supervise or args.resume
    if not target:
        parser.print_help()
        return 2
    return supervise_run(Path(target).expanduser().resolve(), fresh=bool(args.supervise))


if __name__ == "__main__":
    sys.exit(main())
