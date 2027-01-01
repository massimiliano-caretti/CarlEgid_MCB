"""
Portable detection of scripts/training/train_lora.py (lora_probe.py in the training Python, lora_hardware.py) with a
FAKE torch for each backend (CUDA, ROCm, Intel XPU, Apple MPS, CPU): every field, nvidia-smi only as an extra, and the
plan on each backend (device, dtype, 4-bit wherever bitsandbytes has a backend, the disk estimate). Nothing imports
the real torch, nothing touches a GPU.
"""

from __future__ import annotations

import importlib
import json
import sys
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
probe = importlib.import_module("lora_probe")
hardware = importlib.import_module("lora_hardware")
trainer = importlib.import_module("train_lora")

GB = 1024 ** 3


def fake_torch(backend: str):
    """A torch stand-in exposing only what the probe reads."""
    cuda_like = backend in ("cuda", "hip")
    props = SimpleNamespace(name={"cuda": "NVIDIA RTX 3070 Laptop", "hip": "AMD Radeon RX 7900"}.get(backend, "Arc A770"),
                            major=8, minor=6, total_memory=16 * GB)
    return SimpleNamespace(
        __version__="2.11.0",
        version=SimpleNamespace(hip="6.4" if backend == "hip" else None, cuda="13.0" if backend == "cuda" else None),
        cuda=SimpleNamespace(is_available=lambda: cuda_like, device_count=lambda: 1,
                             get_device_properties=lambda index: props, mem_get_info=lambda index: (6 * GB, 8 * GB),
                             is_bf16_supported=lambda: True),
        xpu=SimpleNamespace(is_available=lambda: backend == "xpu", device_count=lambda: 1,
                            get_device_properties=lambda index: props, mem_get_info=lambda index: (12 * GB, 16 * GB)),
        mps=SimpleNamespace(recommended_max_memory=lambda: 24 * GB, driver_allocated_memory=lambda: 4 * GB),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: backend == "mps")))


@pytest.mark.parametrize("backend, name, total, free, capability", [
    ("cuda", "NVIDIA RTX 3070 Laptop", 8192, 6144, 8.6),
    ("hip", "AMD Radeon RX 7900", 8192, 6144, None),
    ("xpu", "Arc A770", 16384, 12288, None),
    ("mps", None, 24576, 20480, None),
])
def test_the_probe_reads_every_backend_through_torch(monkeypatch, backend, name, total, free, capability):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(backend))
    facts = probe.probe()
    assert facts["backend"] == backend and facts["torch"] == "2.11.0" and facts["ram_mb"] > 0 and facts["os"]
    device = facts["devices"][0]
    assert device["total_mb"] == total and device["free_mb"] == free and device["compute_capability"] == capability
    assert name is None or device["name"] == name
    detected = hardware.from_probe(facts)
    assert detected.accelerator == backend and detected.vendor == hardware.VENDORS[backend]


def test_the_probe_without_an_accelerator_or_torch_is_the_cpu(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", fake_torch("cpu"))
    facts = probe.probe()
    assert facts["backend"] == "cpu" and facts["devices"] == [] and facts["ram_mb"] > 0
    monkeypatch.setitem(sys.modules, "torch", None)          # import torch -> ImportError
    assert probe.probe()["torch"] is None


def test_detection_asks_the_training_python_and_adds_the_driver_from_nvidia_smi(tmp_path, monkeypatch):
    python = tmp_path / "python"
    python.write_text("")
    monkeypatch.setitem(sys.modules, "torch", fake_torch("cuda"))
    answer = json.dumps(probe.probe())
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    calls = []

    def runner(command):
        calls.append(command)
        if command[0] == str(python):
            return "some warning\n" + answer
        return "NVIDIA RTX 3070 Laptop, 8192, 6000, 8.6, 580.95\n"

    facts = hardware.detect_hardware(str(python), runner)
    assert calls[0] == [str(python), "-I", str(hardware.PROBE)] and facts.source == "torch"
    assert facts.backend == "cuda" and facts.gpus[0].driver == "580.95" and facts.gpus[0].free_mb == 6144
    assert facts.to_dict()["accelerator"] == "cuda"


def test_without_a_training_python_nvidia_smi_is_the_fallback(monkeypatch):
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)
    facts = hardware.detect_hardware(None, lambda command: None)
    assert facts.source == "nvidia-smi" and facts.accelerator == "" and facts.ram_mb > 0


ENV = trainer.EnvFacts("/env/bin/python", {"torch": "2.11", "transformers": "5.15", "peft": "0.21",
                                           "accelerate": "1.15", "bitsandbytes": "0.50"})
DATA = trainer.DatasetFacts(train=200, validation=20, p95_tokens=3000, max_tokens=9000)


def model(params_b: float, layers: int = 28, hidden: int = 3584):
    return trainer.ModelFacts(path="/m", params_b=params_b, n_layers=layers, hidden=hidden, vocab=152064,
                              context_length=32768, model_type="qwen2", has_tools=True)


@pytest.mark.parametrize("backend, device", [("cuda", "cuda"), ("hip", "cuda"), ("xpu", "xpu")])
def test_the_plan_runs_on_every_gpu_backend_and_4bit_wherever_bitsandbytes_has_one(backend, device):
    facts = hardware.HardwareFacts(vendor=hardware.VENDORS[backend], backend=backend, ram_mb=64000,
                                   gpus=[hardware.GpuFacts("GPU", 16384, 15000, None, True)])
    plan = trainer.plan_training(facts, ENV, model(14, layers=48, hidden=5120), DATA)
    assert plan.ok and plan.device == device and plan.method == "qlora" and plan.dtype == "bf16"
    assert plan.estimated_disk_mb > 14e9 * 2.6 / 2 ** 20           # merged 16-bit + GGUF at least


def test_an_old_nvidia_gpu_gets_no_4bit_plan():
    old = hardware.HardwareFacts(vendor="nvidia", gpus=[hardware.GpuFacts("GTX", 8192, 7500, 5.2)], ram_mb=16000)
    assert not hardware.bitsandbytes_4bit(old)
    plan = trainer.plan_training(old, ENV, model(14, layers=48, hidden=5120), DATA)
    assert not plan.ok and "not enough VRAM" in plan.reason


def test_the_disk_estimate_counts_the_kept_checkpoints_and_the_outputs():
    small = model(1.5, hidden=1536)
    total, after = trainer.estimate_disk_mb(small, 16, keep=2)
    assert after > 1.5e9 * 2.6 / 2 ** 20 and total > after
    assert trainer.estimate_disk_mb(small, 16, keep=3)[0] > total
