"""
UNS-28: the scripts of the other kinds of run without torch: train_kinds.py (its supervisor refuses a folder that is
not a kind run and a second GPU job, writes the reproducibility record once, and starts the worker of the plan's kind
through the same worker launcher as a LoRA run), the embedding worker's seeded batches, columns and learning-rate
schedule, and the voice worker's model options (the base checkpoint's own, the warm start only on a fresh run).
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.training import run_files as files

SCRIPTS = Path(__file__).resolve().parents[6] / "scripts" / "training"


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"uns28_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def train_kinds():
    return _script("train_kinds")


def test_seeded_batches_are_the_same_on_every_run_and_change_per_epoch():
    worker = _script("embedding_worker")
    rows = [{"anchor": f"q{index}", "positive": f"p{index}"} for index in range(9)]
    first = worker.batches_of(rows, 4, seed=1, epoch=0)
    assert first == worker.batches_of(rows, 4, seed=1, epoch=0) and [len(batch) for batch in first] == [4, 4]
    assert first != worker.batches_of(rows, 4, seed=1, epoch=1)        # a lone last row has no negative: dropped
    triplets = [{"anchor": "a", "positive": "b", "negative": "c"}, {"anchor": "d", "positive": "e", "negative": "f"}]
    assert worker.columns(triplets) == [["a", "d"], ["b", "e"], ["c", "f"]]
    assert len(worker.columns([*triplets, {"anchor": "g", "positive": "h"}])) == 2
    assert worker.schedule(0, 100, 0.1) == 0.1 and worker.schedule(9, 100, 0.1) == 1.0
    assert worker.schedule(55, 100, 0.1) == pytest.approx(0.5) and worker.schedule(100, 100, 0.1) == 0.0


def test_the_voice_model_takes_the_bases_options_and_warm_starts_only_fresh():
    worker = _script("voice_worker")
    hyper = {"sample_rate": 22050, "num_symbols": 256, "unknown_option": 1, "batch_size": 32}
    accepted = {"sample_rate", "num_symbols", "batch_size", "learning_rate", "warmstart_ckpt"}
    plan = {"batch_size": 16, "learning_rate": 1e-4}
    fresh = worker.model_options(hyper, accepted, plan, "/base.ckpt")
    assert fresh == {"sample_rate": 22050, "num_symbols": 256, "batch_size": 16, "learning_rate": 1e-4,
                     "warmstart_ckpt": "/base.ckpt"}
    assert "warmstart_ckpt" not in worker.model_options(hyper, accepted, plan, None)


def test_the_supervisor_refuses_what_is_not_a_kind_run(train_kinds, tmp_path, capsys):
    assert train_kinds.main([]) == 2
    files.write_json(tmp_path / "run" / files.PLAN, {"plan": {}, "limits": {}})              # a LoRA folder
    assert train_kinds.main(["--supervise", str(tmp_path / "run")]) == 2
    assert "not a run folder of an embedding / voice run" in capsys.readouterr().err


def test_one_gpu_job_at_a_time_and_the_worker_of_the_plans_kind(train_kinds, tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.training import run_record, supervisor

    root = tmp_path / "lora"
    job = {"kind": "embedding", "python": "/env/python", "limits": {"poll_s": 2}, "data_dir": str(tmp_path),
           "plan": {}, "seed": 1}
    files.write_json(root / "mine" / files.PLAN, job)
    files.write_json(root / "other" / files.RUN, {"status": files.RUNNING})
    files.write_json(root / "other" / files.HOST, {"pid": os.getpid()})
    assert train_kinds.main(["--supervise", str(root / "mine")]) == 2
    (root / "other" / files.RUN).unlink()
    seen, records = {}, []
    monkeypatch.setattr(run_record, "write_reproducibility", lambda *args, **kwargs: records.append(args[0]))
    monkeypatch.setattr(supervisor, "live_probes", lambda run_dir: "probes")

    def supervise(run_dir, job, launch, probes):
        seen.update(run_dir=run_dir, kind=job["kind"], probes=probes, launch=launch)
        return 0

    monkeypatch.setattr(supervisor, "supervise", supervise)
    popen = []
    monkeypatch.setattr(supervisor.subprocess, "Popen", lambda command, cwd, env: popen.append((command, env)))
    assert train_kinds.main(["--supervise", str(root / "mine")]) == 0
    assert seen["kind"] == "embedding" and seen["probes"] == "probes" and records == [(root / "mine").resolve()]
    seen["launch"](None)
    command, env = popen[0]
    assert command[0] == "/env/python" and command[1].endswith("train_kinds.py") and command[2] == "--worker"
    assert env["HF_HUB_OFFLINE"] == "1"
    assert train_kinds.main(["--resume", str(root / "mine")]) == 0 and len(records) == 1     # recorded once


def test_the_worker_of_the_plans_kind_runs(train_kinds, tmp_path, monkeypatch):
    calls = []
    fake = types.ModuleType("voice_worker")
    fake.worker = lambda job_file, checkpoint: calls.append((job_file, checkpoint)) or 0
    monkeypatch.setitem(sys.modules, "voice_worker", fake)
    files.write_json(tmp_path / files.PLAN, {"kind": "voice"})
    assert train_kinds.main(["--worker", str(tmp_path / files.PLAN), "--from-checkpoint", str(tmp_path / "c")]) == 0
    assert calls == [(tmp_path / files.PLAN, tmp_path / "c")]
