"""
PC-5.2: the training core (engine/llm/training): the launcher's command for one process, one computer and one node
of several computers; torchrun's variables; the collective backend per system; the job's layout read back (and an
unusable one ignored); the Devices choice the page offers (each mode with its reason), the machine list checked
(an address and a port, never a user, a password, a URL or a path), the layout a mode gives; and nothing of it at the
engine's start (no torch, no import of the package by the app).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.llm.training import devices, launcher

ROOT = Path(__file__).resolve().parents[4]


def test_the_command_for_one_process_one_computer_and_one_node_of_several():
    assert launcher.command("py", "t.py", "p.json", 1) == ["py", "t.py", "--worker", "p.json"]
    assert launcher.command("py", "t.py", "p.json", 1, None, launcher.Layout(strategy="fsdp")) == \
        ["py", "t.py", "--worker", "p.json"]                                   # a one-computer layout: the world
    assert launcher.command("py", "t.py", "p.json", 2, None, launcher.Layout(strategy="fsdp", nproc_per_node=2)) == \
        ["py", "-m", "torch.distributed.run", "--standalone", "--nproc_per_node=2", "t.py", "--worker", "p.json"]
    node = launcher.Layout(nodes=2, node_rank=1, master_addr="10.0.0.5", master_port=29511, nproc_per_node=1)
    assert launcher.command("py", "t.py", "p.json", 1, "ck", node) == [
        "py", "-m", "torch.distributed.run", "--nnodes=2", "--node_rank=1", "--master_addr=10.0.0.5",
        "--master_port=29511", "--nproc_per_node=1", "t.py", "--worker", "p.json", "--from-checkpoint", "ck"]
    assert node.world == 2 and node.several_computers


def test_torchrun_variables_and_the_backend_per_system():
    assert launcher.rank_environment(1, 2, "127.0.0.1", 40001) == {
        "MASTER_ADDR": "127.0.0.1", "MASTER_PORT": "40001", "RANK": "1", "WORLD_SIZE": "2", "LOCAL_RANK": "1",
        "LOCAL_WORLD_SIZE": "2"}
    assert launcher.rank_environment(3, 4, "h", 1, local_rank=1, local_world_size=2)["LOCAL_RANK"] == "1"
    assert launcher.backend_for("cuda", "Linux") == "nccl"
    assert launcher.backend_for("cuda", "Windows") == "gloo"                # no NCCL on Windows
    assert launcher.backend_for("cpu", "Linux") == "gloo" and launcher.backend_for("mps", "Darwin") == ""
    assert launcher.platform_environment("Windows") == {"USE_LIBUV": "0"}
    assert launcher.platform_environment("Linux") == {}


def test_the_layout_of_a_job_and_the_group(tmp_path):
    assert launcher.layout_of({}) is None and launcher.layout_of({"distributed": "x"}) is None
    assert launcher.layout_of({"distributed": {"strategy": "fsdp", "nproc_per_node": 2}}).strategy == "fsdp"
    for bad in ({"strategy": "zero3"}, {"nodes": 2, "node_rank": 2, "master_addr": "a", "master_port": 1},
                {"nodes": 2, "master_port": 29500}, {"nodes": "two"}, {"backend": "mpi"}):
        assert launcher.layout_of({"distributed": bad}) is None, bad
    job = tmp_path / "plan.json"
    job.write_text(json.dumps({"plan": {"world_size": 1}}))
    assert launcher.local_world(job) == 1 and not launcher.grouped(job)
    job.write_text(json.dumps({"plan": {"world_size": 4}, "distributed": {
        "nodes": 2, "node_rank": 0, "master_addr": "a", "master_port": 29500, "nproc_per_node": 2}}))
    assert launcher.local_world(job) == 2 and launcher.grouped(job)
    job.write_text(json.dumps({"plan": {"world_size": 2}, "distributed": {
        "nodes": 2, "node_rank": 1, "master_addr": "a", "master_port": 29500, "nproc_per_node": 1}}))
    assert launcher.local_world(job) == 1 and launcher.grouped(job)           # one process here, still a group
    job.write_text("not json")
    assert launcher.world_of(job) == 1 and launcher.devices_of(job) == [] and launcher.layout_from(job) is None


def _ml(**values):
    return SimpleNamespace(**{"training_gpus": 1, "training_strategy": "auto", "training_machines": [],
                              "training_this_machine": 0, **values})


ONE = [{"index": 0, "name": "RTX 4060", "total_mb": 8188}]


def test_what_the_page_offers_with_one_gpu_two_gpus_and_none():
    offered = devices.offer(ONE, _ml(), "Linux")
    modes = {mode["id"]: mode for mode in offered["modes"]}
    assert offered["default"] == "this_gpu" and modes["this_gpu"]["available"]
    assert modes["all_gpus"] == {"id": "all_gpus", "available": False, "reason": "one_gpu"}
    assert modes["machines"]["reason"] == "no_machines" and offered["strategy"] == "auto"
    two = devices.offer(ONE * 2, _ml(training_gpus=0, training_strategy="fsdp"), "Linux")
    assert two["default"] == "all_gpus" and two["strategy"] == "fsdp" and two["modes"][1]["available"]
    assert devices.offer(ONE * 2, _ml(), "Linux")["default"] == "this_gpu"    # training_gpus 1: one GPU as before
    none = devices.offer([], _ml(), "Linux")
    assert none["modes"][0] == {"id": "this_gpu", "available": True, "reason": "no_gpu"}
    assert none["modes"][1]["reason"] == "no_gpu" and none["backend"] == "gloo"


def test_the_machine_list_is_checked_and_holds_no_secret():
    machines, problems = devices.machines_of([{"address": "192.168.1.20", "port": 29500}, "pc-2.lan:29600", "pc3",
                                              {"address": "https://x", "port": 1}, {"address": "u:p@host"},
                                              {"address": "h", "port": 80}, {"address": "h", "password": "x"}, 7])
    assert machines == [devices.Machine("192.168.1.20", 29500), devices.Machine("pc-2.lan", 29600),
                        devices.Machine("pc3", 29500)]
    assert len(problems) == 5 and "password left out" in problems[3]
    assert devices.machines_of([{"address": "::1"}])[0] == [devices.Machine("::1", 29500)]
    listed = [{"address": "10.0.0.1"}, {"address": "10.0.0.2"}]
    ready = devices.offer(ONE, _ml(training_machines=listed, training_this_machine=1), "Windows")
    assert ready["modes"][2] == {"id": "machines", "available": True, "reason": ""}
    assert [(m["main"], m["this"]) for m in ready["machines"]] == [(True, False), (False, True)]
    assert devices.offer(ONE, _ml(training_machines=listed[:1]))["modes"][2]["reason"] == "one_machine"
    assert devices.offer(ONE, _ml(training_machines=listed, training_this_machine=5))["modes"][2]["reason"] == \
        "this_machine_unknown"
    assert devices.offer(ONE, _ml(training_machines=[*listed, {"address": "a b"}]))["modes"][2]["reason"] == \
        "machine_refused"
    assert "training_machines" in devices.several_refusal(_ml()) and devices.several_refusal(
        _ml(training_machines=listed)) == ""


def test_the_layout_each_mode_gives():
    listed = [{"address": "10.0.0.1", "port": 29501}, {"address": "10.0.0.2"}]
    node = devices.layout_for("machines", "fsdp", _ml(training_machines=listed, training_this_machine=1), 2)
    assert node == launcher.Layout(strategy="ddp", nodes=2, node_rank=1, master_addr="10.0.0.1", master_port=29501,
                                   nproc_per_node=2, backend="gloo")          # several computers: DDP over gloo
    assert devices.layout_for("all_gpus", "fsdp", _ml(), 2) == launcher.Layout(strategy="fsdp", nproc_per_node=2)
    assert devices.layout_for("all_gpus", "ddp", _ml(), 2) is None            # FEAT-17's job, no block
    assert devices.layout_for("this_gpu", "fsdp", _ml(), 1) is None
    assert devices.mode_of(" ALL_GPUS ") == "all_gpus" and devices.mode_of("cluster") == ""


def test_parse_gpus_of_nvidia_smi():
    assert devices.parse_gpus("0, NVIDIA GeForce RTX 4060 Laptop GPU, 8188\n1, NVIDIA GB10, [N/A]\nbad\n") == [
        {"index": 0, "name": "NVIDIA GeForce RTX 4060 Laptop GPU", "total_mb": 8188},
        {"index": 1, "name": "NVIDIA GB10", "total_mb": 0}]


@pytest.mark.parametrize("module", ["engine.llm.training.launcher", "engine.llm.training.devices"])
def test_the_core_imports_no_torch(module):
    probe = f"import sys, {module}; print('torch' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.strip() == "False", done.stderr[-800:]
