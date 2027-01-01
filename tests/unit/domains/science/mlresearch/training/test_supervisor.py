"""
The supervisor of a fine-tuning run with FAKE processes (tests/support/fake_training_worker.py: a real process that
trains nothing) and fake sensors: the lease pauses within one step and the run resumes, worry pauses, fear
checkpoints and stops, each cap stops, low disk refuses, a killed run is resumable and continues from its last
checkpoint to the same result, and every measure is in the run's metrics. No GPU, no model, temporary folders only.
"""

from __future__ import annotations

import importlib.util
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record, thermal_guard
from engine.domains.science.mlresearch.training.supervisor import Probes, Supervisor
from engine.domains.science.mlresearch.training.thermal_guard import HeatReading

SUPPORT = Path(__file__).resolve().parents[5] / "support"
WORKER = SUPPORT / "fake_training_worker.py"
DRIVER = SUPPORT / "fake_training_supervisor.py"
POLL = 0.03


def _fake_module():
    spec = importlib.util.spec_from_file_location("fake_training_worker", WORKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reference(steps: int, seed: int = 7) -> float:
    """The weight an uninterrupted run reaches."""
    update, weight = _fake_module().update, 0.0
    for step in range(1, steps + 1):
        weight = update(weight, seed, step)
    return weight


def make_run(tmp_path: Path, steps: int = 20, delay: float = 0.02, disk_mb: float = 1.0, **limits) -> Path:
    run_dir = tmp_path / "training" / "lora" / "toy-1"
    run_dir.mkdir(parents=True)
    job = {"plan": {"estimated_disk_mb": disk_mb, "estimated_mb": 0, "device": "cpu"}, "seed": 7,
           "fake": {"steps": steps, "checkpoint_steps": 3, "delay": delay},
           "limits": {"keep_checkpoints": 2, "disk_margin_mb": 1.0, "poll_s": POLL, "duty_rest": 0.5,
                      "thermal_guard": True, **limits}}
    files.write_json(run_dir / files.PLAN, job)
    return run_dir


def launcher(run_dir: Path, launched: list | None = None):
    def launch(checkpoint):
        if launched is not None:
            launched.append(checkpoint)
        return subprocess.Popen([sys.executable, str(WORKER), str(run_dir), *([str(checkpoint)] if checkpoint else [])])
    return launch


class Heat:
    """A fake sensor: the level the test sets, the power it says (W)."""
    def __init__(self, power_w: float | None = None):
        self.level, self.power_w = thermal_guard.COMFORT, power_w

    def __call__(self) -> HeatReading:
        return HeatReading(self.level, self.level, "GPU 0 (fake) 88 °C" if self.level else "", {"GPU": 60.0 + self.level},
                           self.power_w)


def supervisor(run_dir: Path, heat=None, launched=None) -> Supervisor:
    return Supervisor(run_dir, files.read_json(run_dir / files.PLAN), launcher(run_dir, launched),
                      Probes(heat=heat or (lambda: None), vram_free_mb=lambda: None, sleep=time.sleep))


def in_thread(target) -> tuple[threading.Thread, dict]:
    result: dict = {}
    thread = threading.Thread(target=lambda: result.update(code=target()), daemon=True)
    thread.start()
    return thread, result


def wait_for(condition, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def status(run_dir: Path) -> dict:
    return files.read_json(run_dir / files.RUN)


def step(run_dir: Path) -> int:
    return int(files.read_json(run_dir / files.PROGRESS).get("step") or 0)


def final(run_dir: Path) -> dict:
    return files.read_json(run_dir / files.ADAPTER / "final.json")


# --------------------------------------------------------------------------- #
# A whole run and its measures
# --------------------------------------------------------------------------- #

def test_an_uninterrupted_fake_run_finishes_with_every_measure(tmp_path):
    run_dir = make_run(tmp_path, steps=12)
    code = supervisor(run_dir, heat=Heat(power_w=50.0)).run()
    assert code == files.EXIT_DONE and status(run_dir)["status"] == files.FINISHED
    assert final(run_dir)["step"] == 12 and final(run_dir)["weight"] == pytest.approx(reference(12))
    assert [path.name for path in files.checkpoints(run_dir)] == ["checkpoint-9", "checkpoint-12"]   # last 2 kept
    metrics = files.read_json(run_dir / files.METRICS / files.RUN_METRICS)
    for key in ("segments", "steps", "tokens_trained", "tokens_per_s", "train_wall_s", "run_wall_s",
                "peak_vram_allocated_mb", "peak_device_used_mb", "peak_rss_mb", "device", "versions", "energy_wh",
                "power_peak_w", "temperatures_max_c"):
        assert key in metrics, key
    assert metrics["tokens_trained"] == 12 * 64 and metrics["tokens_per_s"] > 0 and metrics["steps"] == 12
    assert metrics["peak_vram_allocated_mb"] == "not measured" and metrics["device"] == "cpu"   # CPU: no VRAM
    assert metrics["peak_rss_mb"] > 0 and metrics["energy_wh"] > 0 and metrics["power_peak_w"] == 50.0
    assert metrics["temperatures_max_c"] == {"GPU": 60.0} and metrics["versions"]["python"]


def test_without_a_power_reading_the_energy_is_not_measured(tmp_path):
    run_dir = make_run(tmp_path, steps=4)
    assert supervisor(run_dir).run() == files.EXIT_DONE
    metrics = files.read_json(run_dir / files.METRICS / files.RUN_METRICS)
    assert metrics["energy_wh"] == "not measured" and metrics["temperatures_max_c"] == "not measured"


# --------------------------------------------------------------------------- #
# The GPU lease (lease.json from the engine)
# --------------------------------------------------------------------------- #

def test_a_turn_needing_the_vram_pauses_the_run_within_one_step_and_it_resumes(tmp_path):
    run_dir = make_run(tmp_path, steps=30, delay=0.05)
    launched: list = []
    thread, result = in_thread(supervisor(run_dir, launched=launched).run)
    wait_for(lambda: step(run_dir) >= 4)
    files.write_json(run_dir / files.LEASE, {"state": files.PAUSE, "reason": "a chat turn needs the VRAM"})
    asked_at = step(run_dir)
    wait_for(lambda: status(run_dir).get("status") == files.PAUSED and not status(run_dir).get("holds_gpu"))
    paused_at = files.checkpoint_step(files.latest_checkpoint(run_dir))
    assert paused_at <= asked_at + 2                       # one supervisor poll + the step in progress
    assert step(run_dir) == paused_at                      # the checkpoint is the step it stopped at
    assert status(run_dir)["reason"] == "a chat turn needs the VRAM"
    time.sleep(0.2)
    assert step(run_dir) == paused_at and len(launched) == 1   # stays paused while the lease says so
    files.write_json(run_dir / files.LEASE, {"state": files.GO, "reason": ""})
    thread.join(60)
    assert result["code"] == files.EXIT_DONE and launched[1].name == f"checkpoint-{paused_at}"
    assert final(run_dir)["step"] == 30 and final(run_dir)["weight"] == pytest.approx(reference(30))


# --------------------------------------------------------------------------- #
# Heat
# --------------------------------------------------------------------------- #

def test_heat_above_comfort_rests_between_steps(tmp_path):
    run_dir = make_run(tmp_path, steps=6, delay=0.02)
    heat = Heat()
    heat.level = thermal_guard.DISCOMFORT
    assert supervisor(run_dir, heat=heat).run() == files.EXIT_DONE
    assert files.read_json(run_dir / files.CONTROL)["duty_rest"] == 0.5
    assert "duty cycle" in files.read_json(run_dir / files.CONTROL)["reason"]


def test_a_sensor_at_worry_pauses_and_at_fear_checkpoints_and_stops(tmp_path):
    run_dir = make_run(tmp_path, steps=200, delay=0.03)
    heat = Heat()
    thread, result = in_thread(supervisor(run_dir, heat=heat).run)
    wait_for(lambda: step(run_dir) >= 3)
    heat.level = thermal_guard.WORRY
    wait_for(lambda: status(run_dir).get("status") == files.PAUSED)
    assert status(run_dir)["reason"].startswith("heat at worry") and not status(run_dir)["holds_gpu"]
    paused_at = step(run_dir)
    time.sleep(0.2)
    assert step(run_dir) == paused_at                      # no worker while the chip is at worry
    heat.level = thermal_guard.COMFORT
    wait_for(lambda: step(run_dir) > paused_at + 2)        # cooled: resumed from the checkpoint
    heat.level = thermal_guard.FEAR
    thread.join(30)
    assert result["code"] == files.EXIT_STOPPED and status(run_dir)["status"] == files.STOPPED
    assert status(run_dir)["reason"].startswith("heat at fear")
    stopped_at = step(run_dir)
    assert files.checkpoint_step(files.latest_checkpoint(run_dir)) == stopped_at   # checkpoint first, then stop
    assert [run["handle"] for run in run_record.resumable(run_dir.parent)] == ["toy-1"]


# --------------------------------------------------------------------------- #
# Caps and disk
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("limits, power, words", [
    ({"max_steps": 5}, None, "step cap"),
    ({"max_wall_s": 0.3}, None, "wall-time cap"),
    ({"max_energy_wh": 1.0}, 36000.0, "energy cap"),
])
def test_each_cap_stops_the_run(tmp_path, limits, power, words):
    run_dir = make_run(tmp_path, steps=500, delay=0.03, **limits)
    code = supervisor(run_dir, heat=Heat(power_w=power)).run()
    assert code == files.EXIT_STOPPED and status(run_dir)["status"] == files.STOPPED
    assert words in status(run_dir)["reason"] and not (run_dir / files.ADAPTER).exists()
    assert files.latest_checkpoint(run_dir) is not None
    if "max_steps" in limits:
        assert step(run_dir) == 5


def test_low_disk_refuses_to_start(tmp_path):
    run_dir = make_run(tmp_path, disk_mb=1e12)
    launched: list = []
    assert supervisor(run_dir, launched=launched).run() == 2
    assert launched == [] and status(run_dir)["status"] == files.REFUSED and "not enough disk" in status(run_dir)["reason"]


def test_a_checkpoint_without_room_on_the_disk_stops_the_run(tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.training.step_guard import Limits, StepGuard

    run_dir = make_run(tmp_path)
    (run_dir / files.CHECKPOINTS / "checkpoint-3").mkdir(parents=True)
    guard = StepGuard(run_dir, Limits(disk_margin_mb=10240, disk_need_mb=500), free_mb=lambda path: 8000.0)
    decision = guard.checkpoint_saved()
    assert decision.action == files.STOP and "disk: 8000 MB free" in decision.reason


# --------------------------------------------------------------------------- #
# Interruption and resume
# --------------------------------------------------------------------------- #

def _start_driver(run_dir: Path) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, str(DRIVER), str(run_dir)], start_new_session=True)


def test_a_killed_run_leaves_a_resumable_record_that_resumes_from_its_last_checkpoint(tmp_path):
    run_dir = make_run(tmp_path, steps=24, delay=0.03)
    driver = _start_driver(run_dir)
    try:
        wait_for(lambda: files.checkpoint_step(files.latest_checkpoint(run_dir)) >= 6)
        os.killpg(driver.pid, signal.SIGKILL)               # the engine and its children killed at once
    finally:
        driver.wait(10)
    time.sleep(0.2)                                          # the orphaned worker is gone with its group
    assert status(run_dir)["status"] == files.RUNNING        # what the dead run said last
    marked = run_record.mark_interrupted(run_dir.parent)
    assert [run["handle"] for run in marked] == ["toy-1"] and status(run_dir)["status"] == files.RESUMABLE
    last = files.latest_checkpoint(run_dir)
    assert status(run_dir)["last_checkpoint"] == last.name
    assert run_record.mark_interrupted(run_dir.parent) == []                 # never restarted by itself
    launched: list = []
    assert supervisor(run_dir, launched=launched).run() == files.EXIT_DONE
    assert launched == [last]                                # resumed from the last checkpoint, not from zero
    segments = files.read_lines(run_dir / files.METRICS / files.SEGMENTS)
    assert segments[-1]["steps"] == 24 - files.checkpoint_step(last)
    assert final(run_dir)["step"] == 24 and final(run_dir)["weight"] == pytest.approx(reference(24))


def test_sigterm_checkpoints_and_leaves_the_run_resumable(tmp_path):
    run_dir = make_run(tmp_path, steps=400, delay=0.03)
    driver = _start_driver(run_dir)
    try:
        wait_for(lambda: step(run_dir) >= 4)
        driver.send_signal(signal.SIGTERM)
        assert driver.wait(30) == files.EXIT_PAUSED
    finally:
        if driver.poll() is None:
            os.killpg(driver.pid, signal.SIGKILL)
    assert status(run_dir)["status"] == files.RESUMABLE
    assert files.checkpoint_step(files.latest_checkpoint(run_dir)) == step(run_dir)


def test_the_owners_stop_request_checkpoints_and_leaves_the_run_resumable(tmp_path):
    """I213 M2 finetune_run stop: stop_request.json is a STOP, the worker checkpoints first."""
    run_dir = make_run(tmp_path, steps=200, delay=0.03)
    thread, result = in_thread(supervisor(run_dir).run)
    wait_for(lambda: step(run_dir) >= 4)
    files.write_json(run_dir / files.STOP_REQUEST, {"reason": "stopped by the owner"})
    thread.join(30)
    assert result["code"] == files.EXIT_STOPPED and status(run_dir)["status"] == files.STOPPED
    assert status(run_dir)["reason"] == "stopped by the owner"
    assert files.checkpoint_step(files.latest_checkpoint(run_dir)) == step(run_dir)
    assert [run["handle"] for run in run_record.resumable(run_dir.parent)] == ["toy-1"]
