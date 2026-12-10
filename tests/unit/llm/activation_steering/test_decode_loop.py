"""
INF-7 / INF-8: the own decode loop of the PyTorch worker (engine/llm/activation_steering/decode_loop.py, steering.
decode_loop) and the INT4 GEMV (int4_gemv.py, int4_triton.py, steering.decode_int4), both off until their GPU run.

Torch-free here: the defaults are off, the backend adds nothing to the worker's load when off (the load of before,
the loop never imported) and only the right keys when on. The torch side lives in
tests/support/fakes/decode_torch_checks.py (tiny random Qwen3 / Llama / Qwen2 models on the CPU, the same greedy
tokens as the current path, the INT4 reference against a dense matmul, the Triton kernel in Triton's CPU
interpreter): run in process when torch is importable, else in a subprocess with the worker's Python, skipped if
there is none. Nothing is downloaded and the GPU is never used.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from dataclasses import fields
from pathlib import Path

import pytest

from engine.core.settings import SteeringSettings
from engine.llm.activation_steering.backend import SteeredModel, SteeringBackend, find_worker_python
from engine.llm.backends.ollama_client import OllamaClient

ROOT = Path(__file__).resolve().parents[4]
CHECKS_FILE = ROOT / "tests" / "support" / "fakes" / "decode_torch_checks.py"
HAS_TORCH = importlib.util.find_spec("torch") is not None and importlib.util.find_spec("transformers") is not None


def _check_names() -> list[str]:
    source = CHECKS_FILE.read_text(encoding="utf-8")
    return [line.split("(")[0][4:] for line in source.splitlines() if line.startswith("def check_")]


@pytest.mark.skipif(not HAS_TORCH, reason="torch / transformers not installed in this environment")
@pytest.mark.parametrize("name", _check_names())
def test_torch_checks_in_process(name):
    from tests.support.fakes import decode_torch_checks
    getattr(decode_torch_checks, name)()


@pytest.mark.skipif(HAS_TORCH, reason="already run in process")
def test_torch_checks_with_worker_python():
    python = find_worker_python(os.environ.get("CARLEGID_STEERING_PYTHON", ""))
    if not python:
        pytest.skip("no Python environment with torch + transformers found for the steering worker")
    result = subprocess.run([python, str(CHECKS_FILE)], cwd=str(ROOT), capture_output=True, text=True, timeout=900,
                            env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "PYTHONPATH": str(ROOT)})
    assert result.returncode == 0 and "ALL OK" in result.stdout, result.stdout[-4000:] + result.stderr[-2000:]


def test_both_switches_are_off_by_default():
    defaults = {f.name: f.default for f in fields(SteeringSettings)}
    assert defaults["decode_loop"] == "off" and defaults["decode_int4"] is False


def _backend(tmp_path, **settings) -> SteeringBackend:
    return SteeringBackend(SteeringSettings(**settings), OllamaClient("http://127.0.0.1:9"), tmp_path / "data")


@pytest.mark.parametrize("value", ["off", False, None, "", "OFF"])
def test_off_adds_nothing_to_the_load(tmp_path, value):
    backend = _backend(tmp_path, decode_loop=value, decode_int4=True)
    for quantization in ("none", "4bit"):
        assert backend.decode_spec(SteeredModel(name="m", path="/x", quantization=quantization)) == {}


def test_on_names_the_loop_and_int4_only_for_a_4bit_model(tmp_path):
    backend = _backend(tmp_path, decode_loop="own")
    nf4 = SteeredModel(name="m", path="/x", quantization="4bit")
    assert backend.decode_spec(nf4) == {"decode_loop": "own"}
    both = _backend(tmp_path, decode_loop="own", decode_int4=True)
    assert both.decode_spec(nf4) == {"decode_loop": "own", "decode_int4": True}
    for quantization in ("none", "8bit"):                    # a 16-bit or 8-bit model is never re-quantised
        item = SteeredModel(name="m", path="/x", quantization=quantization)
        assert both.decode_spec(item) == {"decode_loop": "own"}


def test_the_worker_imports_the_loop_only_when_the_load_names_it():
    source = (ROOT / "engine" / "llm" / "activation_steering" / "worker.py").read_text(encoding="utf-8")
    head = source.split("class WorkerState", 1)[0]
    assert "decode_loop" not in head and "int4" not in head                 # no module-level import
    assert 'if spec.get("decode_loop"):' in source
    assert "engine.llm.activation_steering.decode_loop" not in sys.modules or HAS_TORCH
