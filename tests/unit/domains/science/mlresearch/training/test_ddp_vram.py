"""
FEAT-17: the VRAM checks and the GPU lease of a fine-tuning run count EVERY GPU the run uses, not their sum or GPU 0:
the plan names its GPUs (lora_ddp.choose -> plan.devices, kept in plan.json), the engine's start check and the
supervisor's resume check want the plan's memory on each of them (gpu_memory.devices_shortfall), the worker sees only
them (ddp_launch.gpu_environment), and the lease names them so a turn whose model fits on another GPU lets the run go
on (chat_priority.yield_background). Mocked device lists: 1 GPU (the check of before), 2 GPUs, one of them full.
"""

from __future__ import annotations

import asyncio
import importlib
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import ddp_launch
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training.lease_keeper import LeaseKeeper
from engine.domains.science.mlresearch.training.supervisor import Probes, Supervisor
from engine.llm.residency import chat_priority, gpu_memory
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.gpu_memory import GpuDevice, devices_shortfall, parse_gpu_devices
from tests.support.script_folders import add_script_folders

add_script_folders("training")
ddp = importlib.import_module("lora_ddp")

MB = 1024 * 1024
ONE = [GpuDevice(0, 8192, 1192, 7000)]
TWO = [GpuDevice(0, 8192, 1192, 7000), GpuDevice(1, 8192, 1192, 7000)]
ONE_FULL = [GpuDevice(0, 8192, 1192, 7000), GpuDevice(1, 8192, 7692, 500)]


# --------------------------------------------------------------------------- #
# Each GPU on its own
# --------------------------------------------------------------------------- #

def test_nvidia_smi_rows_are_read_one_gpu_each():
    assert parse_gpu_devices("0, 8192, 1192, 7000\n1, 24576, 0, 24576\n") == [
        GpuDevice(0, 8192, 1192, 7000), GpuDevice(1, 24576, 0, 24576)]
    assert parse_gpu_devices("") == [] and parse_gpu_devices("0, [N/A], 1, 2") == []


def test_one_gpu_is_the_check_of_before():
    # before: estimated + chat room <= free x share, on the one GPU
    assert devices_shortfall(ONE, [0], 5000, 0.9) == []
    assert devices_shortfall(ONE, [0], 5000, 0.9, shared_mb=1300) == []          # 6300 = 7000 x 0.9
    assert devices_shortfall(ONE, [0], 5000, 0.9, shared_mb=1301)
    assert "GPU 0" in devices_shortfall(ONE, [0], 6400, 0.9)[0]


def test_two_gpus_need_the_plan_on_each_not_in_the_sum():
    assert devices_shortfall(TWO, [0, 1], 5000, 0.9) == []
    short = devices_shortfall(ONE_FULL, [0, 1], 5000, 0.9)                     # 7500 MB free in all, not on GPU 1
    assert len(short) == 1 and short[0].startswith("GPU 1")
    assert devices_shortfall(ONE_FULL, [0], 5000, 0.9) == []                   # a run on GPU 0 alone fits
    assert devices_shortfall(TWO, [0, 2], 5000, 0.9) == ["GPU 2 is not there"]


def test_the_chat_model_room_counts_what_the_run_leaves_on_every_gpu():
    # 2 x 6300 usable, the run takes 5000 on each: 2600 left in all (Ollama spreads a model over the GPUs)
    assert devices_shortfall(TWO, [0, 1], 5000, 0.9, shared_mb=2600) == []
    assert "chat model" in devices_shortfall(TWO, [0, 1], 5000, 0.9, shared_mb=2700)[0]
    # a run on GPU 0 only leaves GPU 1 whole to the chat model
    assert devices_shortfall(TWO, [0], 5000, 0.9, shared_mb=7600) == []


# --------------------------------------------------------------------------- #
# The plan names its GPUs and keeps them in plan.json
# --------------------------------------------------------------------------- #

def _plan(**extra):
    return SimpleNamespace(ok=True, device="cuda", estimated_mb=5000, backend="carlegid", batch_size=2, grad_accum=8,
                           notes=[], **extra)


def _hardware(*free):
    return SimpleNamespace(gpus=[SimpleNamespace(free_mb=value) for value in free])


def test_the_plan_names_its_gpus_only_on_a_computer_with_several():
    one = _plan()
    ddp.choose(one, _hardware(7600), 0)
    assert not hasattr(one, "devices")                                         # one GPU: nothing changes
    single = _plan()
    ddp.choose(single, _hardware(3000, 7600), 1)
    assert single.devices == [1] and not hasattr(single, "world_size")        # the GPU the plan was sized on
    full = _plan()
    ddp.choose(full, _hardware(7600, 500, 7600), 0)
    assert full.devices == [0, 2] and full.world_size == 2                     # the full one left out
    roomy = _plan()
    ddp.choose(roomy, _hardware(6000, 7600, 7000), 2)
    assert roomy.devices == [1, 2] and roomy.world_size == 2                  # the two with the most room
    small = _plan()
    ddp.choose(small, _hardware(3000, 7600), 0)
    assert small.devices == [1] and "fewer than two" in small.notes[-1]


def test_world_size_and_devices_reach_plan_json():
    """The plan is written with asdict: an attribute that is not a field (world_size before) was lost on the way,
    and the supervisor started one process with the accumulation divided by N."""
    train_lora = importlib.import_module("train_lora")
    plan = train_lora.Plan(ok=True, estimated_mb=5000, batch_size=2, grad_accum=8)
    ddp.choose(plan, _hardware(7600, 7600), 0)
    written = asdict(plan)
    assert written["world_size"] == 2 and written["devices"] == [0, 1] and written["grad_accum"] == 4
    assert asdict(train_lora.Plan(ok=True))["world_size"] == 1 and asdict(train_lora.Plan(ok=True))["devices"] == []


# --------------------------------------------------------------------------- #
# The launcher shows the worker only the run's GPUs
# --------------------------------------------------------------------------- #

def test_the_worker_sees_only_the_run_gpus(tmp_path):
    assert ddp_launch.gpu_environment([], 1, {}) == {"CUDA_DEVICE_ORDER": "PCI_BUS_ID"}            # one GPU
    assert ddp_launch.gpu_environment([0, 1], 2, {}) == {"CUDA_DEVICE_ORDER": "PCI_BUS_ID"}        # the first ones
    assert ddp_launch.gpu_environment([0, 2], 2, {})["CUDA_VISIBLE_DEVICES"] == "0,2"
    assert ddp_launch.gpu_environment([1], 1, {})["CUDA_VISIBLE_DEVICES"] == "1"
    assert ddp_launch.gpu_environment([1], 1, {"CUDA_VISIBLE_DEVICES": "2,3"})["CUDA_VISIBLE_DEVICES"] == "3"
    assert "CUDA_VISIBLE_DEVICES" not in ddp_launch.gpu_environment([4], 1, {"CUDA_VISIBLE_DEVICES": "2,3"})
    assert ddp_launch.gpu_environment([], 1, {"CUDA_DEVICE_ORDER": "FASTEST_FIRST"})["CUDA_DEVICE_ORDER"] == \
        "FASTEST_FIRST"                                                        # the owner's own order kept
    assert ddp_launch.physical([0, 1], {"CUDA_VISIBLE_DEVICES": "2,3"}) == [2, 3]
    assert ddp_launch.physical([0], {"CUDA_VISIBLE_DEVICES": "GPU-uuid"}) is None
    job = tmp_path / "plan.json"
    files.write_json(job, {"plan": {"world_size": 2}})                        # a plan written before devices
    assert ddp_launch.devices_of(job) == [0, 1]
    files.write_json(job, {"plan": {"world_size": 2, "devices": [1, 3]}})
    assert ddp_launch.devices_of(job) == [1, 3] and ddp_launch.devices_of(tmp_path / "none.json") == []


# --------------------------------------------------------------------------- #
# The engine's start check (ml_train / finetune_run start)
# --------------------------------------------------------------------------- #

def _refusal(monkeypatch, devices_found, args, summed_free=7000):
    from engine.domains.science.mlresearch.tools import train

    async def devices():
        return devices_found

    async def measured(context):
        return {"measured": True, "free_mb": summed_free, "total_mb": 8192, "used_mb": 0, "ollama_models": [],
                "ollama_vram_mb": 0}

    monkeypatch.setattr(gpu_memory, "query_gpu_devices", devices)
    monkeypatch.setattr(train, "measured_vram", measured)
    monkeypatch.setattr(train, "_settings", lambda context: SimpleNamespace(vram_usable_share=0.9))
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    return asyncio.run(train.MlTrainTool._vram_refusal(train.MlTrainTool.__new__(train.MlTrainTool), args, None))


def test_the_start_check_counts_every_gpu_of_the_run(monkeypatch):
    run = {"needed_mb": 6000, "per_gpu_mb": 5000, "chat_room_mb": 1000}
    assert _refusal(monkeypatch, ONE, {**run, "devices": []}) == ""           # one GPU: the summed check, fits
    assert _refusal(monkeypatch, ONE, {"needed_mb": 6400}).startswith("not started")
    assert _refusal(monkeypatch, TWO, {**run, "devices": [0, 1]}, summed_free=14000) == ""
    refused = _refusal(monkeypatch, ONE_FULL, {**run, "devices": [0, 1]}, summed_free=7500)
    assert refused.startswith("not started") and "GPU 1: 450 MB usable" in refused
    # the summed check alone would have let it start: 6000 <= 7500 x 0.9
    assert _refusal(monkeypatch, ONE_FULL, {**run, "devices": []}, summed_free=7500) == ""
    assert _refusal(monkeypatch, [], {**run, "devices": [0, 1]}) == ""         # no reading per GPU: the summed one


# --------------------------------------------------------------------------- #
# The supervisor's check before a start or a resume
# --------------------------------------------------------------------------- #

def _supervisor(tmp_path, plan, found, summed=None):
    run_dir = tmp_path / "run"
    run_dir.mkdir(exist_ok=True)
    launched = []
    run = Supervisor(run_dir, {"plan": plan, "limits": {}}, lambda checkpoint: launched.append(checkpoint) or
                     SimpleNamespace(pid=1), Probes(heat=lambda: None, vram_free_mb=lambda: summed,
                                                    vram_devices=lambda: found))
    return run, launched


def test_the_supervisor_waits_until_every_gpu_of_the_run_has_room(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    plan = {"device": "cuda", "estimated_mb": 5000, "world_size": 2, "devices": [0, 1]}
    run, launched = _supervisor(tmp_path, plan, ONE_FULL, summed=7500)
    run._idle(files.GO, "")
    assert launched == [] and "GPU 1" in files.read_json(run.run_dir / files.RUN)["reason"]
    run.probes.vram_devices = lambda: TWO
    run._idle(files.GO, "")
    assert launched == [None] and files.read_json(run.run_dir / files.RUN)["status"] == files.RUNNING


def test_one_gpu_keeps_the_summed_check(tmp_path):
    plan = {"device": "cuda", "estimated_mb": 5000}
    asked = []
    run, _ = _supervisor(tmp_path, plan, None, summed=4000)
    run.probes.vram_devices = lambda: asked.append(1) or ONE
    assert "5000 MB of free VRAM (4000 MB now)" in run._vram_wait() and asked == []   # nvidia-smi read once, as before


# --------------------------------------------------------------------------- #
# The lease names the run's GPUs; a turn whose model fits on another GPU lets the run go on
# --------------------------------------------------------------------------- #

def _engine(gpu, size_bytes=4 * 1024 * MB, loaded=None):
    async def loaded_models(max_age=None):
        return loaded or []

    async def get(name):
        return SimpleNamespace(size_bytes=size_bytes)

    return SimpleNamespace(ollama=SimpleNamespace(gpu=gpu, loaded_models=loaded_models),
                           models=SimpleNamespace(get=get), residency=SimpleNamespace(is_idle=lambda: True),
                           settings=SimpleNamespace(mlresearch=SimpleNamespace(training_yield_to_chat=True)))


def test_the_keeper_names_the_run_gpus_on_its_lease(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    gpu = GpuCoordinator()
    keeper = LeaseKeeper(_engine(gpu), tmp_path, lambda: True, only_when_away=False)
    lease = SimpleNamespace(requested=False, holding=lambda value: None, devices=None)
    keeper.tick(lease, gpu)
    assert lease.devices is None                                               # no plan yet: every GPU
    files.write_json(tmp_path / files.PLAN, {"plan": {"world_size": 2, "devices": [0, 2]}})
    keeper.tick(lease, gpu)
    assert lease.devices == frozenset({0, 2})
    one = tmp_path / "one"
    one.mkdir()
    files.write_json(one / files.PLAN, {"plan": {"world_size": 1, "devices": []}})
    single = SimpleNamespace(requested=False, holding=lambda value: None, devices=None)
    LeaseKeeper(_engine(gpu), one, lambda: True, only_when_away=False).tick(single, gpu)
    assert single.devices is None                                              # one GPU: as before


@pytest.mark.parametrize("devices, found, asked", [
    (None, TWO, True),                                 # GPUs not named (one GPU): as before
    (frozenset({0}), ONE, True),                       # the only GPU is the run's
    (frozenset({0}), TWO, False),                      # GPU 1 is free: the model loads there, the run goes on
    (frozenset({0, 1}), TWO, True),                    # every GPU is the run's
    (frozenset({0}), ONE_FULL, True),                  # GPU 1 has no room for the model
])
def test_a_turn_pauses_the_run_only_when_no_other_gpu_takes_its_model(monkeypatch, devices, found, asked):
    async def probe():
        return found

    monkeypatch.setattr(gpu_memory, "query_gpu_devices", probe)

    async def scenario():
        gpu = GpuCoordinator()
        async with gpu.preemptible("run", wait_s=1) as lease:
            lease.devices = devices
            assert await chat_priority.yield_background(_engine(gpu), "qwen3:8b") is asked
            assert lease.requested is asked

    asyncio.run(scenario())


def test_a_split_model_still_pauses_the_run(monkeypatch):
    async def probe():
        return TWO

    monkeypatch.setattr(gpu_memory, "query_gpu_devices", probe)

    async def scenario():
        gpu = GpuCoordinator()
        async with gpu.preemptible("run", wait_s=1) as lease:
            lease.devices = frozenset({0})
            split = [{"name": "qwen3:8b", "size": 100, "size_vram": 50}]
            assert await chat_priority.yield_background(_engine(gpu, loaded=split), "qwen3:8b") is True

    asyncio.run(scenario())
