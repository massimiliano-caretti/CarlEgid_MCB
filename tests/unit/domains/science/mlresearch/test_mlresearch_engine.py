"""
Engine of the AI / ML Research agent (engine/domains/science/mlresearch, engine/sandbox/helpers/carlegid_ml.py), no CarlEgid instance,
no model, no network:

  - statistics against scipy (reference values computed with scipy 1.18, and live when scipy is importable): paired
    t, Welch t, exact Wilcoxon with and without ties, t confidence intervals, Holm, seeds needed;
  - the VRAM estimate against a MEASURED toy model (PyTorch 2.5.1, CUDA, AdamW: peak allocated memory), the KV cache
    of a known model, LoRA / QLoRA savings, the largest batch that fits;
  - architecture arithmetic (a small CNN computed by hand, GPT-2 small = 124M), the complexity fit and a claim;
  - the readers: safetensors and GGUF written by the test, a PyTorch zip checkpoint whose pickle references a
    malicious global that is NEVER run, a legacy pickle refused, ONNX and TensorBoard encoded by the test;
  - the registry (MLflow layout): runs, paired comparison, ablation, nothing overwritten, TensorBoard / wandb imports;
  - leakage on a fixture with planted exact and near duplicates; licences; the determinism scan; the tracker's
    early stop on NaN / divergence and resume.
"""

from __future__ import annotations

import io
import json
import math
import pickle
import struct
import sys
import types
import zipfile
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pytest

A = [0.812, 0.807, 0.821, 0.815, 0.809, 0.818]
B = [0.801, 0.804, 0.806, 0.811, 0.799, 0.808]


# --------------------------------------------------------------------------- #
# Statistics (reference values: scipy 1.18.1)
# --------------------------------------------------------------------------- #

def test_paired_and_unpaired_tests_match_scipy():
    from engine.domains.science.mlresearch import stats

    paired = stats.paired(A, B)
    assert paired["paired_t"]["t"] == pytest.approx(4.7710974786446325, rel=1e-9)
    assert paired["paired_t"]["p_value"] == pytest.approx(0.0050099359384697985, rel=1e-6)
    assert paired["wilcoxon"]["statistic"] == 0.0 and paired["wilcoxon"]["p_value"] == pytest.approx(0.03125)
    assert paired["permutation"]["p_value"] == pytest.approx(0.03125)               # exact: 64 sign flips
    assert paired["verdict"].startswith("significant")
    welch = stats.unpaired(A, B)["welch_t"]
    assert welch["t"] == pytest.approx(3.1090525640195206, rel=1e-9)
    assert welch["df"] == pytest.approx(9.673360525416324, rel=1e-9)
    assert welch["p_value"] == pytest.approx(0.011513999296963034, rel=1e-6)


def test_wilcoxon_ties_and_large_samples_match_scipy():
    from engine.domains.science.mlresearch import stats

    tied = stats.wilcoxon(np.array([1, 2, 3, 4, 5, 6, 7, 8.]) - np.array([0, 1, 1, 5, 3, 5, 6, 10.]))
    assert tied["statistic"] == 10.0 and tied["p_value"] == pytest.approx(0.34375)
    half = stats.wilcoxon(np.array([0.3, -0.1, 0.25, 0.4, -0.2, 0.15, 0.05, 0.35, 0.22, -0.05]))
    assert half["statistic"] == 9.5 and half["p_value"] == pytest.approx(0.068359375)


def test_seed_interval_matches_scipy_and_not_significant_is_plain():
    from engine.domains.science.mlresearch import stats

    summary = stats.seeds([0.712, 0.705, 0.731, 0.722])
    assert summary["ci"] == pytest.approx([0.6993805395015482, 0.7356194604984516], rel=1e-9)
    noise = stats.paired([0.70, 0.71, 0.69, 0.72, 0.70], [0.71, 0.70, 0.70, 0.71, 0.69])
    assert noise["verdict"].startswith("NOT significant")
    assert "only 5 pairs" in noise["warning"]


def test_live_comparison_with_scipy_when_installed():
    scipy_stats = pytest.importorskip("scipy.stats")
    from engine.domains.science.mlresearch import stats

    rng = np.random.default_rng(3)
    a = rng.normal(0.8, 0.02, 12)
    b = a - 0.01 + rng.normal(0, 0.01, 12)
    ours = stats.paired(a, b)
    assert ours["paired_t"]["p_value"] == pytest.approx(scipy_stats.ttest_rel(a, b).pvalue, rel=1e-6)
    assert ours["wilcoxon"]["p_value"] == pytest.approx(scipy_stats.wilcoxon(a, b).pvalue, rel=1e-6)


def test_holm_compare_and_seeds_needed():
    from engine.domains.science.mlresearch import stats

    assert stats.holm({"x": 0.01, "y": 0.04, "z": 0.03}) == pytest.approx({"x": 0.03, "y": 0.06, "z": 0.06})
    result = stats.compare({"base": B, "new": A, "same": [v + 1e-4 for v in B]}, "base")
    assert result["correction"] == "Holm-Bonferroni"
    assert result["tests"]["new"]["p_holm"] <= 2 * result["tests"]["new"]["paired_t"]["p_value"] + 1e-12
    assert result["tests"]["new"]["verdict"].startswith("significant")
    assert stats.seeds_needed(0.01, 0.005)["seeds"] == 34


# --------------------------------------------------------------------------- #
# GPU budget
# --------------------------------------------------------------------------- #

# Measured on an RTX 3070 Laptop with PyTorch 2.5.1+cu121 (engine/sandbox/helpers/ml_engine.py "measure"):
# Linear 1024-4096-4096-1024 with ReLU, AdamW (foreach), batch 64, fp32, two steps; peak allocated above the baseline
MEASURED_TOY = {"params": 25_175_040, "batch": 64, "peak_mb": 496.68}


def test_estimate_against_a_measured_toy_model():
    from engine.domains.science.mlresearch import architecture, budget

    description = {"input": [1024], "layers": [{"type": "linear", "out": 4096}, {"type": "relu"},
                                               {"type": "linear", "out": 4096}, {"type": "relu"},
                                               {"type": "linear", "out": 1024}]}
    found = architecture.analyse(description)
    assert found["params"] == MEASURED_TOY["params"]
    model = budget.ModelShape(params=found["params"], kind="generic",
                              activation_elements=found["activation_elements_per_sample"])
    estimate = budget.estimate(model, budget.Setup(mode="train", dtype="fp32", optimizer="adamw",
                                                   batch=MEASURED_TOY["batch"], overhead_mb=0))
    assert estimate["breakdown_mb"]["weights"] + estimate["breakdown_mb"]["gradients"] + \
        estimate["breakdown_mb"]["optimizer"] == pytest.approx(MEASURED_TOY["params"] * 16 / 2**20, abs=0.3)
    assert estimate["total_mb"] == pytest.approx(MEASURED_TOY["peak_mb"], rel=0.05)


def test_kv_cache_lora_savings_and_batch_fit():
    from engine.domains.science.mlresearch import budget

    qwen8b = budget.ModelShape(params=8.19e9, layers=36, hidden=4096, heads=32, kv_heads=8, vocab=151936,
                               intermediate=12288, gated_mlp=True, hidden_for_kv=128)
    kv = budget.estimate(qwen8b, budget.Setup(mode="inference", dtype="fp16", seq_len=32768))["breakdown_mb"]
    assert kv["kv_cache"] == pytest.approx(2 * 36 * 32768 * 8 * 128 * 2 / 2**20, abs=0.1)        # 4608 MB
    gpt2 = budget.ModelShape(params=123.6e6, layers=12, hidden=768, heads=12, kv_heads=12, vocab=50257,
                             intermediate=3072)
    rows = {r["technique"]: r for r in budget.savings(gpt2, budget.Setup(batch=8, seq_len=1024))}
    assert rows["plain fp32 training"]["saving_mb"] == 0
    assert rows["gradient checkpointing"]["saving_mb"] > 0 and rows["QLoRA + checkpointing"]["saving_percent"] > 50
    fit = budget.fit_batch(gpt2, budget.Setup(batch=1, seq_len=1024, mixed_precision=True), 7000, 64)
    assert fit["fits"] and fit["estimate_mb"] <= 7000
    assert budget.estimate(gpt2, budget.Setup(batch=fit["batch"] + 1, seq_len=1024,
                                              mixed_precision=True))["total_mb"] > 7000
    assert fit["batch"] * fit["gradient_accumulation"] >= 64
    assert not budget.fit_batch(gpt2, budget.Setup(seq_len=1024), 500)["fits"]
    with pytest.raises(budget.BudgetError):
        budget.estimate(budget.ModelShape(params=0), budget.Setup())


# --------------------------------------------------------------------------- #
# Architecture
# --------------------------------------------------------------------------- #

def test_small_cnn_by_hand_and_gpt2_parameters():
    from engine.domains.science.mlresearch import architecture

    cnn = {"input": [3, 32, 32], "layers": [
        {"type": "conv2d", "out": 16, "kernel": 3, "padding": 1}, {"type": "relu"}, {"type": "maxpool", "kernel": 2},
        {"type": "conv2d", "out": 32, "kernel": 3, "padding": 1}, {"type": "relu"}, {"type": "maxpool", "kernel": 2},
        {"type": "flatten"}, {"type": "linear", "out": 10}]}
    found = architecture.analyse(cnn)
    assert found["params"] == (3 * 16 * 9 + 16) + (16 * 32 * 9 + 32) + (32 * 8 * 8 * 10 + 10)
    assert found["receptive_field"] == [10, 10] and found["output_stride"] == [4, 4] and found["output"] == [10]
    gpt2 = {"input": {"seq_len": 1024}, "layers": [
        {"type": "embedding", "vocab": 50257, "dim": 768},
        {"type": "repeat", "times": 12, "layers": [{"type": "transformer_block", "heads": 12}]},
        {"type": "layernorm"}, {"type": "lm_head", "vocab": 50257, "tied": True}]}
    assert architecture.analyse(gpt2)["params"] / 1e6 == pytest.approx(123.6, abs=0.1)   # + 0.8M positions = 124M
    scaling = architecture.sequence_scaling(gpt2)
    assert "O(n²·d)" in scaling["complexity_terms"] and scaling["local_flops_exponent_at_largest"] > 1.1
    with pytest.raises(architecture.ArchitectureError):
        architecture.analyse({"input": [3, 4, 4], "layers": [{"type": "conv2d", "out": 8, "kernel": 7}]})


def test_complexity_fit_checks_a_claim():
    from engine.domains.science.mlresearch.architecture import complexity_fit

    linear = complexity_fit([256, 512, 1024, 2048], [1.0, 2.1, 3.9, 8.2], claimed=1)
    assert linear["claim"] == "consistent with the measurements"
    quadratic = complexity_fit([256, 512, 1024, 2048], [1.0, 4.1, 15.9, 66], claimed=1)
    assert quadratic["claim"].startswith("NOT supported") and quadratic["exponent"] == pytest.approx(2.0, abs=0.05)


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #

def _safetensors(path: Path) -> None:
    header = {"w": {"dtype": "F32", "shape": [4, 3], "data_offsets": [0, 48]},
              "b": {"dtype": "BF16", "shape": [3], "data_offsets": [48, 54]}, "__metadata__": {"format": "pt"}}
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + bytes(54))


def test_safetensors_header():
    from engine.domains.science.mlresearch import formats

    folder = Path(pytest.importorskip("tempfile").mkdtemp())
    _safetensors(folder / "m.safetensors")
    info = formats.inspect(folder / "m.safetensors")
    assert info["params"] == 15 and info["dtypes"] == {"F32": 12, "BF16": 3} and info["metadata"] == {"format": "pt"}
    (folder / "bad.safetensors").write_bytes(b"\xff" * 20)
    with pytest.raises(formats.FormatError):
        formats.inspect(folder / "bad.safetensors")


def _gguf_string(text: str) -> bytes:
    data = text.encode()
    return struct.pack("<Q", len(data)) + data


def test_gguf_header(tmp_path):
    from engine.domains.science.mlresearch import budget, formats

    kv = [("general.architecture", 8, _gguf_string("llama")), ("general.license", 8, _gguf_string("apache-2.0")),
          ("llama.block_count", 4, struct.pack("<I", 2)), ("llama.embedding_length", 4, struct.pack("<I", 64)),
          ("llama.attention.head_count", 4, struct.pack("<I", 4)), ("general.file_type", 4, struct.pack("<I", 15)),
          ("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 100) + b"".join(_gguf_string(f"t{i}")
                                                                           for i in range(100)))]
    body = b"GGUF" + struct.pack("<IQQ", 3, 2, len(kv))
    for key, kind, value in kv:
        body += _gguf_string(key) + struct.pack("<I", kind) + value
    for name, dims, kind in (("tok_embd.weight", [64, 100], 12), ("output_norm.weight", [64], 0)):
        body += _gguf_string(name) + struct.pack("<I", len(dims)) + b"".join(struct.pack("<Q", d) for d in dims)
        body += struct.pack("<IQ", kind, 0)
    (tmp_path / "m.gguf").write_bytes(body)
    info = formats.inspect(tmp_path / "m.gguf")
    assert info["params"] == 6464 and info["tensor_types"] == {"Q4_K": 6400, "F32": 64}
    assert info["license"] == "apache-2.0" and info["quantization"] == "MOSTLY_Q4_K_M" and info["vocab_size"] == 100
    shape = budget.shape_from_gguf(info)
    assert (shape.layers, shape.hidden, shape.heads, shape.vocab) == (2, 64, 4, 100)


def _torch_zip(path: Path, extra: object = None) -> None:
    """A PyTorch zip checkpoint built with the same pickle opcodes torch.save writes (fake torch modules)."""
    torch_mod = types.ModuleType("torch")
    utils_mod = types.ModuleType("torch._utils")

    class FloatStorage:
        pass

    FloatStorage.__module__, FloatStorage.__qualname__ = "torch", "FloatStorage"

    def _rebuild_tensor_v2(*args):
        raise AssertionError("never called while writing")

    _rebuild_tensor_v2.__module__, _rebuild_tensor_v2.__qualname__ = "torch._utils", "_rebuild_tensor_v2"
    torch_mod.FloatStorage, utils_mod._rebuild_tensor_v2 = FloatStorage, _rebuild_tensor_v2

    class Tensor:
        def __init__(self, key, shape):
            self.key, self.shape = key, shape

        def __reduce__(self):
            return _rebuild_tensor_v2, (("storage", self.key, math.prod(self.shape)), 0, self.shape,
                                        (1,) * len(self.shape), False, OrderedDict())

    class Pickler(pickle.Pickler):
        def persistent_id(self, obj):
            if isinstance(obj, tuple) and len(obj) == 3 and obj[0] == "storage":
                return ("storage", FloatStorage, obj[1], "cpu", obj[2])
            return None

    saved = {k: sys.modules.get(k) for k in ("torch", "torch._utils")}
    sys.modules["torch"], sys.modules["torch._utils"] = torch_mod, utils_mod
    try:
        state = OrderedDict([("fc.weight", Tensor("0", (4, 3))), ("fc.bias", Tensor("1", (4,)))])
        root = {"epoch": 2, "state_dict": state}
        if extra is not None:
            root["evil"] = extra
        buffer = io.BytesIO()
        Pickler(buffer, protocol=2).dump(root)
    finally:
        for key, module in saved.items():
            if module is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = module
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("archive/data.pkl", buffer.getvalue())
        archive.writestr("archive/version", "3\n")
        archive.writestr("archive/data/0", bytes(48))
        archive.writestr("archive/data/1", bytes(16))


class Evil:
    """A global that runs a command when unpickled for real (os.system): the reader must never call it."""

    def __reduce__(self):
        import os

        return os.system, ("touch /tmp/carlegid_pwned_by_checkpoint",)


def test_torch_checkpoint_listed_without_running_code(tmp_path):
    from engine.domains.science.mlresearch import formats

    _torch_zip(tmp_path / "clean.pt")
    clean = formats.inspect(tmp_path / "clean.pt")
    assert clean["params"] == 16 and clean["dtypes"] == {"float32": 16} and clean["safe_to_load"]
    assert clean["structure"]["state_dict"]["fc.weight"] == "tensor float32 [4, 3]" and clean["model_params"] == 16
    marker = Path("/tmp/carlegid_pwned_by_checkpoint")
    marker.unlink(missing_ok=True)
    _torch_zip(tmp_path / "evil.ckpt", Evil())
    evil = formats.inspect(tmp_path / "evil.ckpt")
    assert not marker.exists()                                                  # os.system was NEVER called
    assert not evil["safe_to_load"] and any(g.endswith(".system") for g in evil["code_globals"])
    assert "RUNS that code" in evil["note"]
    (tmp_path / "legacy.pt").write_bytes(pickle.dumps({"a": 1}, protocol=2))
    legacy = formats.inspect(tmp_path / "legacy.pt")
    assert not legacy["zip"] and not legacy["safe_to_load"] and "legacy PyTorch pickle" in legacy["note"]


def _field(number: int, wire: int, payload: bytes | int) -> bytes:
    def varint(value: int) -> bytes:
        out = b""
        while True:
            byte = value & 0x7F
            value >>= 7
            out += bytes([byte | (0x80 if value else 0)])
            if not value:
                return out

    key = varint(number << 3 | wire)
    if wire == 0:
        return key + varint(int(payload))
    if wire == 2:
        return key + varint(len(payload)) + payload
    return key + payload


def test_onnx_graph(tmp_path):
    from engine.domains.science.mlresearch import formats

    dims = _field(1, 2, _field(1, 0, 1)) + _field(1, 2, _field(1, 0, 16))
    value_info = _field(1, 2, b"x") + _field(2, 2, _field(1, 2, _field(1, 0, 1) + _field(2, 2, dims)))
    initializer = _field(1, 0, 16) + _field(1, 0, 4) + _field(2, 0, 1) + _field(8, 2, b"w")
    graph = (_field(1, 2, _field(4, 2, b"Gemm")) + _field(1, 2, _field(4, 2, b"Relu")) + _field(2, 2, b"g")
             + _field(5, 2, initializer) + _field(11, 2, value_info))
    model = _field(1, 0, 8) + _field(2, 2, b"pytorch") + _field(7, 2, graph) + _field(8, 2, _field(2, 0, 17))
    (tmp_path / "m.onnx").write_bytes(model)
    info = formats.inspect(tmp_path / "m.onnx")
    assert info["ir_version"] == 8 and info["opset"] == {"ai.onnx": 17} and info["params"] == 64
    assert info["operators"] == {"Gemm": 1, "Relu": 1}
    assert info["inputs"] == [{"name": "x", "type": "float32", "shape": [1, 16]}]


def _event(step: int, tag: str, value: float) -> bytes:
    summary_value = _field(1, 2, tag.encode()) + _field(2, 5, struct.pack("<f", value))
    event = _field(1, 1, struct.pack("<d", 1.7e9 + step)) + _field(2, 0, step) + _field(5, 2, _field(1, 2,
                                                                                                     summary_value))
    return struct.pack("<Q", len(event)) + b"\0" * 4 + event + b"\0" * 4          # TFRecord frame (CRCs not checked)


def test_tensorboard_scalars(tmp_path):
    from engine.domains.science.mlresearch import formats

    log = tmp_path / "events.out.tfevents.1.host"
    log.write_bytes(b"".join(_event(s, "train/loss", 2.0 / (s + 1)) for s in range(5)) + _event(5, "train/loss",
                                                                                                  float("nan")))
    info = formats.inspect(log)
    tag = info["tags"]["train/loss"]
    assert tag["points"] == 6 and tag["first"]["value"] == pytest.approx(2.0) and tag["non_finite"] == 1
    assert tag["min"] == pytest.approx(0.4)


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

def test_registry_runs_compare_ablation_and_imports(tmp_path):
    from engine.domains.science.mlresearch import formats, registry

    store = registry.store_of(tmp_path)
    for seed in (1, 2, 3, 4, 5, 6):
        registry.log_run(store, "sheaf", f"base-{seed}", {"model": "gcn", "lr": 0.01}, {"acc": B[seed - 1]}, seed)
        registry.log_run(store, "sheaf", f"new-{seed}", {"model": "sheaf", "lr": 0.01}, {"acc": A[seed - 1]}, seed)
        registry.log_run(store, "sheaf", f"lr-{seed}", {"model": "gcn", "lr": 0.1},
                         {"acc": [[0, 0.5], [10, B[seed - 1] - 0.02]]}, seed)
    runs = registry.runs(store)
    assert len(runs) == 18 and (store / "1" / "meta.yaml").is_file()
    compared = registry.compare(runs, "acc", "model=gcn, lr=0.01")
    assert compared["paired_by_seed"] and compared["ranking"][0]["configuration"] == "lr=0.01, model=sheaf"
    assert compared["tests"]["lr=0.01, model=sheaf"]["paired_t"]["p_value"] == pytest.approx(0.0050099359, rel=1e-6)
    ablation = registry.ablation(runs, "acc", "lr=0.01, model=gcn")
    changes = {row["change"] for row in ablation["rows"]}
    assert changes == {"(base)", "lr: 0.01 -> 0.1", "model: gcn -> sheaf"}
    assert registry.curves(runs, "acc")[0]["x"]
    assert sum(1 for r in runs if r["metrics"].get("acc") is not None) == 18
    events = tmp_path / "events.out.tfevents.1.host"
    events.write_bytes(b"".join(_event(s, "loss", 1.0 / (s + 1)) for s in range(3)))
    imported = registry.import_tensorboard(store, "sheaf", "tb", formats.read_tensorboard(events))
    assert imported["metrics"] == ["loss"]
    wandb = tmp_path / "offline-run-1" / "files"
    wandb.mkdir(parents=True)
    (wandb / "config.yaml").write_text("wandb_version: 1\nlr:\n  desc: null\n  value: 0.003\nseed:\n  value: 7\n")
    (wandb / "wandb-summary.json").write_text(json.dumps({"acc": 0.9, "_step": 10, "name": "x"}))
    run = registry.import_wandb(store, "sheaf", "wb", wandb.parent)
    assert (Path(run["folder"]) / "params" / "lr").read_text() == "0.003"
    with pytest.raises(FileExistsError):
        registry._write_new(Path(run["folder"]) / "params" / "lr", "0.5")              # nothing overwritten


def test_single_runs_are_not_compared(tmp_path):
    from engine.domains.science.mlresearch import registry

    store = registry.store_of(tmp_path)
    registry.log_run(store, "e", "a", {"m": "a"}, {"acc": 0.9}, 1)
    registry.log_run(store, "e", "b", {"m": "b"}, {"acc": 0.8}, 1)
    result = registry.compare(registry.runs(store), "acc")
    assert "statistics need several seeds" in result["error"]


# --------------------------------------------------------------------------- #
# Datasets, licences, reproducibility, tracker
# --------------------------------------------------------------------------- #

def test_leakage_detects_planted_duplicates(tmp_path):
    from engine.domains.science.mlresearch import datasets

    rng = np.random.default_rng(0)
    words = ["alpha", "beta", "gamma", "delta", "omega", "sigma", "kappa", "lambda", "theta", "zeta", "rho", "tau"]
    train = [{"text": " ".join(rng.choice(words, 12)), "label": i % 2} for i in range(200)]
    test = [{"text": " ".join(rng.choice(words, 12)) + " unique", "label": 0} for _ in range(40)]
    test[3] = dict(train[17])                                                    # exact copy
    test[9] = {"text": "  " + train[42]["text"].upper() + " ", "label": 1}       # same text after normalisation
    test[20] = {"text": train[99]["text"] + " x", "label": 0}                   # near duplicate
    (tmp_path / "train.jsonl").write_text("\n".join(json.dumps(r) for r in train))
    (tmp_path / "test.jsonl").write_text("\n".join(json.dumps(r) for r in test))
    files = datasets.splits(tmp_path)
    assert set(files) == {"train", "test"}
    records = {name: datasets.iter_records(paths) for name, paths in files.items()}
    leak = datasets.leakage(records, ["text"])
    pair = leak["across"]["train / test"] if "train / test" in leak["across"] else leak["across"]["test / train"]
    assert pair["exact_overlap"] == 2 and pair["near_overlap"] >= 1
    assert leak["verdict"].startswith("LEAKAGE")
    card = datasets.card("toy", records, files, leak, "label")
    assert "| train | 200 |" in card and "Verdict: LEAKAGE" in card


def test_licences_and_folder_licence(tmp_path):
    from engine.domains.science.mlresearch import licences
    from engine.domains.science.mlresearch.datasets import read_licence

    assert licences.classify("Apache-2.0")["class"] == "permissive"
    assert licences.classify("AGPL-3.0 License (https://ultralytics.com/license)")["class"] == "copyleft"
    assert licences.check_use("cc-by-nc-4.0", commercial=True)["ok"] is False
    assert licences.check_use("llama3", commercial=True)["ok"] is None
    (tmp_path / "README.md").write_text("---\nlicense: cc-by-nc-sa-4.0\n---\n# Data\n")
    assert read_licence(tmp_path)["class"] == "non-commercial"
    (tmp_path / "empty").mkdir()
    assert read_licence(tmp_path / "empty")["class"] == "unknown"


def test_determinism_scan():
    from engine.domains.science.mlresearch.repro import determinism

    good = ("import random, numpy as np, torch\nrandom.seed(1); np.random.seed(1); torch.manual_seed(1)\n"
            "torch.use_deterministic_algorithms(True)\ntorch.backends.cudnn.benchmark = False\n"
            "DataLoader(ds, worker_init_fn=seed_worker, generator=g)\n")
    assert determinism(good)["missing"] == []
    assert set(determinism("model.fit(x)")["missing"]) >= {"torch seeded", "deterministic algorithms"}


def test_tracker_stops_on_nan_and_divergence_and_resumes(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers"))
    try:
        import carlegid_ml
    finally:
        sys.path.pop(0)
    tracker = carlegid_ml.Tracker(str(tmp_path / "run"), warmup=2)
    for step in range(3):
        tracker.log(step, loss=1.0 / (step + 1), lr=0.1)
    with pytest.raises(carlegid_ml.TrainingDiverged):
        tracker.log(3, loss=float("nan"))
    assert "NaN" in (tmp_path / "run" / "STOPPED").read_text() or "nan" in (tmp_path / "run" / "STOPPED").read_text()
    lines = (tmp_path / "run" / "metrics" / "loss").read_text().splitlines()
    assert len(lines) == 4 and lines[0].split()[1:] == ["1.0", "0"]
    diverging = carlegid_ml.Tracker(str(tmp_path / "run2"), divergence_factor=5, warmup=1)
    diverging.log(0, loss=1.0)
    diverging.log(1, loss=0.5)
    with pytest.raises(carlegid_ml.TrainingDiverged, match="more than 5"):
        diverging.log(2, loss=3.0)
    assert diverging.resume_step() == 0
    Path(diverging.checkpoint_path(120)).write_bytes(b"x")
    assert diverging.resume_step() == 121 and not diverging.should_stop()
    (tmp_path / "run2" / "STOP_REQUESTED").write_text("x")
    assert diverging.should_stop()


# --------------------------------------------------------------------------- #
# scripts/training/train_lora.py loading: a missing or broken script is a clear error, never a half-built cached module
# --------------------------------------------------------------------------- #

def test_load_train_lora_missing_or_broken_script_is_an_error_and_caches_nothing(tmp_path, monkeypatch):
    import sys

    import engine.domains.science.mlresearch as ml

    monkeypatch.delitem(sys.modules, "carlegid_train_lora", raising=False)
    monkeypatch.setattr(ml, "TRAIN_LORA", tmp_path / "train_lora.py")
    for _ in range(2):
        with pytest.raises(ml.MlHelperError, match="is missing"):
            ml.load_train_lora()
    assert "carlegid_train_lora" not in sys.modules
    (tmp_path / "train_lora.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    for _ in range(2):
        with pytest.raises(ml.MlHelperError, match="failed to load"):
            ml.load_train_lora()
    assert "carlegid_train_lora" not in sys.modules
    (tmp_path / "train_lora.py").write_text("def plan_training():\n    return 'ok'\n", encoding="utf-8")
    try:
        assert ml.load_train_lora().plan_training() == "ok"
    finally:   # the fake module never reaches the next tests (delitem restores only what existed before)
        sys.modules.pop("carlegid_train_lora", None)
