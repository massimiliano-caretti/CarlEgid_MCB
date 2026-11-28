"""
The pieces of a fine-tuning run's safety, one at a time: the worker's StepGuard (control, duty cycle, signal, a
supervisor gone, checkpoints kept), the thermal guard (the chips' declared limits and the heat ladder; duty / pause /
stop with hysteresis), the run records (D113 / D114 defaults, dataset version, hardware fingerprint,
reproducibility, interrupted runs offered once) and the backup classification of data/training. Fakes only.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record, thermal_guard
from engine.domains.science.mlresearch.training.step_guard import Limits, StepGuard
from engine.domains.science.mlresearch.training.thermal_guard import (COMFORT, DISCOMFORT, EMERGENCY, FEAR, WORRY,
                                                                      HeatReading, ThermalPolicy)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


# --------------------------------------------------------------------------- #
# StepGuard
# --------------------------------------------------------------------------- #

def test_the_duty_cycle_rests_in_proportion_to_the_step(tmp_path):
    clock, slept = Clock(), []
    guard = StepGuard(tmp_path, Limits(), clock=clock, sleep=slept.append)
    files.write_json(tmp_path / files.CONTROL, {"state": files.GO, "duty_rest": 1.5})
    clock.now = 2.0
    assert guard.step(1, tokens=100, loss=0.5).go
    assert slept == [3.0]                                    # 1.5 x the 2 s step
    progress = files.read_json(tmp_path / files.PROGRESS)
    assert progress["step"] == 1 and progress["tokens"] == 100 and progress["loss"] == 0.5


def test_control_pause_and_stop_and_a_signal_and_a_gone_supervisor(tmp_path):
    parent = [10]
    guard = StepGuard(tmp_path, Limits(), parent_pid=10, getppid=lambda: parent[0], sleep=lambda s: None)
    files.write_json(tmp_path / files.CONTROL, {"state": files.PAUSE, "reason": "a chat turn needs the VRAM"})
    assert guard.step(1).action == files.PAUSE
    files.write_json(tmp_path / files.CONTROL, {"state": files.STOP, "reason": "heat at fear"})
    decision = guard.step(2)
    assert decision.action == files.STOP and guard.record_exit(decision) == files.EXIT_STOPPED
    files.write_json(tmp_path / files.CONTROL, {"state": files.GO})
    assert guard.step(3).go
    parent[0] = 1                                            # re-parented: the supervisor died
    assert guard.step(4).reason == "the supervisor of the run stopped"
    parent[0] = 10
    guard.request("CarlEgid stops: checkpoint and pause")
    decision = guard.step(5)
    assert decision.action == files.PAUSE and guard.record_exit(decision) == files.EXIT_PAUSED
    assert files.read_json(tmp_path / files.PROGRESS)["exit"]["reason"] == "CarlEgid stops: checkpoint and pause"


def test_only_the_last_checkpoints_of_the_running_job_are_kept(tmp_path):
    owner_file = tmp_path / "notes.txt"
    owner_file.write_text("mine")
    for number in (3, 6, 9, 12):
        (tmp_path / files.CHECKPOINTS / f"checkpoint-{number}").mkdir(parents=True)
    (tmp_path / files.CHECKPOINTS / "keep-me").mkdir()     # not a checkpoint of the job: never touched
    files.write_json(tmp_path / files.PROGRESS, {"step": 12, "tokens": 5, "train_wall_s": 9.0})
    guard = StepGuard(tmp_path, Limits(keep_checkpoints=2, disk_margin_mb=0), free_mb=lambda path: 1e9)
    assert guard.checkpoint_saved().go
    assert [path.name for path in files.checkpoints(tmp_path)] == ["checkpoint-9", "checkpoint-12"]
    assert (tmp_path / files.CHECKPOINTS / "keep-me").is_dir() and owner_file.read_text() == "mine"
    saved = files.read_json(tmp_path / files.CHECKPOINTS / "checkpoint-12" / files.PROGRESS)
    assert saved["step"] == 12                               # the progress travels with its checkpoint
    resumed = StepGuard(tmp_path, Limits(), resume_from=tmp_path / files.CHECKPOINTS / "checkpoint-12")
    assert resumed.wall_before == 9.0 and resumed.tokens == 5


# --------------------------------------------------------------------------- #
# Thermal guard
# --------------------------------------------------------------------------- #

def heat(level: int, leaving: int | None = None) -> HeatReading:
    return HeatReading(level, level if leaving is None else leaving, "CPU (coretemp) 97 °C, 3 °C from its limit")


def test_the_policy_follows_the_owners_thermal_decision():
    policy = ThermalPolicy(duty_rest=0.8)
    assert policy.decide(None) == (files.GO, 0.0, "")                       # no sensor here
    assert policy.decide(heat(COMFORT)) == (files.GO, 0.0, "")
    state, rest, reason = policy.decide(heat(DISCOMFORT))
    assert (state, rest) == (files.GO, 0.8) and reason == "heat at discomfort: duty cycle"
    assert policy.decide(heat(WORRY))[0] == files.PAUSE
    # cooled below worry, but not with the exit margin yet: still paused
    assert policy.decide(heat(DISCOMFORT, leaving=WORRY))[0] == files.PAUSE
    assert policy.decide(heat(DISCOMFORT, leaving=DISCOMFORT))[0] == files.GO
    assert policy.decide(heat(FEAR))[0] == files.PAUSE             # one hot sample: a pause, not a stop
    state, _, reason = policy.decide(heat(EMERGENCY))
    assert state == files.STOP and reason.startswith("heat at emergency")


def test_the_reading_grades_the_chips_against_their_declared_limits(monkeypatch):
    from engine.core.platform import sensors

    hwmon = [{"chip": "coretemp", "kind": "CPU", "label": "Package id 0", "value": 70.0, "max": 100.0, "crit": 105.0,
              "alarm": None},
             {"chip": "coretemp", "kind": "CPU", "label": "Core 0", "value": 65.0, "max": 100.0, "crit": 105.0,
              "alarm": None}]

    async def nvidia():
        return [{"index": "0", "name": "RTX", "temp": 84.0, "power": 95.5},
                {"index": "1", "name": "RTX", "temp": None, "power": None}]

    async def limits():
        return {"0": {"slowdown": 87.0, "shutdown": 101.0}}

    async def slowdown():
        return {}

    counts = iter([10, 10, 11])
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(sensors, "hwmon_sensors", lambda: hwmon)
    monkeypatch.setattr(sensors, "cpu_throttle_count", lambda: next(counts))
    monkeypatch.setattr(sensors, "nvidia_readings", nvidia)
    monkeypatch.setattr(sensors, "nvidia_limits", limits)
    monkeypatch.setattr(sensors, "nvidia_thermal_slowdown", slowdown)
    state = thermal_guard.new_state()
    reading = asyncio.run(thermal_guard.read_heat(state))
    assert reading.level == WORRY and reading.cause == "GPU 0 (RTX) 84 °C, 3 °C from its limit (87 °C)"
    assert reading.leaving_level == FEAR                     # the exit margin: 3 °C more
    assert reading.temperatures == {"CPU": 70.0, "GPU": 84.0} and reading.power_w == 95.5
    assert ThermalPolicy().decide(reading)[0] == files.PAUSE
    assert asyncio.run(thermal_guard.read_heat(state)).level == WORRY          # the counter did not grow
    third = asyncio.run(thermal_guard.read_heat(state))                        # it grew: the CPU throttles itself
    assert third.level == FEAR and "throttling itself" in third.cause


def test_a_chip_without_a_limit_is_never_graded():
    channel = thermal_guard.HeatChannel("Other (acpitz) temp1", "Other", 99.0, None)
    assert thermal_guard.heat_level([channel]) == (COMFORT, "")
    hot = thermal_guard.HeatChannel("CPU (k10temp) Tctl", "CPU", 99.0, 95.0)
    assert thermal_guard.heat_level([channel, hot])[0] == EMERGENCY


# --------------------------------------------------------------------------- #
# Run records
# --------------------------------------------------------------------------- #

def test_the_limits_are_the_owners_decisions_by_default(services):
    limits = run_record.limits_of(services.settings, disk_need_mb=1234)
    assert limits["max_wall_s"] == 3 * 3600 and limits["max_energy_wh"] == 500        # D113: 3 h, 0.5 kWh
    assert limits["keep_checkpoints"] == 2 and limits["disk_margin_mb"] == 10 * 1024    # D114: K = 2, 10 GB
    assert limits["disk_need_mb"] == 1234 and limits["thermal_guard"] is True
    ml = services.settings.mlresearch
    assert ml.training_only_when_away is True and ml.training_yield_to_chat is True
    assert run_record.training_root(services.settings) == Path(services.settings.paths.data_dir) / "training"


def test_the_disk_refusal_says_what_is_missing(tmp_path):
    assert run_record.disk_refusal(tmp_path, 5000, 10240, free_mb=lambda path: 20000) == ""
    refusal = run_record.disk_refusal(tmp_path, 15000, 10240, free_mb=lambda path: 20000)
    assert "19.5 GB free" in refusal and "10 GB margin" in refusal


def test_every_run_records_seed_versions_plan_dataset_and_hardware(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "train.jsonl").write_text('{"messages": []}\n')
    (data / "validation.jsonl").write_text('{"messages": [1]}\n')
    calls = []

    def report(python, project, script, seeds):
        calls.append((python, seeds))
        return {"python": python, "packages": {"torch": "2.11.0"}, "git": {"commit": "abc"}, "seeds": seeds}

    hardware = {"backend": "cuda", "vendor": "nvidia", "ram_mb": 64000, "os": "Linux",
                "gpus": [{"name": "RTX", "total_mb": 8192, "compute_capability": 8.6, "driver": "580", "free_mb": 7000}]}
    job = {"plan": {"method": "qlora"}, "seed": 11, "data_dir": str(data), "base_model": "/m", "project": str(tmp_path)}
    record = run_record.write_reproducibility(tmp_path, "/env/python", job, hardware, report=report)
    assert calls == [("/env/python", [11])] and record["seed"] == 11 and record["plan"] == {"method": "qlora"}
    assert record["packages"] == {"torch": "2.11.0"} and record["dataset"]["version"]
    assert set(record["dataset"]["files"]) == {"train.jsonl", "validation.jsonl"}
    assert json.loads((tmp_path / files.REPRODUCIBILITY).read_text())["hardware_fingerprint"] == \
        record["hardware_fingerprint"]
    moved = {**hardware, "gpus": [{**hardware["gpus"][0], "free_mb": 100}]}           # free memory changes nothing
    assert run_record.hardware_fingerprint(moved) == record["hardware_fingerprint"]
    assert run_record.hardware_fingerprint({**hardware, "backend": "hip"}) != record["hardware_fingerprint"]
    (data / "train.jsonl").write_text('{"messages": [2]}\n')
    assert run_record.dataset_version(data)["version"] != record["dataset"]["version"]


def test_an_interrupted_run_is_offered_once_and_never_restarted(services, tmp_path):
    root = run_record.runs_root(services.settings)
    run_dir = root / "toy-1"
    (run_dir / files.CHECKPOINTS / "checkpoint-6").mkdir(parents=True)
    files.write_json(run_dir / files.RUN, {"status": files.RUNNING, "supervisor_pid": 2 ** 22 + 12345})
    files.write_json(run_dir / files.HOST, {"pid": 2 ** 22 + 12345, "user_id": None, "conversation_id": None})
    sent = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(notify=lambda *args: sent.append(args)))
    asyncio.run(run_record.offer_resumable(services))
    asyncio.run(run_record.offer_resumable(services))
    assert len(sent) == 1 and "toy-1" in str(sent[0][1]) and "handle=toy-1" in str(sent[0][2])
    record = files.read_json(run_dir / files.RUN)
    assert record["status"] == files.RESUMABLE and record["last_checkpoint"] == "checkpoint-6"
    assert not (run_dir / files.CONTROL).exists() and not (run_dir / files.LEASE).exists()   # nothing started


# --------------------------------------------------------------------------- #
# Backups (D114)
# --------------------------------------------------------------------------- #

def test_training_is_backed_up_without_checkpoints_merged_models_or_gguf(tmp_path):
    from engine.maintenance import backup_manifest as rules
    from engine.maintenance.backup_manager import _files

    store = rules.BY_NAME["training"]
    assert store.policy == rules.INCLUDE
    run = tmp_path / "training" / "lora" / "toy-1"
    for relative in ("plan.json", "run.json", "metrics/run_metrics.json", "adapter/adapter_model.safetensors",
                     "checkpoints/checkpoint-6/state.json", "merged/model.safetensors", "gguf/model.gguf",
                     "adapter/adapter.gguf"):
        (run / relative).parent.mkdir(parents=True, exist_ok=True)
        (run / relative).write_text("x")
    (tmp_path / "training" / "trajectories").mkdir()
    (tmp_path / "training" / "trajectories" / "train.jsonl").write_text("{}")
    archived = sorted(_files(tmp_path / "training", store))
    assert archived == ["lora/toy-1/adapter/adapter_model.safetensors", "lora/toy-1/metrics/run_metrics.json",
                        "lora/toy-1/plan.json", "lora/toy-1/run.json", "trajectories/train.jsonl"]


@pytest.mark.parametrize("name", ["checkpoints", "merged", "gguf"])
def test_regenerable_training_folders_are_left_out(name):
    from engine.maintenance import backup_manifest as rules

    assert name in rules.BY_NAME["training"].skip_any


# --------------------------------------------------------------------------- #
# Measures (a fake torch)
# --------------------------------------------------------------------------- #

def test_the_meter_reads_both_vram_figures_and_the_runtime_versions():
    from engine.domains.science.mlresearch.training.run_meter import EnergyMeter, RunMeter

    mb = 1024 * 1024
    torch = SimpleNamespace(cuda=SimpleNamespace(max_memory_allocated=lambda: 3000 * mb,
                                                 mem_get_info=lambda: (2000 * mb, 8000 * mb)),
                            version=SimpleNamespace(cuda="13.0", hip=None),
                            backends=SimpleNamespace(cudnn=SimpleNamespace(version=lambda: 91000)))
    clock = Clock()
    meter = RunMeter(torch, "cuda", clock=clock, rss=lambda: 900.0)
    meter.step(500)
    clock.now = 2.0
    meter.step(300)
    summary = meter.summary()
    assert summary["tokens_trained"] == 800 and summary["tokens_per_s"] == 400.0 and summary["steps"] == 2
    assert summary["peak_vram_allocated_mb"] == 3000.0 and summary["peak_device_used_mb"] == 6000.0
    assert summary["peak_rss_mb"] == 900.0
    assert summary["versions"]["cuda"] == "13.0" and summary["versions"]["cudnn"] == "91000"
    energy = EnergyMeter()
    energy.sample(0.0, 100.0)
    energy.sample(36.0, 100.0)                               # 100 W for 36 s = 1 Wh
    energy.gap()
    energy.sample(100.0, 300.0)                              # after a pause: a new integration
    assert energy.summary()["energy_wh"] == pytest.approx(1.0) and energy.summary()["power_peak_w"] == 300.0
