"""
I213 A4: torch.compile as a backend option (scripts/training/lora_compile.py, lora_backends.py), OFF by default. The
plan switches it on only when asked and only where the shapes can stay fixed (no packed rows, not unsloth, a CUDA /
ROCm GPU); the padded widths are cut to a few buckets; and on the CPU a tiny model's compiled decoder layers give
the same loss and the same gradients as the eager ones (skipped without torch + transformers).
"""

from __future__ import annotations

import importlib

import pytest

from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_backends import env, hardware

add_script_folders("training")
compiling = importlib.import_module("lora_compile")
backends = importlib.import_module("lora_backends")


def test_the_widths_are_cut_to_a_few_buckets():
    assert [compiling.bucket_width(width, 1024, 256) for width in (1, 255, 256, 257, 700, 1000, 1024)] == \
        [256, 256, 256, 512, 768, 1024, 1024]
    assert compiling.bucket_width(1100, 1100, 256) == 1100          # never past the plan's length
    assert compiling.bucket_width(300, 0, 0) == 300                 # no bucket: the longest row
    assert compiling.shapes(1024, 256) == 4 and compiling.shapes(1100, 256) == 5 and compiling.shapes(1024, 0) == 0


def test_compile_is_off_by_default_and_on_only_where_shapes_stay_fixed():
    assert backends.TrainingOptions().compile is False
    assert backends.choose(backends.TrainingOptions(), env(), hardware()).compile is False
    asked = backends.TrainingOptions(compile=True, backend="carlegid_triton")
    assert backends.choose(asked, env(triton="3.5"), hardware()).compile is True
    packed = backends.choose(backends.TrainingOptions(compile=True, packing=True), env(), hardware())
    assert packed.packing and not packed.compile and any("packed rows" in note for note in packed.notes)
    cpu = backends.choose(backends.TrainingOptions(compile=True), env(), hardware("cpu"))
    assert not cpu.compile and any("CUDA / ROCm" in note for note in cpu.notes)
    unsloth = backends.choose(backends.TrainingOptions(compile=True, backend="unsloth"), env(), hardware())
    assert not unsloth.compile


def test_the_setting_reaches_the_options():
    from types import SimpleNamespace

    assert backends.options_of(SimpleNamespace(mlresearch=SimpleNamespace(training_compile=True))).compile is True
    assert backends.options_of(SimpleNamespace(mlresearch=SimpleNamespace())).compile is False


@pytest.mark.parametrize("backend", ["aot_eager", pytest.param("inductor", marks=pytest.mark.slow)])
def test_compiled_layers_give_the_eager_loss_and_gradients_on_the_cpu(backend):
    """aot_eager: the layers captured and differentiated as graphs (seconds); inductor, the real one: --run-slow
    (about a minute and a half on a loaded CPU, measured 2026-12-01)."""
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from tests.support import tiny_causal_lm as tiny

    def loss_and_grads(compiled: bool):
        model = tiny.model("qwen2", vocab=64, hidden=32, layers=2, seed=5)
        model.config.use_cache = False
        model.train()
        if compiled:
            assert compiling.compile_layers(model, torch, backend, seq_len=16, bucket=8) == 2
        generator = torch.Generator().manual_seed(1)
        ids = torch.randint(4, 64, (2, compiling.bucket_width(13, 16, 8)), generator=generator)
        out = model(input_ids=ids, labels=ids)
        out.loss.backward()
        return float(out.loss.detach()), {name: param.grad.clone() for name, param in model.named_parameters()
                                          if param.grad is not None}

    eager_loss, eager_grads = loss_and_grads(False)
    compiled_loss, compiled_grads = loss_and_grads(True)
    assert compiled_loss == pytest.approx(eager_loss, rel=1e-5, abs=1e-6)
    assert eager_grads.keys() == compiled_grads.keys()
    for name, grad in eager_grads.items():
        assert torch.allclose(grad, compiled_grads[name], rtol=1e-4, atol=1e-5), name
