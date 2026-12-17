"""
Which renderer draws a 3D scene (engine/formats/scene3d/engine_choice.py) and how the plan carries it (plan.py):
  - glass and water, or high quality, go to Cycles on the GPU with a note; everything else stays on EEVEE; a preview
    stays on EEVEE even with glass; scene3d.render = cycles keeps Cycles on the CPU; no GPU means Cycles on the CPU;
  - Cycles on the GPU needs more free GPU memory before it starts than EEVEE;
  - build_plan(engine="auto") puts the choice in the plan, and only Cycles on the GPU changes the plan hash's render
    part (the old EEVEE and CPU plans keep their hashes).
"""

from __future__ import annotations

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.engine_choice import MIN_FREE_MB, Choice, choose, min_free_mb, transmissive
from engine.formats.scene3d.spec import parse_spec

KITS = plans.available_kits()
BOWL = {"seconds": 2, "environment": {"kind": "room"}, "objects": [
    {"what": "goldfish", "where": "in", "of": "fishbowl", "motion": "swim"},
    {"what": "fishbowl", "where": "on", "of": "round table"}, {"what": "round table"}]}
CAT = {"seconds": 2, "environment": {"kind": "room"}, "objects": [{"what": "cat", "where": "on", "of": "sofa"},
                                                                  {"what": "sofa"}]}


def _steps(objects: list[dict]) -> list[dict]:
    return [{"kit": "setting", "params": {}}, {"kit": "objects", "params": {"objects": objects}}]


def test_glass_or_water_is_transmissive():
    assert transmissive(_steps([{"material": "glass"}]))
    assert transmissive(_steps([{"material": "wood", "water": 0.8}]))
    assert not transmissive(_steps([{"material": "wood"}, {"material": "fabric"}]))
    assert not transmissive([{"kit": "setting", "params": {"material": "glass"}}])      # only the objects count


@pytest.mark.parametrize("objects, quality, wanted, gpu, engine, device, said", [
    ([{"material": "glass"}], "standard", "auto", True, "cycles", "GPU", "glass and water"),
    ([{"material": "wood"}], "high", "auto", True, "cycles", "GPU", "high quality"),
    ([{"material": "wood"}], "standard", "auto", True, "eevee", "GPU", ""),
    ([{"material": "glass"}], "preview", "auto", True, "eevee", "GPU", ""),
    ([{"material": "glass"}], "standard", "eevee", True, "eevee", "GPU", ""),
    ([{"material": "glass"}], "standard", "cycles", True, "cycles", "CPU", ""),
    ([{"material": "glass"}], "standard", "auto", False, "cycles", "CPU", "no GPU device"),
])
def test_the_choice(objects, quality, wanted, gpu, engine, device, said):
    choice = choose(_steps(objects), quality, wanted, gpu)
    assert (choice.engine, choice.device) == (engine, device)
    assert (said in choice.reason) if said else choice.reason == ""


def test_cycles_on_the_gpu_needs_more_free_memory_than_eevee():
    assert min_free_mb(Choice("cycles", "GPU")) == MIN_FREE_MB["cycles"] > MIN_FREE_MB["eevee"]
    assert min_free_mb(Choice("eevee", "GPU")) == MIN_FREE_MB["eevee"]
    assert min_free_mb(Choice("cycles", "CPU")) == 0


def test_the_plan_carries_the_choice_and_keeps_old_hashes():
    spec, _ = parse_spec(BOWL)
    plan, notes = plans.build_plan(spec, engine="auto", device="GPU", kits=KITS)
    assert plan["render"]["engine"] == "cycles" and plan["render"]["device"] == "GPU"
    assert any(n.startswith("glass and water: rendered with Cycles on the GPU") for n in notes)
    on_cpu, _ = plans.build_plan(spec, engine="cycles", device="CPU", kits=KITS)
    assert plans.plan_hash(plan) != plans.plan_hash(on_cpu)            # its own sample budget, its own frames
    cat, _ = parse_spec(CAT)
    auto, auto_notes = plans.build_plan(cat, engine="auto", device="GPU", kits=KITS)
    eevee, _ = plans.build_plan(cat, engine="eevee", device="GPU", kits=KITS)
    assert auto["render"]["engine"] == "eevee" and plans.plan_hash(auto) == plans.plan_hash(eevee)
    assert not any("Cycles" in n for n in auto_notes)
    preview, _ = parse_spec({**BOWL, "quality": "preview"})
    assert plans.build_plan(preview, engine="auto", device="GPU", kits=KITS)[0]["render"]["engine"] == "eevee"
