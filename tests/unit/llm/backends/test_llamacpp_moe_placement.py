"""
Which layers keep their MoE experts in RAM (engine/llm/backends/llamacpp/moe_placement.py) and when llama-server
starts with --no-op-offload (profile.op_offload_args): learned from the colibrì comparison on Inkling-2-Mini, a looped
MoE (docs/research/2026-12-07-colibri-compared.md). Fake profiles only: nothing is started.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends import llamacpp as lb
from engine.llm.backends.llamacpp import moe_placement as mp
from engine.llm.backends.llamacpp import profile as pf

MB = 1024 * 1024
HELP_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "llamacpp_help"
ALL_FLAGS = lb.ServerFeatures({"--cpu-moe", "--n-cpu-moe", "--override-tensor", "--no-op-offload"})
CONTEXT, CACHE, RESERVE = 4096, "q8_0", 1024


def plain(layers: int = 8, expert_mb: int = 100) -> lb.ModelProfile:
    return lb.ModelProfile(name="plain", gguf_path="/x", block_count=layers, expert_count=64, kv_heads=4,
                           key_length=128, value_length=128, dense_bytes=200 * MB,
                           expert_bytes=[expert_mb * MB] * layers)


def looped(layers: int = 8, start: int = 2, end: int = 5, passes: int = 3, expert_mb: int = 100) -> lb.ModelProfile:
    profile = replace(plain(layers, expert_mb), name="looped")
    profile.layer_runs = [passes if start <= layer < end else 1 for layer in range(layers)]
    return profile


def base_mb(profile: lb.ModelProfile) -> int:
    """VRAM (MB) that leaves exactly nothing for the experts: reserve + dense + KV cache + compute buffers."""
    return RESERVE + -(-(profile.dense_bytes + lb.kv_cache_bytes(profile, CONTEXT, CACHE)
                         + lb.compute_buffer_bytes(CONTEXT)) // MB)


def old_plan(profile: lb.ModelProfile, available_mb: int) -> int | None:
    """plan_cpu_moe before the placement (the first N layers in RAM): the reference an ordinary MoE must keep."""
    budget = pf.expert_budget_bytes(profile, available_mb, CONTEXT, CACHE, RESERVE)
    if budget < 0:
        return None
    experts = profile.expert_bytes
    return next((n for n in range(len(experts) + 1) if sum(experts[n:]) <= budget), len(experts))


# --------------------------------------------------------------------------- #
# The loop structure from the GGUF metadata
# --------------------------------------------------------------------------- #

def test_layer_runs_read_the_loop_keys_with_an_exclusive_end():
    info = {"inkling2_loop.loop.start": 6, "inkling2_loop.loop.end": 18, "inkling2_loop.loop.count": 3}
    runs = mp.layer_runs(info, "inkling2_loop", 24)
    assert runs == [1] * 6 + [3] * 12 + [1] * 6          # Inkling-2-Mini: blk.6-17 carry loop_msg_query


@pytest.mark.parametrize("info", [
    {},                                                    # an ordinary model
    {"a.loop.start": 2, "a.loop.end": 5, "a.loop.count": 1},          # one pass: no loop
    {"a.loop.start": 5, "a.loop.end": 2, "a.loop.count": 3},          # an empty range
    {"a.loop.start": 2, "a.loop.end": 99, "a.loop.count": 3},         # past the last layer
    {"a.loop.start": "x", "a.loop.end": 5, "a.loop.count": 3},        # unreadable
])
def test_layer_runs_are_empty_without_a_usable_loop(info):
    assert mp.layer_runs(info, "a", 8) == []


def test_profile_from_show_reads_the_loop():
    show = {"model_info": {"general.architecture": "toy_loop", "toy_loop.block_count": 4, "toy_loop.expert_count": 8,
                           "toy_loop.loop.start": 1, "toy_loop.loop.end": 3, "toy_loop.loop.count": 2},
            "tensors": [{"name": f"blk.{i}.ffn_down_exps.weight", "type": "F16", "shape": [MB // 2, 10]}
                        for i in range(4)]}
    profile = lb.profile_from_show("toy", show, 0)
    assert profile.layer_runs == [1, 2, 2, 1] and profile.expert_bytes == [10 * MB] * 4
    show["model_info"] = {k: v for k, v in show["model_info"].items() if ".loop." not in k}
    assert lb.profile_from_show("toy", show, 0).layer_runs == []


# --------------------------------------------------------------------------- #
# An ordinary MoE: the old prefix rule, unchanged
# --------------------------------------------------------------------------- #

def test_plain_profile_keeps_the_prefix_rule():
    profile = plain()
    assert mp.gpu_order(profile) == list(range(7, -1, -1))
    assert mp.cpu_expert_layers(profile, 3) == [0, 1, 2] and mp.cpu_expert_layers(profile, 0) == []
    base = base_mb(profile)
    for extra in range(-50, 1000, 25):
        assert lb.plan_cpu_moe(profile, base + extra, CONTEXT, CACHE, RESERVE) == old_plan(profile, base + extra)


def test_plain_profile_with_uneven_layers_keeps_the_prefix_rule():
    profile = plain()
    profile.expert_bytes = [size * MB for size in (300, 50, 80, 200, 20, 120, 60, 90)]
    base = base_mb(profile)
    plans = [lb.plan_cpu_moe(profile, base + extra, CONTEXT, CACHE, RESERVE) for extra in range(0, 1000, 10)]
    assert plans == [old_plan(profile, base + extra) for extra in range(0, 1000, 10)]


def test_plain_profile_arguments_are_the_old_ones():
    profile = plain()
    assert mp.placement_args(profile, 3, ALL_FLAGS) == ["--n-cpu-moe", "3"]
    assert mp.placement_args(profile, 8, ALL_FLAGS) == ["--cpu-moe"]
    assert mp.placement_args(profile, 0, ALL_FLAGS) == []
    old_build = lb.ServerFeatures({"--override-tensor"})
    assert mp.placement_args(profile, 3, old_build) == ["--override-tensor", r"blk\.(0|1|2)\.ffn_.*_exps\.=CPU"]


def test_plain_profile_never_drops_the_op_offload():
    profile = plain()
    for cpu_layers in range(9):
        assert pf.op_offload_copy_bytes(profile, cpu_layers) == 0
        assert pf.op_offload_args("auto", ALL_FLAGS, profile, cpu_layers, 0, CONTEXT, CACHE, RESERVE) == []


# --------------------------------------------------------------------------- #
# A looped MoE: the loop layers' experts go to the GPU first
# --------------------------------------------------------------------------- #

def test_looped_profile_puts_the_loop_layers_on_the_gpu_first():
    profile = looped()                                       # layers 2-4 run 3 times per token
    assert mp.gpu_order(profile) == [4, 3, 2, 7, 6, 5, 1, 0]
    base = base_mb(profile)
    assert lb.plan_cpu_moe(profile, base + 300, CONTEXT, CACHE, RESERVE) == 5   # room for 3 layers: the loop's
    assert mp.cpu_expert_layers(profile, 5) == [0, 1, 5, 6, 7]
    assert lb.plan_cpu_moe(profile, base + 500, CONTEXT, CACHE, RESERVE) == 3   # the loop, then the last layers
    assert mp.cpu_expert_layers(profile, 3) == [0, 1, 5]
    assert lb.plan_cpu_moe(profile, base + 150, CONTEXT, CACHE, RESERVE) == 7
    assert mp.cpu_expert_layers(profile, 7) == [0, 1, 2, 3, 5, 6, 7]           # one loop layer: the last one
    plans = [lb.plan_cpu_moe(profile, base + extra, CONTEXT, CACHE, RESERVE) for extra in range(0, 1000, 25)]
    assert plans == sorted(plans, reverse=True)              # more VRAM never means more experts in RAM


def test_looped_profile_names_its_cpu_layers_with_override_tensor():
    profile = looped()
    assert mp.placement_args(profile, 5, ALL_FLAGS) == ["--override-tensor", r"blk\.(0|1|5|6|7)\.ffn_.*_exps\.=CPU"]
    assert mp.placement_args(profile, 2, ALL_FLAGS) == ["--n-cpu-moe", "2"]      # still a prefix: the old option
    assert mp.placement_args(profile, 8, ALL_FLAGS) == ["--cpu-moe"]
    assert mp.describe(profile, 5) == "0-1,5-7" and mp.describe(profile, 0) == ""


def test_build_server_args_with_a_looped_profile_and_a_real_help_text():
    features = lb.parse_help((HELP_DIR / "b12359.txt").read_text(encoding="utf-8"))
    args = lb.build_server_args("llama-server", looped(), host="h", port=1, context=CONTEXT, cpu_moe_layers=5,
                                features=features)
    assert args[args.index("--override-tensor") + 1] == r"blk\.(0|1|5|6|7)\.ffn_.*_exps\.=CPU"
    assert "--n-cpu-moe" not in args and "--cpu-moe" not in args
    plain_args = lb.build_server_args("llama-server", plain(), host="h", port=1, context=CONTEXT, cpu_moe_layers=5,
                                      features=features)
    assert plain_args[plain_args.index("--n-cpu-moe") + 1] == "5" and "--override-tensor" not in plain_args


# --------------------------------------------------------------------------- #
# --no-op-offload
# --------------------------------------------------------------------------- #

def test_op_offload_copies_are_the_loop_layers_left_in_ram():
    profile = looped()
    assert pf.op_offload_copy_bytes(profile, 8) == 300 * MB      # every expert in RAM: the 3 loop layers' copies
    assert pf.op_offload_copy_bytes(profile, 7) == 200 * MB      # layer 4 on the GPU
    assert pf.op_offload_copy_bytes(profile, 5) == 0             # the loop on the GPU: nothing held across passes


def test_no_op_offload_only_when_the_copies_do_not_fit():
    profile = looped()
    base = base_mb(profile)
    auto = lambda cpu_layers, available: pf.op_offload_args(            # noqa: E731
        "auto", ALL_FLAGS, profile, cpu_layers, available, CONTEXT, CACHE, RESERVE)
    assert auto(8, base + 100) == ["--no-op-offload"]                    # 300 MB of copies, 100 free
    assert auto(8, base + 400) == []                                     # they fit: op offload kept
    assert auto(7, base + 150) == ["--no-op-offload"]                    # 100 MB on the GPU, 200 MB of copies, 50 left
    assert auto(5, base + 300) == []                                     # the loop on the GPU: no copies
    assert auto(0, 0) == []                                              # nothing in RAM


def test_op_offload_setting_and_the_build():
    profile = looped()
    args = lambda mode, features=ALL_FLAGS, cpu=8: pf.op_offload_args(  # noqa: E731
        mode, features, profile, cpu, 0, CONTEXT, CACHE, RESERVE)
    assert args("on") == [] and args(True) == []                         # forced on: never passed
    assert args("off", cpu=0) == ["--no-op-offload"] and args(False, cpu=5) == ["--no-op-offload"]
    assert args("auto") == ["--no-op-offload"] and args("nonsense") == ["--no-op-offload"]   # unknown = auto
    assert args("off", lb.ServerFeatures({"--n-cpu-moe"})) == []         # not listed by this build: never passed
    assert pf.op_offload_mode(None) == "auto" and pf.op_offload_mode(" OFF ") == "off"


def test_backend_reads_the_op_offload_setting(tmp_path):
    from tests.unit.llm.backends.test_llamacpp_backend import StubOllama, make_backend

    assert LlamaCppSettings().op_offload == "auto"
    profile = looped()
    for mode, expected in (("auto", ["--no-op-offload"]), ("on", [])):
        backend = make_backend(tmp_path, StubOllama({}), op_offload=mode)
        assert backend._op_offload_args(ALL_FLAGS, profile, 8, base_mb(profile) + 100, CONTEXT, "looped", 8192) \
            == expected
    backend = make_backend(tmp_path, StubOllama({}))
    assert backend._op_offload_args(ALL_FLAGS, plain(), 8, 2000, CONTEXT, "plain", 8192) == []
