"""
Item 18: docs/MODEL_COMPATIBILITY.md is the matrix the code gives today (scripts/training/compat_matrix.py), never a
hand-written one: the committed file equals the generated one, --check says when it does not, the generation needs no
torch, and its facts follow the code (the kernels' model types, the backends' refusals, the measured record).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "training" / "compat_matrix.py"


def _module():
    spec = importlib.util.spec_from_file_location("compat_matrix", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_matrix_is_the_generated_one():
    module = _module()
    assert module.OUTPUT.read_text(encoding="utf-8") == module.render(), \
        f"docs/MODEL_COMPATIBILITY.md is stale: run {module.COMMAND}"


def test_check_fails_on_a_stale_file_and_passes_on_the_current_one(tmp_path, monkeypatch):
    module = _module()
    stale = tmp_path / "MODEL_COMPATIBILITY.md"
    stale.write_text("# old\n", encoding="utf-8")
    monkeypatch.setattr(module, "OUTPUT", stale)
    assert module.main(["--check"]) == 1
    assert module.main([]) == 0 and module.main(["--check"]) == 0


def test_the_generation_imports_no_torch_and_no_network_client():
    code = (f"import runpy, sys; sys.argv = ['x', '--check']; "
            f"exec(\"try:\\n runpy.run_path({str(SCRIPT)!r}, run_name='__main__')\\nexcept SystemExit: pass\"); "
            "print(sorted(name for name in ('torch', 'triton', 'transformers', 'requests') if name in sys.modules))")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip().splitlines()[-1] == "[]", done.stdout + done.stderr


def test_the_facts_follow_the_code():
    module = _module()
    facts = module.facts
    from carlegid_kernels.patch import FAMILIES

    text = module.render()
    for kind in FAMILIES:
        assert f"`{kind}`" in text
    assert facts.choice("unsloth", "hip").refusal and not facts.choice("unsloth", "cuda").refusal
    assert facts.choice("liger", "mps").refusal and facts.qlora("cuda") and not facts.qlora("")
    measured = facts.measured()
    assert measured["family"] == "qwen" and measured["accelerator"] == "cuda"
    assert {"peft", "carlegid", "liger", "unsloth", "carlegid_triton"} <= set(measured["backends"])
    assert measured["head_to_head"][1][0] == "unsloth"
