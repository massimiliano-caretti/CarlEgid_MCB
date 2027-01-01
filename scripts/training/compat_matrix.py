"""
Writes docs/MODEL_COMPATIBILITY.md (TODO item 18, models and kernels): per model family and modality the models of the
model guide, the largest context known, the inference runtimes and the fine-tuning methods; the fine-tuning backends
per accelerator with what is refused and why; each optimisation with the fallback taken when it does not apply. Every
fact is read from the code (compat_facts.py), and what was MEASURED on the owner's machine is told apart from what is
only supported by the code. --check: exit 1 when the committed file is not the generated one
(tests/tooling/test_compat_matrix.py).

    python scripts/training/compat_matrix.py [--check]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import compat_facts as facts  # noqa: E402

OUTPUT = facts.ROOT / "docs" / "MODEL_COMPATIBILITY.md"
COMMAND = "python scripts/training/compat_matrix.py"
MEASURED, CODE = "**measured**", "code"


def _row(cells) -> str:
    return "| " + " | ".join(str(cell).replace("|", "/").replace("\n", " ") for cell in cells) + " |"


def _table(header: list[str], rows: list[list]) -> list[str]:
    return [_row(header), _row(["---"] * len(header)), *[_row(row) for row in rows], ""]


def _ticks(names) -> str:
    return ", ".join(f"`{name}`" for name in names) or "none"


def _on(value) -> str:
    return "on" if value else "off"


def _where(meas: dict) -> str:
    return f"{MEASURED} ({meas['machine'].split(',')[0]}, {meas['base']})"


# --------------------------------------------------------------------------- #
# Families
# --------------------------------------------------------------------------- #

def _inference(modality: str, engines: list[str], fam: dict, inf: dict) -> str:
    llamacpp, folders, remote = inf["llamacpp"], inf["folders"], inf["remote"]
    if modality == "text":
        return (f"Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, "
                f"model_folders.mlx: {_on(folders.mlx)}); OpenAI-compatible endpoints (remote_models.enabled: "
                f"{_on(remote.enabled)}, the chat leaves this computer)")
    if modality == "vision":
        return (f"Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: {_on(llamacpp.vision)}); "
                "a remote endpoint declared with vision")
    if modality == "embedding":
        return "Ollama"
    if not engines:
        return "-"
    return "; ".join(f"{engine} (voice clone engine)" if engine in fam["clone_engines"] else f"{engine} (CarlEgid voice)"
                     for engine in engines)


def _text_training(family: str, fam: dict, tr: dict, meas: dict) -> tuple[str, str]:
    types = [kind for kind in tr["kernel_families"] if fam["detect"](kind) == family]
    kernels = (f"carlegid_triton kernels on model types {_ticks(types)}" if types else
               f"carlegid_triton: no kernel patched (only model types {_ticks(tr['kernel_families'])}), its PyTorch path")
    text = (f"LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; "
            f"{kernels}")
    if family == meas["family"]:
        status = (f"{MEASURED}: {'QLoRA' if meas['qlora'] else 'LoRA'} of {meas['base']} on {meas['machine'].split(',')[0]}, "
                  f"backends {_ticks(meas['backends'])}; everything else {CODE}")
    else:
        status = CODE
    return text, status


def _embedding_training(family: str, models: list, fam: dict, tr: dict) -> str:
    sources = [f"{name} -> {repo}" for name, repo in tr["embedding_sources"].items() if fam["detect"](name) == family]
    text = "embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder"
    return text + (f"; the Ollama GGUF cannot be trained, its weights: {', '.join(sources)}" if sources else "")


def _audio_training(engines: list[str], tr: dict) -> str:
    if not engines:
        return "-"
    out = []
    for engine in engines:
        why = tr["voice_engines"].get(engine)
        out.append(f"{engine}: fine-tune from a checkpoint ({tr['piper_checkpoints']})" if why == "" else
                   f"{engine}: not trainable ({why})" if why else f"{engine}: no fine-tuning path in the code")
    return "; ".join(out)


def family_sections(fam: dict, tr: dict, inf: dict, meas: dict) -> list[str]:
    lines = ["## Model families", "",
             "The family is the one CarlEgid detects for a model (engine/llm/catalogue/model_families.py: its name, "
             "else its chat template, else its architecture). The models are those of the model guide "
             "(engine/llm/catalogue/model_catalogue.py CATALOGUE); their contexts are the guide's native contexts, "
             "rounded (`ollama show` gives the exact one of an installed model). Audio lists the speech engines "
             "(engine/assistant/artifacts/runtime/speech_voices.py, engine/assistant/speech/clone_engines.py).", ""]
    for family in fam["order"]:
        guide = fam["guide"][family]
        title = "other families (generic profile)" if family == fam["generic"] else family
        lines += [f"### {title}", ""]
        markers = fam["tool_markers"].get(family)
        repairs = fam["profiles"].get(family, fam["profiles"][fam["generic"]]).extra_call_formats
        lines.append(f"Native tool-call markers checked in the template: {_ticks(markers or [])}; text formats "
                     f"recovered: {_ticks(repairs)}.")
        lines.append("")
        rows = []
        for modality in facts.MODALITIES:
            items = guide[modality]
            names = items if modality == "audio" else [model.name for model in items]
            context = max((model.context for model in items), default=0) if modality != "audio" else 0
            if modality == "text":
                training, status = _text_training(family, fam, tr, meas)
            elif modality == "vision":
                training, status = tr["vision_training"], CODE if items else "-"
            elif modality == "embedding":
                training, status = _embedding_training(family, items, fam, tr), CODE
            else:
                training, status = _audio_training(items, tr), CODE if items else "-"
            rows.append([modality, ", ".join(names) or "none in the guide", f"{context:,}" if context else "-",
                         _inference(modality, items if modality == "audio" else [], fam, inf), training, status])
        lines += _table(["Modality", "Models (guide / engines)", "Max context", "Inference", "Fine-tuning", "Status"], rows)
    return lines


# --------------------------------------------------------------------------- #
# Accelerators, backends, optimisations
# --------------------------------------------------------------------------- #

def _cell(choice) -> str:
    if choice.refusal:
        return f"refused: {choice.refusal}"
    notes = [note for note in choice.notes if not note.startswith("licences")]
    return "runs" + (f" ({'; '.join(notes)})" if notes else "")


def accelerator_sections(tr: dict, inf: dict, meas: dict) -> list[str]:
    lines = ["## Accelerators", "",
             "Inference: CarlEgid's llama-server picks the build that suits the GPU found "
             "(engine/llm/backends/llamacpp/accelerators.py, builds.py; llamacpp.accelerator forces one); Ollama "
             "detects its own. Fine-tuning: the training Python's torch backend (scripts/training/lora_hardware.py); "
             "4-bit QLoRA where bitsandbytes has a backend (lora_hardware.bitsandbytes_4bit).", ""]
    vendor_of = {"cuda": "nvidia", "hip": "amd", "xpu": "intel", "mps": "apple", "": ""}
    rows = []
    for accelerator, label in facts.ACCELERATORS:
        builds = inf["vendor_backends"].get(vendor_of[accelerator], ("cpu",))
        quant = facts.qlora(accelerator)
        if accelerator == "cuda":
            detail = f"yes (compute capability >= 6.0; {'yes' if facts.qlora('cuda', 5.2) else 'no'} at 5.2)"
        elif accelerator == "mps":
            detail = f"Apple silicon only (Intel Mac: {'yes' if facts.qlora('mps', mac_arm=False) else 'no'})"
        else:
            detail = "yes" if quant else ("no: LoRA in 16 bits only (a CPU run needs --allow-cpu, models up to "
                                          f"{tr['cpu_max_params_b']} B parameters)" if not accelerator else "no")
        status = MEASURED if accelerator == meas["accelerator"] else CODE
        rows.append([label, " > ".join(builds), accelerator or "cpu", detail, status])
    lines += _table(["Accelerator", "llama-server builds (best first)", "Training torch backend", "QLoRA (4-bit)",
                     "Fine-tuning status"], rows)
    lines += ["### Fine-tuning backends by accelerator", "",
              "What `lora_backends.choose` answers with every optional package installed "
              f"({', '.join(f'{k} {v}' for k, v in facts.FULL_PACKAGES.items())}); a backend whose packages are "
              "missing is refused, never substituted. **measured** marks the backends of the research record on "
              "its accelerator.", ""]
    header = ["Backend", *[label for _, label in facts.ACCELERATORS]]
    rows = []
    for backend in tr["backends"]:
        cells = []
        for accelerator, _ in facts.ACCELERATORS:
            choice = facts.choice(backend, accelerator)
            text = _cell(choice) if backend != "auto" else f"{choice.backend}: {choice.reason}"
            if backend in meas["backends"] and accelerator == meas["accelerator"] and not choice.refusal:
                text = f"{MEASURED}; {text}"
            cells.append(text)
        rows.append([f"`{backend}`", *cells])
    lines += _table(header, rows)
    missing = [("liger", facts.without("liger_kernel")), ("unsloth", facts.without("unsloth", "unsloth_zoo"))]
    lines += ["Packages missing (NVIDIA):", ""]
    for backend, packages in missing:
        choice = facts.choice(backend, "cuda", packages)
        lines.append(f"- `{backend}`: {choice.refusal}; the plan names: {'; '.join(f'`{c}`' for c in choice.install)}")
    lines.append(f"- licences: {', '.join(f'{k} {v}' for k, v in tr['licences'].items())}")
    lines.append("")
    return lines


def optimisation_section(tr: dict, meas: dict) -> list[str]:
    defaults, own = tr["defaults"], _ticks(tr["own"])
    old = dict(facts.FULL_PACKAGES, transformers="4.52.0")
    packing = facts.choice("carlegid", "cuda", old, packing=True).notes[0]
    optimizer = facts.choice("carlegid", "hip", optimizer="8bit").notes[0]
    new, older = (facts.choice("carlegid", "cuda", dict(facts.FULL_PACKAGES, torch=v)).alloc_env for v in ("2.9.0", "2.8.0"))
    triton = facts.choice("carlegid_triton", "cuda", facts.without("triton")).notes[0]
    chunked = MEASURED if "carlegid" in meas["backends"] else CODE
    rows = [
        ["chunked loss", f"training_chunked_loss: {_on(defaults.training_chunked_loss)}", own,
         f"the plain HF loss (full logits) when the config sets one of {_ticks(tr['logit_transforms'])} or the head is "
         "not a plain linear layer (lora_loss.supports_chunked_loss, checked at load); peft keeps the full logits, "
         "liger and unsloth use their own fused loss", _where(meas) if chunked == MEASURED else CODE],
        ["padding-free packing", f"training_packing: {_on(defaults.training_packing)}", f"{own}, transformers >= "
         f"{tr['packing_since']}", packing, CODE],
        ["selective recomputation", f"training_recompute: {defaults.training_recompute}", own,
         "every layer recomputed (`all`) on the other backends, and from an out-of-memory error on", MEASURED],
        ["8-bit / paged optimizer", f"training_optimizer: {defaults.training_optimizer}", "all but peft, NVIDIA + "
         "bitsandbytes", optimizer, CODE],
        ["expandable allocator", f"training_allocator: {_on(defaults.training_allocator)}", "all but peft, NVIDIA only",
         f"{_ticks(new)} from torch 2.9, {_ticks(older)} before; nothing on ROCm / XPU / MPS / CPU; a value already "
         "set in the environment is kept", CODE],
        ["4-bit QLoRA", "the plan (method qlora)", "where bitsandbytes has a 4-bit backend (table above)",
         "LoRA in bf16 / fp16 only, when the model fits", _where(meas) if meas["qlora"] else CODE],
        ["carlegid_triton kernels", "training_backend: carlegid_triton (or auto)", "Triton on a CUDA / ROCm GPU, model "
         f"types {_ticks(tr['kernel_families'])}", f"{triton}; also with {tr['force_fallback']}=fallback; other "
         "model types: no kernel patched", _where(meas) if "carlegid_triton" in meas["backends"] else CODE],
    ]
    lines = ["## Optimisations and their fallbacks", "",
             "From scripts/training/lora_backends.py (the fallback texts are the notes it writes into the plan). On "
             "by default only when the numerics are unchanged.", ""]
    lines += _table(["Optimisation", "Setting (default)", "Applies with", "Fallback, and why", "Status"], rows)
    kernel_rows = [[f"`{name}`", "on" if tr["kernels"][name]["on"] else "off", tr["kernels"][name]["measured"]]
                   for name in tr["kernel_names"]]
    lines += ["### carlegid_triton kernels (scripts/training/carlegid_kernels/registry.py)", ""]
    lines += _table(["Kernel", "In carlegid_triton", f"As recorded in registry.py ({meas['measured_on']})"], kernel_rows)
    lines += [f"Not built: {'; '.join(f'`{name}` {why}' for name, why in tr['not_built'].items())}.", ""]
    lines += ["Other kinds: embedding runs take a sentence-transformers folder (one of "
              f"{_ticks(tr['st_markers'])}) or an encoder of model type {_ticks(tr['encoder_types'])}; voice runs "
              f"fine-tune {tr['piper']} only; vision runs are a LoRA / QLoRA of a vision-language model (FEAT-10).", ""]
    return lines


def measured_section(meas: dict) -> list[str]:
    lines = ["## Measured on this machine", "",
             f"From {meas['source']} ({meas['measured_on']}): {meas['machine']}; {meas['base']}; {meas['method']}. "
             "Head to head, as recorded there (nothing else in this file is a measurement):", ""]
    head = meas["head_to_head"]
    lines += _table([cell or "Backend" for cell in head[0]], head[1:])
    return lines


def render() -> str:
    fam, tr, inf, meas = facts.families(), facts.training(), facts.inference(), facts.measured()
    lines = ["# Model compatibility", "",
             f"Generated from the code by `{COMMAND}`; never edit it by hand (tests/tooling/test_compat_matrix.py "
             "fails when it is not current). **measured** = measured on the owner's machine and recorded in "
             f"{meas['source']}; `code` = supported by the code (and its unit tests), not measured here. A fallback "
             "is what runs instead when an optimisation does not apply.", ""]
    lines += family_sections(fam, tr, inf, meas)
    lines += accelerator_sections(tr, inf, meas)
    lines += optimisation_section(tr, meas)
    lines += measured_section(meas)
    return "\n".join(lines).rstrip("\n") + "\n"


def main(argv: list[str]) -> int:
    fresh = render()
    if "--check" in argv:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.is_file() else ""
        if current != fresh:
            print(f"{OUTPUT.name} is not current: run {COMMAND}", file=sys.stderr)
            return 1
        return 0
    OUTPUT.write_text(fresh, encoding="utf-8")
    print(f"{OUTPUT.name}: {fresh.count(chr(10))} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
