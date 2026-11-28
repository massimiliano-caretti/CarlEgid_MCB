"""
The worker of a voice run (UNS-28): runs INSIDE the voice training Python (piper-tts with its "train" extra: torch,
lightning...), started by the supervisor as `train_kinds.py --worker plan.json [--from-checkpoint DIR]`. Offline.

  1. the usable clips (voice_data.py: WAV, transcript, inside the dataset folder, 0.5-20 s) are written as the Piper
     trainer's metadata.csv in <run>/voice_data (absolute audio paths; the recordings are never copied)
  2. the VITS model takes the base checkpoint's hyperparameters and its weights (Piper's warm start: a fresh
     optimizer, the voice's own sample rate and symbols), then trains with Lightning; every batch goes through the
     run's StepGuard (pause / stop / duty cycle / caps) and RunMeter, a Lightning checkpoint every checkpoint_steps
     and before a pause or a stop (checkpoints/checkpoint-<step>/model.ckpt: a resume continues it, optimizer and
     epoch included)
  3. the last checkpoint is exported to <run>/voice/<name>.onnx with its .onnx.json (piper.train.export_onnx); the
     voice is put into the voices store only by finetune_run export run: true (asked), and speaks only when chosen
"""

from __future__ import annotations

import inspect
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

CKPT = "model.ckpt"


def model_options(hyper_parameters: dict, accepted: set[str], plan: dict, base: str | None) -> dict:
    """The VitsModel arguments: the base checkpoint's own (those the installed trainer accepts), the plan's batch and
    learning rate, and the warm start from the base (None on a resume: the checkpoint has the weights)."""
    options = {key: value for key, value in (hyper_parameters or {}).items() if key in accepted}
    options.update(batch_size=int(plan["batch_size"]), learning_rate=float(plan["learning_rate"]))
    if base and "warmstart_ckpt" in accepted:
        options["warmstart_ckpt"] = base
    return options


def worker(job_file: Path, resume: Path | None = None) -> int:  # pragma: no cover - needs torch + lightning + piper
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    plan, run_dir, voice = job["plan"], Path(job["out_dir"]), job.get("voice") or {}
    import lightning as L
    import torch
    from piper.train.vits.dataset import VitsDataModule
    from piper.train.vits.lightning import VitsModel

    from engine.domains.science.mlresearch.training import run_files as files
    from engine.domains.science.mlresearch.training.kinds import voice_data
    from engine.domains.science.mlresearch.training.run_meter import RunMeter
    from engine.domains.science.mlresearch.training.step_guard import GO, Decision, Limits, StepGuard

    torch.manual_seed(int(job.get("seed") or 42))
    limits, extra = Limits.from_dict(job.get("limits")), job.get("limits") or {}
    guard = StepGuard(run_dir, limits, parent_pid=os.getppid(), resume_from=resume)
    signal.signal(signal.SIGTERM, lambda *_: guard.request("CarlEgid stops: checkpoint and pause"))
    meter = RunMeter(torch, plan["device"])
    name = str(voice.get("name") or "voice")
    usable, _, _ = voice_data.checked(Path(job["data_dir"]))
    work = run_dir / "voice_data"
    csv_path = voice_data.write_metadata(usable, work / "metadata.csv")
    out = run_dir / "voice"
    out.mkdir(parents=True, exist_ok=True)
    base = torch.load(plan["base_checkpoint"], map_location="cpu", weights_only=False)
    hyper = base.get("hyper_parameters") or {}
    accepted = set(inspect.signature(VitsModel.__init__).parameters) - {"self"}
    model = VitsModel(**model_options(hyper, accepted, plan, None if resume else plan["base_checkpoint"]))
    data = VitsDataModule(csv_path=csv_path, cache_dir=work / "cache", espeak_voice=plan["espeak_voice"],
                          config_path=out / f"{name}.onnx.json", voice_name=name,
                          sample_rate=int(hyper.get("sample_rate") or 22050), batch_size=int(plan["batch_size"]),
                          num_symbols=int(hyper.get("num_symbols") or 256), num_workers=1)
    every = max(1, int(extra.get("checkpoint_steps") or 50))
    state = {"step": int(files.read_json(resume / files.PROGRESS).get("step") or 0) if resume else 0,
             "decision": GO}

    class Guard(L.Callback):
        def on_train_batch_end(self, trainer, module, outputs, batch, batch_index):
            state["step"] += 1
            meter.step(0)
            loss = trainer.callback_metrics.get("loss_gen_all")
            decision = guard.step(state["step"], 0, float(loss) if loss is not None else None)
            if state["step"] % every == 0 or not decision.go:
                trainer.save_checkpoint(run_dir / files.CHECKPOINTS / f"checkpoint-{state['step']}" / CKPT)
                saved = guard.checkpoint_saved()
                decision = decision if not decision.go else saved
            if not decision.go:
                state["decision"] = decision
                trainer.should_stop = True

    trainer = L.Trainer(max_epochs=int(plan["epochs"]), accelerator="gpu" if plan["device"] == "cuda" else "cpu",
                        devices=1, callbacks=[Guard()], enable_checkpointing=False, logger=False,
                        default_root_dir=str(run_dir))
    trainer.fit(model, datamodule=data, ckpt_path=str(resume / CKPT) if resume else None)
    files.append_line(run_dir / files.METRICS / files.SEGMENTS, meter.summary())
    if not state["decision"].go:
        return guard.record_exit(state["decision"])
    final = run_dir / files.CHECKPOINTS / f"checkpoint-{state['step']}" / CKPT
    trainer.save_checkpoint(final)
    exported = subprocess.run([sys.executable, "-m", "piper.train.export_onnx", "--checkpoint", str(final),
                               "--output-file", str(out / f"{name}.onnx")], check=False)
    if exported.returncode != 0:
        print("The voice was trained but its .onnx export failed: the checkpoint is kept", flush=True)
        return guard.record_exit(Decision(files.STOP, "the .onnx export failed (the checkpoint is kept)"))
    print(f"Voice saved in {out / (name + '.onnx')} (finetune_run export puts it into the voices store)", flush=True)
    return guard.record_exit(GO)
