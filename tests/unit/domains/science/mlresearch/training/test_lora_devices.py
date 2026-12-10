"""
PC-5.2 in the planner and the worker's helpers (scripts/training/lora_ddp.py): the Devices choice turned into the
plan (FSDP only for LoRA on a 16-bit base, otherwise DDP with the reason; several computers: this computer's GPUs,
the world of every process, the accumulation divided by it, a plain refusal without the machine list), the job's
"distributed" block only when it is not the run of before, the trainer's arguments for DDP / FSDP / several
computers (the DDP ones of FEAT-17 unchanged), the run record's Devices choice, and `train_lora.py --join` refusing
what cannot run on the other computer.
"""

from __future__ import annotations

import argparse
import importlib
import json
from types import SimpleNamespace

from tests.support.script_folders import add_script_folders

add_script_folders("training")
ddp = importlib.import_module("lora_ddp")
lora_fit = importlib.import_module("lora_fit")


def _plan(**extra):
    values = {"ok": True, "reason": "", "device": "cuda", "estimated_mb": 5000, "backend": "carlegid", "batch_size": 2,
              "grad_accum": 8, "method": "lora", "compile": False, "world_size": 1, "devices": [], "notes": []}
    return SimpleNamespace(**{**values, **extra})


def _hardware(*free):
    return SimpleNamespace(gpus=[SimpleNamespace(free_mb=value) for value in free])


def _options(**extra):
    return SimpleNamespace(**{"gpus": 1, "strategy": "auto", "machines": [], "this_machine": 0, "devices": "", **extra})


MACHINES = [{"address": "192.168.1.20", "port": 29500}, {"address": "192.168.1.21"}]


def test_no_choice_is_the_plan_of_before():
    plan = _plan()
    ddp.arrange(plan, _hardware(7600, 7600), _options(), {})
    assert plan.world_size == 1 and plan.devices == [0] and not hasattr(plan, "distributed")
    assert ddp.job_fields(plan) == {}
    plan = _plan()
    ddp.arrange(plan, _hardware(7600, 7600), _options(gpus=0), {})              # the setting, as FEAT-17
    assert plan.world_size == 2 and plan.grad_accum == 4 and ddp.job_fields(plan) == {}


def test_all_gpus_with_fsdp_and_when_it_keeps_ddp():
    plan = _plan()
    ddp.arrange(plan, _hardware(7600, 7600), _options(devices="all_gpus", strategy="fsdp"), {})
    assert plan.world_size == 2 and plan.distributed["strategy"] == "fsdp" and plan.distributed["nproc_per_node"] == 2
    assert "2 GPUs sharded (FSDP)" in plan.notes[-1] and ddp.job_fields(plan)["distributed"]["strategy"] == "fsdp"
    for extra, hyper, why in (({"method": "qlora"}, {}, "qlora keeps DDP"), ({}, {"lora_init": "pissa"}, "pissa"),
                              ({}, {"objective": "dpo"}, "dpo objective"), ({"backend": "unsloth"}, {}, "one GPU"),
                              ({"backend": "carlegid_triton"}, {}, "kernels")):
        plan = _plan(**extra)
        ddp.arrange(plan, _hardware(7600, 7600), _options(devices="all_gpus", strategy="fsdp"), hyper)
        assert not hasattr(plan, "distributed") and why in plan.notes[-1], (extra, hyper, plan.notes)
    plan = _plan()
    ddp.arrange(plan, _hardware(7600), _options(devices="all_gpus", strategy="fsdp"), {})
    assert plan.world_size == 1 and not hasattr(plan, "distributed")             # one GPU: nothing to shard over
    plan = _plan()
    ddp.arrange(plan, _hardware(7600, 7600), _options(devices="this_gpu", gpus=0), {})
    assert plan.world_size == 1                                                  # the page's choice wins


def test_several_computers_plan_one_node_of_the_world():
    plan = _plan()
    ddp.arrange(plan, _hardware(7600), _options(devices="machines", machines=MACHINES), {})
    assert plan.ok and plan.world_size == 2 and plan.devices == [0] and plan.grad_accum == 4
    assert plan.distributed == {"strategy": "ddp", "nodes": 2, "node_rank": 0, "master_addr": "192.168.1.20",
                                "master_port": 29500, "nproc_per_node": 1, "backend": "gloo"}
    assert "2 computers, 2 processes" in plan.notes[-1] and "192.168.1.20:29500" in plan.notes[-1]
    two = _plan()
    ddp.arrange(two, _hardware(7600, 7600), _options(devices="machines", machines=MACHINES, this_machine=1),
                {"gradient_accumulation": 8})
    assert two.world_size == 4 and two.distributed["nproc_per_node"] == 2 and two.grad_accum == 8   # the owner's
    cpu = _plan(device="cpu")
    ddp.arrange(cpu, _hardware(), _options(devices="machines", machines=MACHINES), {})
    assert cpu.world_size == 2 and cpu.devices == [] and cpu.distributed["nproc_per_node"] == 1
    refused = _plan()
    ddp.arrange(refused, _hardware(7600), _options(devices="machines"), {})
    assert not refused.ok and refused.reason.startswith("several computers: no computers listed")
    unsloth = _plan(backend="unsloth")
    ddp.arrange(unsloth, _hardware(7600), _options(devices="machines", machines=MACHINES), {})
    assert not unsloth.ok and "unsloth" in unsloth.reason


def test_the_trainer_arguments_of_each_layout(monkeypatch):
    assert ddp.trainer_arguments({"device": "cuda"}, {}, False) == {}
    before = {"ddp_find_unused_parameters": False, "gradient_checkpointing_kwargs": {"use_reentrant": False}}
    monkeypatch.setattr(ddp.os, "name", "posix")
    assert ddp.trainer_arguments({"device": "cuda"}, {}, True) == before                     # FEAT-17's DDP
    assert ddp.trainer_arguments({"device": "cpu"}, {}, True) == {**before, "ddp_backend": "gloo"}
    node = {"distributed": {"nodes": 2, "master_addr": "a", "master_port": 29500, "backend": "gloo"}}
    assert ddp.trainer_arguments({"device": "cuda"}, node, True)["ddp_backend"] == "gloo"
    monkeypatch.setattr(ddp, "_transformers_major", lambda: 5)
    sharded = ddp.trainer_arguments({"device": "cuda"}, {"distributed": {"strategy": "fsdp", "nproc_per_node": 2}},
                                    True)
    assert sharded["fsdp"] is True and sharded["fsdp_config"]["state_dict_type"] == "FULL_STATE_DICT"
    assert ddp.fsdp_options(4)["fsdp"] == "full_shard auto_wrap"
    assert ddp.fsdp_options(4)["fsdp_config"]["use_orig_params"] is True
    monkeypatch.setattr(ddp.os, "name", "nt")
    assert ddp.trainer_arguments({"device": "cuda"}, {}, True)["ddp_backend"] == "gloo"    # Windows: no NCCL


def test_the_run_record_keeps_the_devices_choice():
    plan = {"world_size": 1}
    assert lora_fit._devices({"plan": plan}) == {}
    assert lora_fit._devices({"plan": {"world_size": 2}}) == {"devices": "all_gpus"}
    assert lora_fit._devices({"plan": {"world_size": 2}, "distributed": {"strategy": "fsdp"}}) == {
        "devices": "all_gpus", "strategy": "fsdp"}
    assert lora_fit._devices({"plan": {"world_size": 2}, "distributed": {"nodes": 2}}) == {"devices": "machines"}


def _join_args(tmp_path, **extra):
    values = {"join": str(tmp_path / "plan.json"), "node_rank": None, "base_model": "", "data": "", "out": "",
              "python": ""}
    return argparse.Namespace(**{**values, **extra})


def test_join_refuses_what_cannot_run_on_the_other_computer(tmp_path, capsys):
    settings = SimpleNamespace(mlresearch=SimpleNamespace(training_this_machine=0))
    no_python = lambda python: SimpleNamespace(python=None)                       # noqa: E731
    job = {"plan": {"world_size": 2}, "base_model": "/nowhere/base", "data_dir": "/nowhere/data", "out_dir": "/x/run"}
    (tmp_path / "plan.json").write_text(json.dumps(job))
    assert ddp.join(_join_args(tmp_path), settings, no_python) == 2
    assert "not the plan of a run over several computers" in capsys.readouterr().err
    job["distributed"] = {"nodes": 2, "node_rank": 0, "master_addr": "10.0.0.1", "master_port": 29500}
    (tmp_path / "plan.json").write_text(json.dumps(job))
    assert ddp.join(_join_args(tmp_path), settings, no_python) == 2
    assert "the first computer (0) starts the run itself" in capsys.readouterr().err
    assert ddp.join(_join_args(tmp_path, node_rank=1), settings, no_python) == 2
    assert "the same base model folder" in capsys.readouterr().err
    base, data = tmp_path / "base", tmp_path / "data"
    base.mkdir(), data.mkdir()
    (base / "config.json").write_text("{}")
    (data / "train.jsonl").write_text("{}\n")
    arguments = _join_args(tmp_path, node_rank=1, base_model=str(base), data=str(data), out=str(tmp_path / "n1"))
    assert ddp.join(arguments, settings, no_python) == 2
    assert "no training Python" in capsys.readouterr().err
    assert not (tmp_path / "n1" / "plan.json").exists()                          # nothing written for a refusal


def test_the_command_line_takes_the_devices_options():
    train_lora = importlib.import_module("train_lora")
    parsed = train_lora.build_parser().parse_args(["--devices", "all_gpus", "--strategy", "fsdp"])
    assert parsed.devices == "all_gpus" and parsed.strategy == "fsdp" and parsed.join is None
    assert train_lora.build_parser().parse_args([]).devices is None
