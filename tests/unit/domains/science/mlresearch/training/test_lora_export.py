"""
I213 E2, scripts/training/lora_export.py + lora_ollama.find_llamacpp + lora_merge.py: both export routes planned
(Modelfile, commands, disk / RAM estimates, refusals), llama.cpp detected in a fake tree (never installed), the
commands run only through a fake runner (export.json follows them, the first failure stops). No Ollama model is
created; the real merge runs only where torch + transformers + peft are installed (skipped elsewhere).
"""

from __future__ import annotations

import importlib
import json
import sys

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
export = importlib.import_module("lora_export")
ollama = importlib.import_module("lora_ollama")
merge = importlib.import_module("lora_merge")


def base_folder(tmp_path, size_mb: int = 100):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.json").write_text(json.dumps({"model_type": "qwen2", "torch_dtype": "bfloat16"}))
    with (base / "model.safetensors").open("wb") as handle:
        handle.truncate(size_mb * 1024 * 1024)
    return base


def adapter_folder(tmp_path, base=None):
    adapter = tmp_path / "run" / "adapter"
    adapter.mkdir(parents=True)
    (adapter / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": str(base or "/nonexistent")}))
    with (adapter / "adapter_model.safetensors").open("wb") as handle:
        handle.truncate(10 * 1024 * 1024)
    return adapter


def llama(tmp_path, convert_lora=True, convert_hf=True, quantize=True):
    root = tmp_path / "llama.cpp"
    (root / "build" / "bin").mkdir(parents=True)
    for wanted, name in ((convert_lora, "convert_lora_to_gguf.py"), (convert_hf, "convert_hf_to_gguf.py")):
        if wanted:
            (root / name).write_text("")
    if quantize:
        (root / "build" / "bin" / ollama.QUANTIZE_BINARY).write_text("")
    return root


def test_llama_cpp_is_detected_never_installed(tmp_path, monkeypatch):
    root = llama(tmp_path)
    monkeypatch.setenv("LLAMA_CPP_DIR", str(root))
    found = ollama.find_llamacpp()
    assert found.root == root and found.convert_lora.name == "convert_lora_to_gguf.py"
    assert found.convert_hf.name == "convert_hf_to_gguf.py" and found.quantize.parent == root / "build" / "bin"
    assert ollama.find_converter() == found.convert_lora
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("LLAMA_CPP_DIR", str(empty))
    monkeypatch.setattr(ollama.Path, "home", lambda: empty)
    monkeypatch.setattr(ollama.shutil, "which", lambda name: None)
    assert ollama.find_llamacpp().to_dict() == {"root": None, "convert_lora": None, "convert_hf": None, "quantize": None}


def test_adapter_route_with_the_converter(tmp_path):
    base = base_folder(tmp_path)
    adapter = adapter_folder(tmp_path, base)
    found = ollama.LlamaCpp(convert_lora=llama(tmp_path) / "convert_lora_to_gguf.py")
    plan = export.plan_export(adapter, "adapter", "qwen2.5-coder:1.5b", "", "Q4_K_M", "/env/python", None, found)
    assert not plan.refusal and plan.name == "qwen2.5-coder-1.5b-carlegid-lora"
    assert plan.modelfile == "FROM qwen2.5-coder:1.5b\nADAPTER ./adapter.gguf\n"
    assert plan.commands[0][:2] == ["/env/python", str(found.convert_lora)] and str(base) in plan.commands[0]
    assert plan.commands[-1][:3] == ["ollama", "create", plan.name] and plan.steps[-1] == "ollama create"
    assert any("Q4_K_M ignored" in note for note in plan.notes) and plan.ram_mb == 0
    assert 20 <= plan.disk_mb <= 22                                   # adapter.gguf + Ollama's copy (10 MB each)


def test_merged_route_quantizes_with_llama_quantize(tmp_path):
    base = base_folder(tmp_path, 1000)
    adapter = adapter_folder(tmp_path, base)
    root = llama(tmp_path)
    found = ollama.LlamaCpp(root, root / "convert_lora_to_gguf.py", root / "convert_hf_to_gguf.py",
                            root / "build" / "bin" / ollama.QUANTIZE_BINARY)
    plan = export.plan_export(adapter, "merged", "", "Mine:Tag!", "q5_k_m", "/env/python", None, found)
    assert not plan.refusal and plan.name == "mine:tag"
    folder = adapter.parent / "export"
    assert plan.folder == str(folder) and plan.modelfile == "FROM ./model-Q5_K_M.gguf\n"
    assert plan.commands[0][1] == str(export.MERGE) and plan.commands[0][-1] == str(folder / "merged")
    assert plan.commands[1][1].endswith("convert_hf_to_gguf.py") and plan.commands[1][-1] == "f16"
    assert plan.commands[2][-1] == "Q5_K_M" and "--quantize" not in plan.commands[3]
    assert len(plan.commands) == len(plan.steps) == 4
    assert plan.disk_mb == int(1000 + 1000 + 360 + 360) + 1 and plan.ram_mb == 1000 + export.MERGE_RAM_EXTRA_MB


def test_merged_route_without_llama_quantize_or_converter(tmp_path):
    base = base_folder(tmp_path, 1000)
    adapter = adapter_folder(tmp_path, base)
    converter = ollama.LlamaCpp(convert_hf=llama(tmp_path, quantize=False) / "convert_hf_to_gguf.py")
    plan = export.plan_export(adapter, "merged", "", "", "Q4_K_M", "/py", str(base), converter)
    assert plan.modelfile == "FROM ./model-f16.gguf\n" and plan.commands[-1][-2:] == ["--quantize", "q4_K_M"]
    bare = export.plan_export(adapter, "merged", "qwen3:8b", "", "", "/py", str(base), ollama.LlamaCpp())
    assert bare.modelfile == "FROM ./merged\n" and len(bare.commands) == 2
    assert any("convert_hf_to_gguf.py was not found" in note for note in bare.notes)
    assert any("ollama show --modelfile qwen3:8b" in note for note in bare.notes)


def test_the_merge_keeps_float32_for_an_f16_gguf_only_when_the_converter_is_found(tmp_path, monkeypatch):
    """TRK-2: llama.cpp's converter found (a stub tree through LLAMA_CPP_DIR), no quantisation, the RAM there:
    lora_merge.py --rounding float32, the float32 folder's disk and RAM counted; otherwise the plan of before."""
    base = base_folder(tmp_path, 1000)
    adapter = adapter_folder(tmp_path, base)
    monkeypatch.setenv("LLAMA_CPP_DIR", str(llama(tmp_path, quantize=False)))
    monkeypatch.setattr(export, "available_ram_mb", lambda: 64000)
    plan = export.plan_export(adapter, "merged", "", "m", "", "/py", None)
    assert plan.llama_cpp["convert_hf"].endswith("convert_hf_to_gguf.py")
    assert plan.commands[0][1] == str(export.MERGE) and plan.commands[0][-2:] == ["--rounding", "float32"]
    assert plan.rounding == "float32" and plan.to_dict()["rounding"] == "float32" and "float32" in merge.ROUNDINGS
    assert plan.commands[1][-2:] == ["--outtype", "f16"] and plan.modelfile == "FROM ./model-f16.gguf\n"
    assert plan.disk_mb == 2000 + 1000 + 1000 + 1 and plan.ram_mb == 3400
    assert any("keeps float32" in note for note in plan.notes)
    ran = []
    assert export.run_export(plan, lambda command: ran.append(command) or 0) == 0 and "float32" in ran[0]
    monkeypatch.setattr(export, "available_ram_mb", lambda: 5000)                   # 3400 + the margin not there
    short = export.plan_export(adapter, "merged", "", "m", "", "/py", None)
    assert "--rounding" not in short.commands[0] and "rounding" not in short.to_dict()
    assert short.ram_mb == 1000 + export.MERGE_RAM_EXTRA_MB and any("needs about 3400 MB" in n for n in short.notes)
    monkeypatch.setattr(export, "available_ram_mb", lambda: 64000)
    forced = export.plan_export(adapter, "merged", "", "m", "", "/py", None, rounding="nearest")
    assert "--rounding" not in forced.commands[0]
    assert "rounding x" in export.plan_export(adapter, "merged", "", "m", "", "/py", None, rounding="x").refusal
    monkeypatch.setenv("LLAMA_CPP_DIR", str(tmp_path / "nowhere"))
    monkeypatch.setattr(ollama.Path, "home", lambda: tmp_path / "nowhere")
    monkeypatch.setattr(ollama.shutil, "which", lambda name: None)
    without = export.plan_export(adapter, "merged", "", "m", "", "/py", None)        # no converter: unchanged
    assert "--rounding" not in without.commands[0] and without.modelfile == "FROM ./merged\n"


@pytest.mark.parametrize("route, ollama_base, quantize, base, reason", [
    ("adapter", "", "", None, "needs ollama_base"),
    ("merged", "", "", None, "local folder"),
    ("other", "q:1b", "", None, "one of adapter, merged, nvfp4"),
    ("nvfp4", "", "", None, "local folder"),
    ("nvfp4", "", "Q4_K_M", None, "GGUF options"),
    ("merged", "", "Q3", None, "one of Q4_K_M"),
])
def test_refusals_say_why(tmp_path, route, ollama_base, quantize, base, reason):
    adapter = adapter_folder(tmp_path)
    plan = export.plan_export(adapter, route, ollama_base, "", quantize, "/py", base, ollama.LlamaCpp())
    assert reason in plan.refusal and not plan.commands
    assert "adapter_config.json missing" in export.plan_export(tmp_path, llama=ollama.LlamaCpp()).refusal


def test_written_plan_and_the_runner_follow_export_json(tmp_path):
    base = base_folder(tmp_path)
    adapter = adapter_folder(tmp_path, base)
    plan = export.plan_export(adapter, "merged", "", "m", "", "/py", None, ollama.LlamaCpp())
    export.write_plan(plan)
    state = json.loads((adapter.parent / "export" / "export.json").read_text())
    assert state["status"] == "planned" and state["command_lines"][-1].startswith("ollama create m -f")
    assert (adapter.parent / "export" / "Modelfile").read_text() == "FROM ./merged\n"
    ran = []
    assert export.run_export(plan, lambda command: ran.append(command) or (1 if command[0] == "ollama" else 0)) == 1
    state = json.loads((adapter.parent / "export" / "export.json").read_text())
    assert state["status"] == "failed" and state["step"] == 1 and len(ran) == 2
    assert export.run_export(plan, lambda command: 0) == 0
    assert json.loads((adapter.parent / "export" / "export.json").read_text())["status"] == "finished"


def test_command_line_export_needs_run_to_run(tmp_path, monkeypatch, capsys):
    base = base_folder(tmp_path)
    adapter = adapter_folder(tmp_path, base)
    monkeypatch.setattr(export, "find_llamacpp", lambda binary="": ollama.LlamaCpp())
    assert export.export_ollama(adapter, "", "m", False, "/py", route="merged") == 0
    out = capsys.readouterr().out
    assert "Commands (run them yourself, or add --run)" in out and "lora_merge.py" in out
    ran = []
    assert export.export_ollama(adapter, "", "m", True, "/py", route="merged", runner=lambda c: ran.append(c) or 0) == 0
    assert ran[-1][:3] == ["ollama", "create", "m"]
    assert export.export_ollama(adapter, "", "m", False, "/py", route="adapter") == 2      # no Ollama base


def test_the_merge_rounding_setting_reaches_the_command_line_export(tmp_path, monkeypatch, capsys):
    """PC-5.1: mlresearch.training_merge_rounding (lora_backends.options_of) is the merge's --rounding; auto (the
    default) without llama.cpp's converter keeps the merge of before."""
    base = base_folder(tmp_path)
    adapter = adapter_folder(tmp_path, base)
    monkeypatch.setattr(export, "find_llamacpp", lambda binary="": ollama.LlamaCpp())
    assert export.export_ollama(adapter, "", "m", False, "/py", route="merged", rounding="stochastic") == 0
    assert "--rounding stochastic" in capsys.readouterr().out
    assert export.export_ollama(adapter, "", "m", False, "/py", route="merged") == 0
    assert "--rounding" not in capsys.readouterr().out


def test_the_nvfp4_route_merges_then_quantizes_without_ollama(tmp_path, monkeypatch, capsys):
    """FEAT-16: lora_merge.py then nvfp4_export.py into export/nvfp4 (replacing an earlier one); no Modelfile, no
    ollama create, ollama not needed on the PATH; a full model is quantized as it is (no merge)."""
    base = base_folder(tmp_path, 1000)
    adapter = adapter_folder(tmp_path, base)
    folder = adapter.parent / "export"
    plan = export.plan_export(adapter, "nvfp4", "", "", "", "/py", None, ollama.LlamaCpp())
    assert not plan.refusal and plan.route == "nvfp4" and plan.modelfile == "" and len(plan.commands) == 2
    assert plan.commands[0][1] == str(export.MERGE) and plan.commands[0][-1] == str(folder / "merged")
    assert plan.commands[1] == ["/py", str(export.Path(export.nvfp4_export.__file__).resolve()), "--model",
                                str(folder / "merged"), "--out", str(folder / "nvfp4"), "--replace"]
    assert not any(command[0] == "ollama" for command in plan.commands) and "modelfile" not in plan.outputs
    assert plan.outputs["nvfp4"] == str(folder / "nvfp4") and plan.outputs["report"].endswith("nvfp4_export.json")
    assert plan.disk_mb == 1000 + 300 + 1 and plan.ram_mb == 1000 + export.MERGE_RAM_EXTRA_MB
    assert any("vllm serve" in note and "calibration" in note for note in plan.notes)
    export.write_plan(plan)
    assert not (folder / "Modelfile").exists() and json.loads((folder / "export.json").read_text())["route"] == "nvfp4"
    monkeypatch.setattr(export.shutil, "which", lambda name: None)               # no ollama on this computer
    ran = []
    assert export.export_ollama(adapter, "", "", True, "/py", route="nvfp4", runner=lambda c: ran.append(c) or 0) == 0
    assert len(ran) == 2 and "NVFP4 folder written" in capsys.readouterr().out
    model = tmp_path / "run" / "model"                                          # FEAT-14: a full fine-tuning
    model.mkdir()
    (model / "config.json").write_text("{}")
    (model / "model.safetensors").write_bytes(b"0" * 1024)
    whole = export.plan_export(model, "nvfp4", "", "", "", "/py", None, ollama.LlamaCpp())
    assert not whole.refusal and len(whole.commands) == 1 and whole.commands[0][3] == str(model) and whole.ram_mb == 0


def test_merge_helpers():
    assert merge.merged_dtype({"torch_dtype": "float16"}) == "float16"
    assert merge.merged_dtype({"torch_dtype": "bfloat16"}) == "bfloat16"
    assert merge.merged_dtype({"torch_dtype": "float32"}) == "bfloat16"
    assert merge.merged_dtype({"text_config": {"torch_dtype": "float16"}}) == "float16"
    assert merge.dtype_argument("4.55.2") == "torch_dtype" and merge.dtype_argument("5.15.0") == "dtype"
    assert merge.dtype_argument("dev") == "dtype"


def test_merge_refuses_folders_that_are_not_a_model(tmp_path, capsys):
    assert merge.main(["--base", str(tmp_path), "--adapter", str(tmp_path), "--out", str(tmp_path / "o")]) == 2
    assert "config.json missing" in capsys.readouterr().err


def test_a_real_merge_on_the_cpu(tmp_path):
    for name in ("torch", "transformers", "peft", "tokenizers"):
        pytest.importorskip(name)
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM

    from tests.support import tiny_causal_lm as tiny

    base = tiny.model_folder(tmp_path / "base")
    model = get_peft_model(AutoModelForCausalLM.from_pretrained(str(base)),
                           LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"], init_lora_weights=False))
    model.save_pretrained(str(tmp_path / "adapter"))
    ids = torch.tensor([[2, 7, 8, 9]])
    with torch.no_grad():
        expected = model(input_ids=ids).logits
    assert merge.main(["--base", str(base), "--adapter", str(tmp_path / "adapter"), "--out", str(tmp_path / "m")]) == 0
    merged = AutoModelForCausalLM.from_pretrained(str(tmp_path / "m"), dtype=torch.float32)
    with torch.no_grad():
        assert torch.allclose(merged(input_ids=ids).logits, expected, atol=5e-2)       # saved in bf16
    assert (tmp_path / "m" / "tokenizer_config.json").is_file() and sys.modules.get("peft")


# --------------------------------------------------------------------------- #
# FEAT-10: a vision model's projector (mmproj) and its local model
# --------------------------------------------------------------------------- #

def vision_base(tmp_path, size_mb: int = 1000):
    base = base_folder(tmp_path, size_mb)
    (base / "config.json").write_text(json.dumps({"model_type": "qwen2_5_vl", "torch_dtype": "bfloat16",
                                                  "vision_config": {"depth": 32}}))
    return base


def test_a_vision_base_exports_its_projector_and_registers_the_local_model(tmp_path):
    base = vision_base(tmp_path)
    adapter = adapter_folder(tmp_path, base)
    root = llama(tmp_path)
    found = ollama.LlamaCpp(root, root / "convert_lora_to_gguf.py", root / "convert_hf_to_gguf.py",
                            root / "build" / "bin" / ollama.QUANTIZE_BINARY)
    plan = export.plan_export(adapter, "merged", "", "My/VL:Tag", "q5_k_m", "/env/python", None, found)
    folder = adapter.parent / "export"
    assert not plan.refusal and len(plan.commands) == len(plan.steps) == 6
    projector, register = plan.commands[3], plan.commands[4]
    assert projector == ["/env/python", str(root / "convert_hf_to_gguf.py"), str(folder / "merged"), "--mmproj",
                         "--outfile", str(folder / export.PROJECTOR), "--outtype", "f16"]
    assert register == [sys.executable, export.__file__, "register", "my-vl-tag", str(folder / "model-Q5_K_M.gguf"),
                        str(folder / export.PROJECTOR)]
    assert plan.commands[5][:2] == ["ollama", "create"] and plan.modelfile == "FROM ./model-Q5_K_M.gguf\n"
    assert plan.outputs["mmproj"] == str(folder / export.PROJECTOR) and plan.outputs["local_model"] == "my-vl-tag"
    assert plan.disk_mb == int(1000 + 1000 + 360 + 250 + 360) + 1          # + the projector's estimate
    assert any("llamacpp.local_models.my-vl-tag" in note and "reads text only" in note for note in plan.notes)
    f16 = export.plan_export(adapter, "merged", "", "v", "", "/env/python", None,
                             ollama.LlamaCpp(convert_hf=root / "convert_hf_to_gguf.py"))
    assert f16.commands[-2][4] == str(folder / "model-f16.gguf")         # registered: the f16 GGUF, unquantised
    bare = export.plan_export(adapter, "merged", "", "v", "", "/env/python", None, ollama.LlamaCpp())
    assert "mmproj" not in bare.outputs and any("--mmproj, not found" in note for note in bare.notes)
    (tmp_path / "t").mkdir()
    text = export.plan_export(adapter_folder(tmp_path / "t", base_folder(tmp_path / "t")), "merged", "", "t", "",
                              "/env/python", None, found)
    assert "mmproj" not in text.outputs and not any("--mmproj" in command for command in text.commands)


def test_register_writes_the_local_model_with_a_backup_of_the_settings(tmp_path, capsys):
    import yaml

    from engine.llm.backends.llamacpp.local_models import parse_local_model

    gguf, projector = tmp_path / "model-f16.gguf", tmp_path / export.PROJECTOR
    gguf.write_bytes(b"GGUF")
    projector.write_bytes(b"GGUF")
    local = tmp_path / "config" / "settings.local.yaml"
    local.parent.mkdir()
    local.write_text("llamacpp:\n  binary: /opt/llama-server\n", encoding="utf-8")
    backup = export.register_local("my-vl", str(gguf), str(projector), local, tmp_path / "backups")
    assert backup and export.REGISTER_TAG in backup and "binary: /opt/llama-server" in open(backup).read()
    saved = yaml.safe_load(local.read_text())["llamacpp"]
    assert saved["binary"] == "/opt/llama-server"
    model = parse_local_model("my-vl", saved["local_models"]["my-vl"])
    assert model.gguf == str(gguf) and model.mmproj == str(projector)
    with pytest.raises(ValueError, match="does not exist"):
        export.register_local("x", str(tmp_path / "missing.gguf"), str(projector), local, tmp_path / "backups")
    assert export.main(["register", "x"]) == 2
    assert export.main(["register", "x", str(tmp_path / "missing.gguf"), str(projector)]) == 1
    assert "nothing registered" in capsys.readouterr().err
