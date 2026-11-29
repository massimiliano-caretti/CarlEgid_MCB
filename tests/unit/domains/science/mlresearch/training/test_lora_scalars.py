"""
UNS-10, the worker side (scripts/training/lora_scalars.py): the cadence keeps the logging under its budget of a
training step on any machine and narrows again when writes get cheap; a broken sink is dropped without stopping the
run; W&B is forced offline with its files in the run folder; the callback writes the chosen steps' scalars and every
evaluation, and without logs only the history of the live charts (FEAT-1). The last test is the real HF Trainer on a tiny CPU model with a fake
tensorboardX writer (skipped without the training Python).
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("training")
scalars = importlib.import_module("lora_scalars")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Sink:
    name = "fake"

    def __init__(self, clock=None, cost=0.0, fail=False):
        self.rows, self.clock, self.cost, self.fail, self.closed = [], clock, cost, fail, False

    def write(self, step, values):
        if self.fail:
            raise OSError("disk full")
        if self.clock:
            self.clock.now += self.cost
        self.rows.append((step, dict(values)))

    def close(self):
        self.closed = True


def test_cheap_writes_keep_every_step_and_dear_ones_widen_the_spacing_under_the_budget():
    clock = Clock()
    sink = Sink(clock, cost=0.00001)                       # 10 us against a 10 ms step: 0.1 %
    log = scalars.ScalarLog([sink], clock=clock)
    for step in range(1, 51):
        log.step_time(0.010)
        if log.due(step):
            log.write(step, {"train/loss": 1.0})
    assert log.every == 1 and log.writes == 50
    sink.cost = 0.002                                      # 2 ms a write: every step would be 20 %
    for step in range(51, 2001):
        log.step_time(0.010)
        if log.due(step):
            log.write(step, {"train/loss": 1.0})
    assert log.every >= 64 and log.every & (log.every - 1) == 0      # a power of two
    late = log.spent - 50 * 0.00001
    assert late / (1950 * 0.010) <= scalars.BUDGET
    sink.cost = 0.00001                                    # cheap again: back down to every step
    for step in range(2001, 3000):
        log.step_time(0.010)
        if log.due(step):
            log.write(step, {"train/loss": 1.0})
    assert log.every == 1


def test_a_broken_sink_is_dropped_and_the_others_go_on(capsys):
    good, bad = Sink(), Sink(fail=True)
    log = scalars.ScalarLog([bad, good])
    log.step_time(0.01)
    log.write(1, {"train/loss": 2.0})
    log.write(2, {"train/loss": 1.0})
    assert log.sinks == [good] and [row[0] for row in good.rows] == [1, 2]
    assert "Training log fake stopped: disk full" in capsys.readouterr().out
    log.close()
    assert good.closed and log.sinks == [] and not log.due(4)


def test_wandb_is_forced_offline_inside_the_run_folder(tmp_path):
    environ = {"WANDB_MODE": "online", "WANDB_SILENT": "false"}
    scalars.offline_environment(tmp_path, environ)
    assert environ["WANDB_MODE"] == "offline" and environ["WANDB_DIR"] == str(tmp_path)
    assert all(environ[name].startswith(str(tmp_path)) for name in ("WANDB_CONFIG_DIR", "WANDB_CACHE_DIR",
                                                                    "WANDB_DATA_DIR"))
    assert environ["WANDB_SILENT"] == "false" and environ["WANDB_DISABLE_GIT"] == "true"

    class Settings:
        def __init__(self, **options):
            if "x_disable_stats" in options:
                raise TypeError("unknown field")
            self.options = options

    made = scalars.wandb_settings(SimpleNamespace(Settings=Settings))
    assert made.options == {"console": "off", "disable_git": True, "save_code": False, "_disable_stats": True}


def test_the_heat_is_read_at_most_every_few_seconds(tmp_path):
    clock = Clock()
    (tmp_path / "run.json").write_text(json.dumps({"temperatures": {"GPU": 71.0, "CPU": 80}}))
    heat = scalars.Temperatures(tmp_path, clock)
    assert heat.read() == {"system/gpu_temperature_c": 71.0, "system/cpu_temperature_c": 80.0}
    (tmp_path / "run.json").write_text(json.dumps({"temperatures": {"GPU": 90.0}}))
    clock.now = 1.0
    assert heat.read()["system/gpu_temperature_c"] == 71.0
    clock.now = 1.0 + scalars.TEMPERATURE_EVERY_S
    assert heat.read() == {"system/gpu_temperature_c": 90.0}


class Base:
    """The part of transformers' TrainerCallback the callback relies on (its hooks are plain methods)."""


def test_without_logs_the_history_of_the_live_charts_is_still_written(tmp_path):
    """FEAT-1: with "none" the one sink is metrics/history.jsonl (the Training page's live charts)."""
    clock = Clock()
    meter = SimpleNamespace(last_tokens=100, last_allocated=256.0, last_used=None)
    (callback,) = scalars.callbacks(Base, tmp_path, {"logging": {"to": "none"}}, meter, clock)
    callback.on_train_begin(None, None, None)
    for step in (1, 2):
        clock.now += 0.25
        state = SimpleNamespace(global_step=step)
        callback.on_step_end(None, state, None)
        callback.on_log(None, state, None, logs={"loss": 2.0 / step, "learning_rate": 1e-4})
    callback.on_log(None, SimpleNamespace(global_step=2), None, logs={"eval_loss": 1.5})
    callback.on_train_end(None, None, None)
    rows = [json.loads(line) for line in (tmp_path / "metrics" / "history.jsonl").read_text().splitlines()]
    assert [row["step"] for row in rows] == [1, 2, 2] and rows[0]["train/loss"] == 2.0
    assert rows[2]["eval/loss"] == 1.5 and all("t" in row for row in rows)


def test_the_callback_writes_the_steps_and_every_evaluation(tmp_path, monkeypatch):
    sink = Sink()
    monkeypatch.setattr(scalars, "open_sinks", lambda run_dir, target, name, config: [sink])
    clock = Clock()
    meter = SimpleNamespace(last_tokens=200, last_allocated=512.0, last_used=None)
    (callback,) = scalars.callbacks(Base, tmp_path, {"logging": {"to": "tensorboard", "every": 2}}, meter, clock)
    callback.on_train_begin(None, None, None)
    for step in (1, 2, 3, 4):
        clock.now += 0.5
        state = SimpleNamespace(global_step=step)
        callback.on_step_end(None, state, None)
        callback.on_log(None, state, None, logs={"loss": 1.0 / step, "learning_rate": 1e-4, "grad_norm": 0.3})
    callback.on_log(None, SimpleNamespace(global_step=4), None, logs={"eval_loss": 0.9, "eval_runtime": 1.0})
    callback.on_train_end(None, None, None)
    assert [step for step, _ in sink.rows] == [2, 4, 4]
    first = sink.rows[0][1]
    assert first == {"train/loss": 0.5, "train/learning_rate": 1e-4, "train/grad_norm": 0.3,
                     "train/step_time_s": 0.5, "train/tokens_per_s": 400.0, "system/vram_allocated_mb": 512.0}
    assert sink.rows[2][1] == {"eval/loss": 0.9} and sink.closed


def test_the_run_config_names_the_base_folder_only():
    job = {"base_model": "/home/someone/models/qwen", "seed": 3, "plan": {"method": "lora", "lora_rank": 8,
                                                                          "optim": None}, "hyper": {"use_dora": True}}
    assert scalars.run_config(job) == {"base_model": "qwen", "seed": 3, "method": "lora", "lora_rank": 8,
                                       "use_dora": True}


FAKE_WRITER = '''
import json, os
class SummaryWriter:
    def __init__(self, log_dir, flush_secs=30):
        os.makedirs(log_dir, exist_ok=True)
        self.handle = open(os.path.join(log_dir, "scalars.jsonl"), "a")
    def add_scalar(self, tag, value, step):
        self.handle.write(json.dumps([tag, value, step]) + "\\n")
    def flush(self):
        self.handle.flush()
    def close(self):
        self.handle.close()
'''


def test_the_real_trainer_writes_the_scalars_into_the_run_folder(tmp_path):
    for name in ("torch", "transformers", "peft", "tokenizers"):
        pytest.importorskip(name)
    if importlib.util.find_spec("tensorboard") is None:          # torch's writer would be taken first otherwise
        (tmp_path / "fake" / "tensorboardX").mkdir(parents=True)
        (tmp_path / "fake" / "tensorboardX" / "__init__.py").write_text(FAKE_WRITER)
    else:
        pytest.skip("tensorboard installed: this test fakes tensorboardX")
    from tests.support import tiny_causal_lm as tiny

    base = tiny.model_folder(tmp_path / "model")
    tiny.write_dataset(tmp_path / "data")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    plan = {"method": "lora", "device": "cpu", "dtype": "fp32", "seq_len": 64, "batch_size": 2, "grad_accum": 2,
            "lora_rank": 4, "lora_alpha": 8, "epochs": 2, "learning_rate": 1e-3}
    job = {"plan": plan, "base_model": str(base), "data_dir": str(tmp_path / "data"), "out_dir": str(run_dir),
           "seed": 3, "limits": {"keep_checkpoints": 1, "checkpoint_steps": 100}, "logging": {"to": "tensorboard"}}
    (run_dir / "plan.json").write_text(json.dumps(job))
    environ = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path / "fake"), os.environ.get("PYTHONPATH", "")])}
    done = subprocess.run([sys.executable, str(SCRIPTS / "training" / "train_lora.py"), "--worker",
                           str(run_dir / "plan.json")], capture_output=True, text=True, timeout=300, env=environ)
    assert done.returncode == 0, done.stderr[-2000:]
    rows = [json.loads(line) for line in (run_dir / "logs" / "tensorboard" / "scalars.jsonl").read_text().splitlines()]
    tags = {tag for tag, _, _ in rows}
    assert {"train/loss", "train/learning_rate", "train/grad_norm", "train/step_time_s", "eval/loss"} <= tags
    assert sorted({step for tag, _, step in rows if tag == "train/loss"}) == list(range(1, 7))
    assert "Training log: " in done.stdout and (run_dir / "adapter" / "adapter_config.json").is_file()
