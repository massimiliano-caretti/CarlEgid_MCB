"""
INF-9: the layers an NF4 load of the PyTorch path keeps in bf16 (engine/llm/activation_steering/nf4_keep.py,
steering.nf4_keep_bf16: off until its speed run, then vproj_downproj), the memory plan of the steering backend that
applies it only when its extra VRAM is free (never by unloading Ollama for it) and the VRAM Settings > Steering shows.
Torch-free, except one check of the names against the installed transformers' own matching (skipped without it).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json

import pytest

from engine.core.settings import SteeringSettings
from engine.llm.activation_steering import nf4_keep
from engine.llm.activation_steering.backend import SteeringBackend
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.residency.memory_planner import GpuMemory

QWEN3_1_7B = {"architectures": ["Qwen3ForCausalLM"], "model_type": "qwen3", "num_hidden_layers": 28,
              "hidden_size": 2048, "intermediate_size": 6144, "num_attention_heads": 16, "num_key_value_heads": 8,
              "head_dim": 128, "max_position_embeddings": 40960, "torch_dtype": "bfloat16", "vocab_size": 151936}
HAS_TRANSFORMERS = importlib.util.find_spec("transformers") is not None


def test_off_leaves_the_load_options_of_before():
    before = {"load_in_8bit": False, "load_in_4bit": True, "bnb_4bit_compute_dtype": "bf16"}
    off = nf4_keep.keep_plan(QWEN3_1_7B, "off")
    assert off.modules == [] and off.extra_mb == 0 and off.mode == "off"
    assert nf4_keep.bnb_options("4bit", "bf16", off) == before
    assert nf4_keep.bnb_options("4bit", "bf16", None) == before
    eight = nf4_keep.bnb_options("8bit", "bf16", nf4_keep.keep_plan(QWEN3_1_7B, "vproj_downproj"))
    assert "llm_int8_skip_modules" not in eight and eight["load_in_8bit"]


def test_vproj_downproj_keeps_every_v_proj_and_down_proj_of_qwen3():
    plan = nf4_keep.keep_plan(QWEN3_1_7B, "vproj_downproj")
    assert plan.mode == "vproj_downproj" and not plan.reason
    assert len(plan.modules) == 28 * 2 + 1 and plan.modules[-1] == "lm_head"
    assert plan.modules[:2] == ["model.layers.0.self_attn.v_proj", "model.layers.0.mlp.down_proj"]
    assert "model.layers.27.mlp.down_proj" in plan.modules
    assert plan.params == 28 * (2048 * 1024 + 6144 * 2048)
    assert 560 <= plan.extra_mb <= 620                       # measured: about +588 MB
    options = nf4_keep.bnb_options("4bit", "bf16", plan)
    assert options["llm_int8_skip_modules"] == plan.modules and options["load_in_4bit"]


def test_edge_layers_keep_every_linear_layer_of_the_first_and_last_two():
    plan = nf4_keep.keep_plan(QWEN3_1_7B, "edge_layers")
    layers = {int(name.split(".")[2]) for name in plan.modules if name.startswith("model.layers.")}
    assert layers == {0, 1, 26, 27} and len(plan.modules) == 4 * 7 + 1
    assert 0 < plan.extra_mb < nf4_keep.keep_plan(QWEN3_1_7B, "vproj_downproj").extra_mb


@pytest.mark.parametrize("config, words", [
    ({**QWEN3_1_7B, "model_type": "phi3"}, "not one whose layer names"),
    ({**QWEN3_1_7B, "text_config": {"model_type": "gemma3_text"}}, "multimodal"),
])
def test_other_models_stay_plain_nf4_with_the_reason(config, words):
    plan = nf4_keep.keep_plan(config, "vproj_downproj")
    assert plan.modules == [] and plan.mode == "off" and words in plan.reason
    assert "unknown" in nf4_keep.keep_plan(QWEN3_1_7B, "half").reason


@pytest.mark.skipif(not HAS_TRANSFORMERS, reason="transformers not installed in this environment")
@pytest.mark.parametrize("mode", ["edge_layers", "vproj_downproj"])
def test_the_names_match_only_their_own_layers_in_transformers(mode):
    """Layer 1's names must not catch layers 10-19 (a prefix would); transformers' own matching decides."""
    try:
        from transformers.quantizers.quantizers_utils import should_convert_module
    except ImportError:
        pytest.skip("this transformers has no should_convert_module")
    plan = nf4_keep.keep_plan(QWEN3_1_7B, mode)
    every = [f"model.layers.{i}.{part}.{name}" for i in range(28) for part, name in nf4_keep.LINEARS]
    kept = {name for name in every if not should_convert_module(name, plan.modules)}
    assert kept == set(plan.modules[:-1])


@pytest.mark.parametrize("layers, kept", [(28, {0, 1, 26, 27}), (36, {0, 1, 34, 35}), (4, {0, 1, 2, 3}),
                                          (3, {0, 1, 2}), (1, {0})])
def test_edge_layers_follow_num_hidden_layers(layers, kept):
    plan = nf4_keep.keep_plan({**QWEN3_1_7B, "num_hidden_layers": layers}, "edge_layers")
    assert {int(name.split(".")[2]) for name in plan.modules[:-1]} == kept
    assert len(plan.modules) == len(kept) * len(nf4_keep.LINEARS) + 1
    assert plan.modules[:7] == [f"model.layers.0.{part}.{name}" for part, name in nf4_keep.LINEARS]


def test_vproj_downproj_covers_every_layer_whatever_the_count():
    plan = nf4_keep.keep_plan({**QWEN3_1_7B, "num_hidden_layers": 36}, "vproj_downproj")
    assert len(plan.modules) == 36 * 2 + 1 and "model.layers.35.self_attn.v_proj" in plan.modules
    assert not any(name.split(".")[-1] in ("q_proj", "k_proj", "o_proj", "gate_proj", "up_proj")
                   for name in plan.modules)


def test_the_default_is_vproj_downproj_and_off_or_yaml_false_is_plain_nf4(tmp_path):
    assert SteeringSettings().nf4_keep_bf16 == "off" and nf4_keep.DEFAULT == "vproj_downproj"   # off until measured
    for value in ("off", False, "", None, " OFF "):
        backend, item = _backend(tmp_path / f"v{value!r}".replace(" ", "_"), value, 8000)
        assert backend.keep_bf16(item, backend.validate(item)) == ("off", 0)


def _backend(tmp_path, mode, free_mb: int, held_mb: int = 0):
    folder = tmp_path / "qwen3"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps(QWEN3_1_7B))
    (folder / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{{ tools }}"}))
    (folder / "model.safetensors").write_bytes(b"\0" * 4096)
    settings = SteeringSettings(nf4_keep_bf16=mode, vram_reserve_mb=500,
                                models=[{"name": "q", "path": str(folder), "quantization": "4bit"}])
    ollama = OllamaClient("http://127.0.0.1:9")                       # never reached
    backend = SteeringBackend(settings, ollama, tmp_path / "data")

    state = {"free": free_mb, "held": held_mb, "unloads": 0}

    async def gpu():
        return GpuMemory(total_mb=8192, used_mb=8192 - state["free"], free_mb=state["free"], available=True)

    async def loaded(max_age=0):
        return [{"size_vram": state["held"] * 1024 * 1024}] if state["held"] else []

    async def unload_all():
        state["unloads"] += 1
        state["free"], state["held"] = state["free"] + state["held"], 0
        return ["qwen3:8b"]
    backend._gpu_probe, ollama.loaded_models, ollama.unload_all = gpu, loaded, unload_all
    backend.ollama_state = state
    return backend, backend.get("q:steered")


def test_the_backend_keeps_bf16_layers_only_when_they_fit(tmp_path):
    backend, item = _backend(tmp_path / "a", "vproj_downproj", 8000)
    assert asyncio.run(backend.plan_load(item)) == ("cuda", "vproj_downproj")
    tight, item = _backend(tmp_path / "b", "vproj_downproj", 1200)    # plain NF4 fits (about 1.1 GB), +581 MB not
    assert asyncio.run(tight.plan_load(item)) == ("cuda", "off")
    assert asyncio.run(tight.plan_device(item)) == "cuda"
    off, item = _backend(tmp_path / "c", "off", 8000)
    assert asyncio.run(off.plan_load(item)) == ("cuda", "off")
    item.quantization = "none"
    on, _ = _backend(tmp_path / "d", "vproj_downproj", 8000)
    assert on.keep_bf16(item, on.validate(item)) == ("off", 0)       # only a 4-bit load keeps layers in bf16


def test_the_extra_never_unloads_ollama_by_itself(tmp_path):
    """Plain NF4 fits in the free VRAM, the extra would only fit by unloading Ollama: plain NF4, Ollama kept."""
    backend, item = _backend(tmp_path / "a", "vproj_downproj", 1200, held_mb=4000)
    assert asyncio.run(backend.plan_load(item)) == ("cuda", "off")
    assert backend.ollama_state["unloads"] == 0


def test_after_an_unload_the_plain_load_needed_the_extra_is_checked_again(tmp_path):
    roomy, item = _backend(tmp_path / "a", "vproj_downproj", 300, held_mb=4000)
    assert asyncio.run(roomy.plan_load(item)) == ("cuda", "vproj_downproj")
    assert roomy.ollama_state["unloads"] == 1
    tight, item = _backend(tmp_path / "b", "vproj_downproj", 300, held_mb=1000)   # 1300 MB after the unload
    assert asyncio.run(tight.plan_load(item)) == ("cuda", "off")
    assert tight.ollama_state["unloads"] == 1


@pytest.mark.parametrize("value, mode", [("v_proj_down_proj", "vproj_downproj"),
                                         (" V_PROJ_DOWN_PROJ ", "vproj_downproj"),
                                         ("vproj_downproj", "vproj_downproj"), ("edge_layers", "edge_layers"),
                                         (False, "off"), (None, "off"), ("  ", "off")])
def test_the_item_spelling_v_proj_down_proj_is_the_same_mode(value, mode):
    assert nf4_keep.normalise(value) == mode
    plan = nf4_keep.keep_plan(QWEN3_1_7B, value)
    assert plan.mode == mode and plan.modules == nf4_keep.keep_plan(QWEN3_1_7B, mode).modules


def test_the_backend_reads_the_alias_too(tmp_path):
    backend, item = _backend(tmp_path, "v_proj_down_proj", 8000)
    mode, extra = backend.keep_bf16(item, backend.validate(item))
    assert mode == "vproj_downproj" and 560 <= extra <= 620
    assert asyncio.run(backend.plan_load(item)) == ("cuda", "vproj_downproj")


def test_the_vram_shown_counts_the_kept_layers(tmp_path):
    """Settings > Steering: the load's weights, and the total with the kept layers when the mode applies."""
    on, item = _backend(tmp_path / "a", "vproj_downproj", 8000)
    folder = on.validate(item)
    shown = on.vram_estimate(item, folder)
    assert shown["mb"] == folder.estimated_vram_mb("4bit") and shown["kept_bf16"] == "vproj_downproj"
    assert shown["kept_bf16_extra_mb"] == on.keep_bf16(item, folder)[1] > 0
    assert shown["with_kept_mb"] == shown["mb"] + shown["kept_bf16_extra_mb"]
    off, item = _backend(tmp_path / "b", "off", 8000)
    assert off.vram_estimate(item, off.validate(item)) == {"mb": folder.estimated_vram_mb("4bit"), "kept_bf16": "off",
                                                          "kept_bf16_extra_mb": 0, "with_kept_mb": shown["mb"]}
    item.quantization = "none"                                 # bf16 load: nothing to keep, the full weights shown
    assert on.vram_estimate(item, folder)["kept_bf16_extra_mb"] == 0
    assert on.vram_estimate(item, folder)["mb"] == folder.estimated_vram_mb("none")
    item.device = "cpu"
    assert on.vram_estimate(item, folder) is None


def test_the_settings_page_gets_the_vram_and_the_mode_the_load_used(tmp_path):
    from engine.api.routes.integrations.steering import _describe
    backend, item = _backend(tmp_path, "vproj_downproj", 8000)
    described = _describe(backend, item)
    assert described["error"] is None and described["vram"]["kept_bf16"] == "vproj_downproj"
    assert backend.status()["kept_bf16"] == "off"                   # no worker yet

    class Worker:
        alive, device, loaded = True, "cuda", {"path": item.path, "nf4_keep_bf16": "vproj_downproj"}
    backend._worker, backend._worker_model = Worker(), item.name
    assert backend.status()["kept_bf16"] == "vproj_downproj"
    Worker.loaded = {"path": item.path}                             # plain NF4: the spec has no key
    assert backend.status()["kept_bf16"] == "off"
