"""
Backend and memory choices of a fine-tuning plan (scripts/training/lora_backends.py, lora_memory.py; I213 A1, A5,
A7) with fake facts: which backend, why, what is missing and the command to install it (never run), the optimizer
and the allocator only where they work, the chunked loss in the memory estimate, --backend on the command line.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
backends = importlib.import_module("lora_backends")
memory = importlib.import_module("lora_memory")
trainer = importlib.import_module("train_lora")

BASE = {"torch": "2.11.0", "transformers": "5.15.0", "peft": "0.21.2", "accelerate": "1.15.0", "bitsandbytes": "0.50.2"}


def env(**extra):
    return trainer.EnvFacts("/env/bin/python", {**BASE, **extra})


def hardware(backend="cuda", free_mb=7000):
    gpus = [] if backend == "cpu" else [trainer.GpuFacts("GPU", free_mb + 500, free_mb, 8.6, True)]
    return trainer.HardwareFacts(vendor={"cuda": "nvidia", "hip": "amd"}.get(backend, "none"), gpus=gpus,
                                 ram_mb=32000, backend=backend)


def model(vocab=151936):
    return trainer.ModelFacts(path="/m", params_b=1.5, n_layers=28, hidden=1536, vocab=vocab, context_length=32768)


DATA = trainer.DatasetFacts(train=200, validation=20, p95_tokens=3000, max_tokens=9000)


def test_auto_is_carlegid_with_the_chunked_loss_and_the_cuda_allocator():
    choice = backends.choose(backends.TrainingOptions(), env(), hardware())
    assert choice.backend == "carlegid" and "no measured comparison" in choice.reason and not choice.refusal
    assert choice.chunked_loss and not choice.packing and choice.optim == "" and choice.recompute == "auto"
    assert choice.alloc_env == {"PYTORCH_ALLOC_CONF": "expandable_segments:True"}


@pytest.mark.parametrize("backend", ["hip", "xpu", "mps", "cpu"])
def test_no_allocator_setting_where_it_is_not_known_to_work(backend):
    assert backends.allocator_env(backend, "2.11") == {}
    choice = backends.choose(backends.TrainingOptions(optimizer="paged_8bit"), env(), hardware(backend))
    assert choice.alloc_env == {} and choice.optim == "" and any("bitsandbytes" in n for n in choice.notes)


def test_older_torch_reads_the_cuda_named_variable():
    assert backends.allocator_env("cuda", "2.4.1") == {"PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"}


def test_eight_bit_optimizers_only_with_bitsandbytes_on_nvidia():
    paged = backends.choose(backends.TrainingOptions(optimizer="paged_8bit"), env(), hardware())
    assert paged.optim == "paged_adamw_8bit"
    plain = backends.TrainingOptions(optimizer="8bit")
    assert backends.choose(plain, env(), hardware()).optim == "adamw_bnb_8bit"
    without = trainer.EnvFacts("/env/bin/python", {k: v for k, v in BASE.items() if k != "bitsandbytes"})
    assert backends.choose(plain, without, hardware()).optim == ""


def test_the_peft_baseline_switches_nothing_on():
    options = backends.TrainingOptions(backend="peft", packing=True, optimizer="paged_8bit", recompute="auto")
    choice = backends.choose(options, env(), hardware())
    assert (choice.chunked_loss, choice.packing, choice.optim, choice.alloc_env, choice.recompute) == \
        (False, False, "", {}, "all")


def test_missing_liger_and_unsloth_are_reported_with_the_install_never_run():
    liger = backends.choose(backends.TrainingOptions(backend="liger"), env(), hardware())
    assert "liger-kernel is not installed" in liger.refusal and liger.install == [
        "/env/bin/python -m pip install liger-kernel   # BSD-2-Clause"]
    assert "Triton" in backends.choose(backends.TrainingOptions(backend="liger"), env(), hardware("cpu")).refusal
    found = backends.choose(backends.TrainingOptions(backend="liger"), env(liger_kernel="0.6.1"), hardware())
    assert not found.refusal and found.liger and not found.chunked_loss and backends.estimate_chunked(found)
    unsloth = backends.choose(backends.TrainingOptions(backend="unsloth"), env(unsloth="2026.10"), hardware())
    assert "unsloth_zoo not installed" in unsloth.refusal and unsloth.install[0].startswith("conda create")
    ready = backends.choose(backends.TrainingOptions(backend="unsloth"), env(unsloth="1", unsloth_zoo="1"), hardware())
    assert not ready.refusal
    assert "NVIDIA" in backends.choose(backends.TrainingOptions(backend="unsloth"), env(), hardware("hip")).refusal


def test_packing_needs_a_boundary_aware_transformers():
    on = backends.choose(backends.TrainingOptions(packing=True), env(), hardware())
    assert on.packing
    old = backends.choose(backends.TrainingOptions(packing=True), env(transformers="4.46.0"), hardware())
    assert not old.packing and any("grouped by length" in note for note in old.notes)


def test_options_come_from_the_settings_and_bad_values_fall_back():
    settings = SimpleNamespace(mlresearch=SimpleNamespace(training_backend="nonsense", training_packing=True,
                                                          training_optimizer="paged_8bit", training_recompute="x"))
    options = backends.options_of(settings)
    assert (options.backend, options.packing, options.optimizer, options.recompute, options.chunked_loss) == \
        ("auto", True, "paged_8bit", "auto", True)
    from engine.core.settings import MlResearchSettings
    assert backends.options_of(SimpleNamespace(mlresearch=MlResearchSettings())) == backends.TrainingOptions()


def test_the_estimate_learns_the_chunked_logits():
    facts = model()
    full = memory.estimate_mb(facts, "none", 4096, 1, 16)
    chunked = memory.estimate_mb(facts, "none", 4096, 1, 16, chunked=True)
    saved = full - chunked
    assert saved > 4000                                   # 4096 x 151936 fp32 logits + gradient: ~4.6 GB
    assert memory.logits_bytes(4096, 1536, 151936, True) < memory.logits_bytes(4096, 1536, 151936, False) / 20


def test_the_plan_records_the_backend_and_fits_more_with_the_chunked_loss():
    small_gpu = hardware(free_mb=6500)
    chunked = trainer.plan_training(small_gpu, env(), model(), DATA)
    plain = trainer.plan_training(small_gpu, env(), model(), DATA, options=backends.TrainingOptions(backend="peft"))
    assert chunked.ok and plain.ok and chunked.backend == "carlegid" and plain.backend == "peft"
    assert chunked.chunked_loss and not plain.chunked_loss
    assert chunked.seq_len * chunked.batch_size > plain.seq_len * plain.batch_size or chunked.method == "lora" != plain.method
    refused = trainer.plan_training(small_gpu, env(), model(), DATA, options=backends.TrainingOptions(backend="liger"))
    assert not refused.ok and refused.reason.startswith("backend liger:") and "liger-kernel" in refused.install[-1]
    selective = trainer.plan_training(hardware(free_mb=20000), env(), model(), DATA,
                                      options=backends.TrainingOptions(recompute="auto"))
    assert selective.ok and selective.full_layers > 0 and selective.estimated_mb <= selective.budget_mb


def test_the_command_line_backend_and_the_plan_line(tmp_path, capsys):
    import json
    folder = tmp_path / "base"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({"model_type": "qwen2", "num_hidden_layers": 28, "hidden_size": 1536,
                                                    "vocab_size": 151936, "max_position_embeddings": 32768,
                                                    "torch_dtype": "bfloat16"}))
    with (folder / "model.safetensors").open("wb") as handle:
        handle.truncate(3 * 10 ** 9)
    data = tmp_path / "data"
    data.mkdir()
    (data / "train.jsonl").write_text(json.dumps({"messages": [{"role": "user", "content": "x" * 400}]}) + "\n")
    code = trainer.main(["--base-model", str(folder), "--data", str(data), "--backend", "unsloth"],
                        hardware=hardware(), env=env())
    out = capsys.readouterr().out
    assert code == 2 and "backend unsloth" in out and "conda create -n carlegid_unsloth" in out
    assert trainer.main(["--base-model", str(folder), "--data", str(data)], hardware=hardware(), env=env()) == 0
    assert "Backend: carlegid" in capsys.readouterr().out


def test_the_bench_runs_the_optimizer_and_allocator_ablation_apart(tmp_path):
    """A5: --optimizer goes to the child, --alloc sets or removes the allocator variables; the rows of an ablation
    are told apart and never land in the tuning.json `auto` reads."""
    bench = importlib.import_module("lora_backend_bench")
    args = SimpleNamespace(model="/m", method="qlora", seq=1024, rank=16, seed=42, warmup=2, steps=10, full_layers=0,
                           offload_layers=-1, dropout=0.05, kernels="", base_dtype="compute", optimizer="paged_8bit",
                           alloc="default")
    command = bench.child_command("/py", "carlegid_triton", args, tmp_path / "d.json", 90)
    assert command[command.index("--optimizer") + 1] == "paged_8bit" and command[0] == "/py"
    owner = {"PYTORCH_ALLOC_CONF": "x", "PYTORCH_CUDA_ALLOC_CONF": "y", "PATH": "/bin"}
    plain = bench.child_env(args, owner)
    assert "PYTORCH_ALLOC_CONF" not in plain and "PYTORCH_CUDA_ALLOC_CONF" not in plain and plain["PATH"] == "/bin"
    args.alloc = "expandable"
    assert bench.child_env(args, owner)["PYTORCH_ALLOC_CONF"] == "expandable_segments:True"
    rows = [{"backend": "carlegid_triton", "optimizer": kind, "alloc": alloc}
            for kind in ("adamw", "8bit") for alloc in ("expandable", "default")]
    assert len({bench.variant(row) for row in rows}) == 4
    assert bench.variant({"backend": "peft"}) == bench.variant({"backend": "peft", "optimizer": "adamw",
                                                                "alloc": "expandable"})
    with pytest.raises(SystemExit):
        bench.main(["--model", "/m", "--optimizer", "8bit"])           # the default --out: refused before any run
    child = importlib.import_module("lora_bench_child")
    torch = pytest.importorskip("torch")
    weight = torch.nn.Parameter(torch.zeros(4))
    assert type(child.make_optimizer("adamw", [weight], 1e-3, torch)).__name__ == "AdamW"
    with pytest.raises(ValueError):
        child.make_optimizer("sgd", [weight], 1e-3, torch)


def test_a_virtual_environment_s_own_packages_even_with_a_linked_python(tmp_path):
    """A7: a uv / venv environment (Unsloth Studio's) has bin/python linked to its base interpreter; its packages
    are read in the venv, not in the base the link points to (which has neither unsloth nor peft)."""
    base = tmp_path / "conda" / "envs" / "other"
    (base / "lib" / "python3.12" / "site-packages" / "transformers-5.18.0.dist-info").mkdir(parents=True)
    (base / "bin").mkdir()
    (base / "bin" / "python").write_text("")
    venv = tmp_path / "studio" / "venv"
    site = venv / "lib" / "python3.12" / "site-packages"
    for name in ("unsloth-2026.11.10", "unsloth_zoo-2026.11.10", "peft-0.18.1", "transformers-5.5.4"):
        (site / f"{name}.dist-info").mkdir(parents=True)
    (venv / "bin").mkdir()
    (venv / "bin" / "python").symlink_to(base / "bin" / "python")
    (venv / "pyvenv.cfg").write_text(f"home = {base / 'bin'}\ninclude-system-site-packages = false\n")
    found = trainer.package_versions(str(venv / "bin" / "python"))
    assert found["unsloth"] == "2026.11.10" and found["peft"] == "0.18.1" and found["transformers"] == "5.5.4"
    (venv / "pyvenv.cfg").write_text(f"home = {base / 'bin'}\ninclude-system-site-packages = true\n")
    (site / "transformers-5.5.4.dist-info").rmdir()
    assert trainer.package_versions(str(venv / "bin" / "python"))["transformers"] == "5.18.0"
    linked_conda = tmp_path / "carlegid_env"                      # a conda environment linked as a whole
    linked_conda.symlink_to(base, target_is_directory=True)
    assert trainer.package_versions(str(linked_conda / "bin" / "python"))["transformers"] == "5.18.0"


def _triton(mode="auto", total_mb=8192):
    triton_env = env(triton="3.5.0")
    gpus = [trainer.GpuFacts("GPU", total_mb, total_mb - 600, 8.6, True)] if total_mb else []
    facts = trainer.HardwareFacts(vendor="nvidia", gpus=gpus, ram_mb=32000, backend="cuda")
    options = backends.TrainingOptions(backend="carlegid_triton", dequant_cache=mode)
    return backends.choose(options, triton_env, facts)


def test_the_dequantisation_cache_is_off_by_default_on_an_8_gb_card_and_on_above():
    small = _triton(total_mb=7_960)                       # an RTX 3070 Laptop as torch reports it
    assert "dequant_cache" not in small.kernels and "qlora_linear" in small.kernels
    assert any("dequantisation cache off: a card of 8 GB" in note for note in small.notes)
    assert "dequant_cache" in _triton(total_mb=12_288).kernels
    assert "dequant_cache" in _triton(total_mb=0).kernels     # card size unknown: the registry's choice


def test_the_dequantisation_cache_can_be_forced_either_way():
    assert "dequant_cache" in _triton("on", 8192).kernels
    forced = _triton("off", 24_576)
    assert "dequant_cache" not in forced.kernels and any("training_dequant_cache off" in n for n in forced.notes)
    for raw, mode in ((True, "on"), (False, "off"), ("bad", "auto")):
        settings = SimpleNamespace(mlresearch=SimpleNamespace(training_dequant_cache=raw))
        assert backends.options_of(settings).dequant_cache == mode
