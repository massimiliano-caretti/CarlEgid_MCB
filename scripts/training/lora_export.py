"""
I213 E2: a trained LoRA adapter into Ollama (train_lora.py --export-ollama; finetune_run export). Standard library
only; llama.cpp is detected (lora_ollama.find_llamacpp), never installed; nothing runs without --run / run: true.

Two routes, each a Modelfile plus the commands that build the model, planned first and written to
<run>/export/export.json (its "status" follows the run: planned, running, finished, failed):

  adapter   FROM <Ollama base> + ADAPTER: convert_lora_to_gguf.py makes adapter.gguf when llama.cpp is here and the
            base folder is known, else ADAPTER points at the safetensors folder (Ollama imports it for some
            architectures). Small on disk; the Ollama base must be built from the SAME base weights.
  merged    lora_merge.py (training Python: base reloaded in 16 bit on the CPU, merge_and_unload) -> export/merged/,
            convert_hf_to_gguf.py -> model-f16.gguf, llama-quantize -> model-<Q>.gguf when asked and found (else
            `ollama create --quantize`); without convert_hf_to_gguf.py, FROM ./merged (Ollama imports safetensors for
            some architectures). Needs the base folder; the disk and the RAM it needs are estimated first.

The quantisation is the owner's choice here (Q4_K_M, Q5_K_M, Q6_K, Q8_0; UNS-7 adds the K / IQ types the installed
llama-quantize lists, lora_imatrix.OFFERED); choosing it by measure is I213 E1. UNS-7: `checkpoint` exports a saved
checkpoint (lora_checkpoints.py: a name, latest, best) into <run>/export/<checkpoint>/ (the checkpoint folder itself
is never written: a resumed run prunes it); `imatrix` adds an importance matrix on the merged route
(lora_imatrix.py). I213 E1: quantize `auto` (merged route) quantizes the f16 GGUF into each candidate type and keeps
the one llama-perplexity measures best by a pre-registered rule (lora_quant_choice.py: the smallest within +2 % of
f16 on held-out text, the run's validation.jsonl or `perplexity_text`). Without them the plan has the fields of before
(to_dict leaves the new fields out); its merge command may still differ, since `rounding` auto depends on the host's
free RAM and on finding llama.cpp's converter (TRK-2 below).

FEAT-10: a vision-language base (lora_vision.is_vision_folder) on the merged route also gets its projector:
convert_hf_to_gguf.py --mmproj on the merged folder -> export/mmproj-f16.gguf, then `lora_export.py register` writes
llamacpp.local_models.<name> = {gguf, mmproj} into the local settings (backup first), so CarlEgid's llama-server
serves the model with its images (llamacpp.vision). The Ollama model built from the text GGUF reads text only.

FEAT-16: route `nvfp4` makes no Ollama model: the adapter merged in 16 bit (lora_merge.py; none for a full model),
then nvfp4_export.py (plain torch, CPU) writes export/nvfp4/, a compressed-tensors NVFP4A16 folder for `vllm serve`;
quantize / imatrix are GGUF options, refused there.

TRK-2 (docs/research/2026-11-30-trk2-F.md, 2026-12-01): when llama.cpp's convert_hf_to_gguf.py is found and the
final model is the f16 GGUF (no quantisation asked), the merge keeps float32 (lora_merge.py --rounding float32): the
f16 GGUF then holds the adapter's whole gain (KL to the unmerged adapter 10-100x lower than the bfloat16 merge
rounded to nearest, which loses up to 13% of a short adapter's delta), at twice the merged folder's disk and about
3.4x the base's weight files in RAM; only when that RAM is available (else to nearest, with a note). A quantised
GGUF keeps the 16-bit merge (its own error dwarfs the rounding; not measured). `rounding` forces one of
lora_merge.ROUNDINGS.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import nvfp4_export
from lora_imatrix import OFFERED, installed_types, plan_step
from lora_ollama import LlamaCpp, _quote, find_llamacpp, ollama_steps
from lora_vision import is_vision_folder

ROUTES = ("adapter", "merged", "nvfp4")
QUANTS = dict(OFFERED)                        # rough GGUF size as a share of the f16 file (lora_imatrix.OFFERED)
OLLAMA_QUANTS = ("Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0")   # also through `ollama create --quantize` without llama-quantize
NEW_FIELDS = ("checkpoint", "imatrix", "quant_choice", "rounding")  # UNS-7, I213 E1, TRK-2: in a plan only when
AUTO = "AUTO"                                           # used (byte-identical plans otherwise); quantize auto: by measure
CHOOSER = Path(__file__).resolve().with_name("lora_quant_choice.py")
EXPORT_DIR, STATE = "export", "export.json"
MERGE = Path(__file__).resolve().with_name("lora_merge.py")
MB = 1024 * 1024
MERGE_RAM_EXTRA_MB = 2048                     # Python, torch and the adapter beside the 16-bit base in RAM
PROJECTOR, PROJECTOR_SHARE = "mmproj-f16.gguf", 0.25   # FEAT-10: the vision tower + projector, at most ~1/4 of a VLM
PROJECT_DIR = Path(__file__).resolve().parents[2]
REGISTER_TAG = "vision-export"                # the settings backup's tag (data/settings_backups)
FLOAT32_RAM_FACTOR = 3.4                      # the float32 merge's peak RSS / the base's weight files (12.76 GB, 3.9 GB)
RAM_MARGIN_MB = 2048                          # left to the rest of the computer during a float32 merge
ROUNDINGS = ("auto", "nearest", "stochastic", "float32")     # auto: the rule above; the others: lora_merge.py's


@dataclass
class ExportPlan:
    route: str
    name: str
    folder: str                               # where the Modelfile is and the commands run
    state: str = ""                           # export.json
    modelfile: str = ""
    commands: list[list[str]] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)          # one label per command
    notes: list[str] = field(default_factory=list)
    disk_mb: int = 0                          # estimate: files written + Ollama's own copy of the model
    ram_mb: int = 0                           # estimate: the merge's peak RAM (0 = the adapter route)
    outputs: dict[str, str] = field(default_factory=dict)
    llama_cpp: dict = field(default_factory=dict)
    refusal: str = ""
    checkpoint: dict = field(default_factory=dict)          # UNS-7: the checkpoint exported (empty: the final adapter)
    imatrix: dict = field(default_factory=dict)             # UNS-7: the importance matrix step (empty: none)
    quant_choice: dict = field(default_factory=dict)        # I213 E1: quantize auto's candidates and rule
    rounding: str = ""                                      # TRK-2: the merge's --rounding ("": lora_merge's default)

    def command_lines(self) -> list[str]:
        return [" ".join(_quote(part) for part in command) for command in self.commands]

    def to_dict(self) -> dict:
        data = {key: value for key, value in asdict(self).items() if key not in NEW_FIELDS or value}
        return {**data, "command_lines": self.command_lines()}


def ollama_name(text: str) -> str:
    """A valid Ollama model name ([a-z0-9._-], an optional :tag)."""
    model, _, tag = str(text or "").strip().lower().partition(":")
    model = re.sub(r"[^a-z0-9._/-]+", "-", model).strip("-./") or "carlegid-lora"
    tag = re.sub(r"[^a-z0-9._-]+", "-", tag).strip("-.")
    return f"{model}:{tag}" if tag else model


def weights_mb(folder: Path) -> float:
    """The weight files of a model or adapter folder, in MB (0 when none)."""
    total = 0
    for pattern in ("*.safetensors", "*.bin", "*.pt"):
        total += sum(path.stat().st_size for path in Path(folder).glob(pattern) if path.is_file())
    return total / MB


def adapter_base(adapter_dir: Path) -> str | None:
    """The adapter's base folder (adapter_config.json base_model_name_or_path) when it is a local folder."""
    try:
        config = json.loads((Path(adapter_dir) / "adapter_config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    candidate = str(config.get("base_model_name_or_path") or "")
    return candidate if candidate and Path(candidate).expanduser().is_dir() else None


def _adapter_route(plan: ExportPlan, adapter: Path, ollama_base: str, quantize: str, python: str,
                   base_model: str | None, llama: LlamaCpp) -> None:
    if not ollama_base:
        plan.refusal = "the adapter route needs ollama_base: the Ollama model built from the same base weights"
        return
    out = Path(plan.folder) if plan.checkpoint else adapter          # a checkpoint's folder is never written
    plan.folder = str(out)
    plan.modelfile, plan.commands, notes = ollama_steps(adapter, ollama_base, plan.name, llama.convert_lora, python,
                                                        base_model, out)
    plan.steps = ["convert the adapter to GGUF"] * (len(plan.commands) - 1) + ["ollama create"]
    plan.notes += notes
    if quantize:
        plan.notes.append(f"{quantize} ignored: an adapter is applied to {ollama_base} as it is (merged route quantizes)")
    size = weights_mb(adapter)
    plan.disk_mb = int(size * (2 if len(plan.commands) > 1 else 1)) + 1   # adapter.gguf + Ollama's copy
    plan.outputs = {"modelfile": str(out / "Modelfile")}
    if len(plan.commands) > 1:
        plan.outputs["adapter_gguf"] = str(out / "adapter.gguf")


def available_ram_mb() -> int | None:
    """The RAM available now (None: unknown on this system)."""
    from lora_probe import ram_mb
    return ram_mb()[1]


def merge_rounding(asked: str, converter: bool, quantize: str, base_mb: float) -> tuple[str, str]:
    """(the merge's --rounding, "" for lora_merge's default; a note or ""). auto: float32 when the converter makes an
    f16 GGUF as the final model and the RAM it needs is available."""
    if asked not in ("", "auto"):
        return ("" if asked == "nearest" else asked), ""
    if not converter or quantize:
        return "", ""
    need = int(base_mb * FLOAT32_RAM_FACTOR)
    available = available_ram_mb()
    if available is None or available < need + RAM_MARGIN_MB:
        known = f"{available} MB available" if available is not None else "the available RAM is unknown"
        return "", (f"merged in 16 bit rounded to nearest: the float32 merge (more exact for the f16 GGUF) needs "
                    f"about {need} MB of RAM and {known}")
    return "float32", ("the merge keeps float32 for the f16 GGUF (the adapter's whole gain; the bfloat16 merge "
                       "rounded to nearest loses part of a short adapter's delta): twice the merged folder on disk, "
                       f"about {need} MB of RAM")


def _merged_route(plan: ExportPlan, adapter: Path, ollama_base: str, quantize: str, python: str,
                  base_model: str | None, llama: LlamaCpp, imatrix: dict | None = None,
                  merged_already: bool = False, trusted: bool = False, rounding: str = "auto") -> None:
    if not base_model or not Path(base_model).expanduser().is_dir():
        plan.refusal = ("the merged route needs the base model's local folder (base_model, or the adapter's "
                        "base_model_name_or_path): it is never downloaded")
        return
    folder = Path(plan.folder)
    merged, f16 = folder / "merged", folder / "model-f16.gguf"
    base_mb = weights_mb(Path(base_model).expanduser())
    if merged_already:                                    # FEAT-14: the full model itself, nothing to merge
        merged = Path(base_model)
    else:
        plan.rounding, note = merge_rounding(rounding, llama.convert_hf is not None, quantize, base_mb)
        _merge_step(plan, python, base_model, adapter, merged, trusted)
        plan.notes += [note] if note else []
    plan.outputs["merged"] = str(merged)
    disk, final_mb, create_quant = (0 if merged_already else base_mb), base_mb, quantize
    if plan.rounding == "float32":
        disk += base_mb                                            # float32 safetensors: twice the 16-bit base
    if llama.convert_hf is not None:
        plan.commands.append([python, str(llama.convert_hf), str(merged), "--outfile", str(f16), "--outtype", "f16"])
        plan.steps.append("convert the merged model to GGUF f16")
        plan.outputs["gguf_f16"] = str(f16)
        disk += base_mb
        source = "./model-f16.gguf"
        if quantize == AUTO:
            disk += _auto_steps(plan, f16, llama, imatrix, base_mb) + (imatrix["disk_mb"] if imatrix else 0)
            final_mb = base_mb * max(QUANTS[kind] for kind in plan.quant_choice["types"])     # at most
            source, create_quant = "./" + plan.quant_choice["chosen_file"], ""
            plan.outputs["gguf"] = str(folder / plan.quant_choice["chosen_file"])
        elif quantize and llama.quantize is not None:
            quantized = folder / f"model-{quantize}{'-imatrix' if imatrix else ''}.gguf"
            matrix = _imatrix_steps(plan, imatrix) if imatrix else []
            disk += imatrix["disk_mb"] if imatrix else 0
            plan.commands.append([str(llama.quantize), *matrix, str(f16), str(quantized), quantize])
            plan.steps.append(f"quantize to {quantize}" + (" with the importance matrix" if imatrix else ""))
            plan.outputs["gguf"] = str(quantized)
            final_mb = base_mb * QUANTS[quantize]
            disk += final_mb
            source, create_quant = f"./{quantized.name}", ""
        elif quantize:
            final_mb = base_mb * QUANTS[quantize]
        if is_vision_folder(base_model):                  # FEAT-10: the projector beside the model's GGUF
            disk += _projector_steps(plan, llama, python, merged, folder, base_mb)
    else:
        source = str(merged) if merged_already else "./merged"
        final_mb = base_mb * QUANTS[quantize] if quantize else base_mb
        plan.notes.append("llama.cpp's convert_hf_to_gguf.py was not found: the Modelfile imports the merged "
                          "safetensors folder, which Ollama converts itself only for some architectures (Llama, "
                          "Mistral, Gemma, Qwen2 among them); set LLAMA_CPP_DIR to a llama.cpp clone for GGUF files.")
        if is_vision_folder(base_model):
            plan.notes.append("a vision model: its projector (mmproj) needs llama.cpp's convert_hf_to_gguf.py --mmproj, "
                              "not found; the export reads text only")
    plan.modelfile = f"FROM {source}\n"
    create = ["ollama", "create", plan.name, "-f", str(folder / "Modelfile")]
    plan.commands.append(create + (["--quantize", create_quant[0].lower() + create_quant[1:]] if create_quant else []))
    plan.steps.append("ollama create" + (f" --quantize {create_quant}" if create_quant else ""))
    plan.outputs["modelfile"] = str(folder / "Modelfile")
    plan.disk_mb = int(disk + final_mb) + 1                       # files here + Ollama's copy of the final model
    plan.ram_mb = 0 if merged_already else int(base_mb * FLOAT32_RAM_FACTOR) if plan.rounding == "float32" else \
        int(base_mb + MERGE_RAM_EXTRA_MB)
    template = f" as {ollama_base}'s (ollama show --modelfile {ollama_base})" if ollama_base else ""
    plan.notes.append("the chat template comes from the base's tokenizer (in the GGUF metadata); if tool calls or "
                      f"turns look wrong, add a TEMPLATE{template} to the Modelfile.")


def _merge_step(plan: ExportPlan, python: str, base_model: str, adapter: Path, merged: Path, trusted: bool) -> None:
    plan.commands.append([python, str(MERGE), "--base", str(base_model), "--adapter", str(adapter), "--out",
                          str(merged), *(["--trust-remote-code"] if trusted else []),
                          *(["--rounding", plan.rounding] if plan.rounding else [])])
    plan.steps.append("merge the adapter into a 16-bit copy of the base (CPU)")


def _nvfp4_route(plan: ExportPlan, adapter: Path, python: str, base_model: str | None, merged_already: bool,
                 trusted: bool) -> None:
    """FEAT-16: merged in 16 bit (unless a full model), then nvfp4_export.py into export/nvfp4/ (no Ollama)."""
    if not base_model or not Path(base_model).expanduser().is_dir():
        plan.refusal = "the nvfp4 route needs the base model's local folder: it is never downloaded"
        return
    merged, out = (Path(base_model) if merged_already else Path(plan.folder) / "merged"), Path(plan.folder) / "nvfp4"
    base_mb = weights_mb(Path(base_model).expanduser())
    if not merged_already:
        _merge_step(plan, python, base_model, adapter, merged, trusted)
    script = str(Path(nvfp4_export.__file__).resolve())
    plan.commands.append([python, script, "--model", str(merged), "--out", str(out), "--replace"])
    plan.steps.append("quantize the merged model to NVFP4 (CPU, compressed-tensors for vLLM)")
    plan.outputs.update({"merged": str(merged), "nvfp4": str(out), "report": str(out / nvfp4_export.REPORT)})
    plan.disk_mb = int((0 if merged_already else base_mb) + base_mb * nvfp4_export.SIZE_SHARE) + 1
    plan.ram_mb = 0 if merged_already else int(base_mb + MERGE_RAM_EXTRA_MB)       # the conversion itself streams
    plan.notes.append(nvfp4_export.route_note(out))


def _auto_steps(plan: ExportPlan, f16: Path, llama: LlamaCpp, imatrix: dict | None, base_mb: float) -> float:
    """I213 E1: the measured choice (lora_quant_choice.py) in place of one llama-quantize; the disk at its peak."""
    matrix = _imatrix_steps(plan, imatrix) if imatrix else []
    choice = plan.quant_choice
    plan.commands.append([sys.executable, str(CHOOSER), "--f16", str(f16), "--text", choice["text"]["path"],
                          "--quantize-binary", str(llama.quantize), "--types", ",".join(choice["types"]),
                          "--margin", str(choice["margin"]), *matrix])
    plan.steps.append(f"quantize to {', '.join(choice['types'])}, measure each one's perplexity and keep the one "
                      "the rule chooses (lora_quant_choice.py)")
    plan.outputs["quant_choice"] = str(Path(plan.folder) / "quant_choice.json")
    plan.notes.append(f"quantize auto: {choice['rule']} ({choice['text']['source']}, about "
                      f"{choice['text']['tokens_estimate']} tokens); the candidates not chosen are removed")
    return sum(base_mb * QUANTS[kind] for kind in choice["types"])           # every candidate before the choice


def _quant_choice(run_dir: Path, folder: Path, perplexity_text: str, margin: float | None,
                  types: list[str]) -> dict:
    """quantize auto's public part and its held-out text, or {"refusal"}."""
    from lora_calibration import from_file, from_training
    from lora_quant_choice import MARGIN, MIN_TOKENS, RULE, TEXT_BYTES

    if not types:
        return {"refusal": "quantize auto: no candidate type the installed llama-quantize offers"}
    margin = MARGIN if margin is None else float(margin)
    if not 0 <= margin <= 0.5:
        return {"refusal": "quantize auto: the perplexity margin is a share from 0 to 0.5"}
    if perplexity_text:
        text = from_file(Path(perplexity_text))
    else:
        try:
            data_dir = json.loads((Path(run_dir) / "plan.json").read_text(encoding="utf-8")).get("data_dir") or ""
        except (OSError, ValueError):
            data_dir = ""
        if not data_dir:
            return {"refusal": "quantize auto: the run names no data folder: give a held-out text file"}
        text = from_training(Path(data_dir) / "validation.jsonl", folder / "quant_choice", TEXT_BYTES)
    if text.refusal:
        return {"refusal": f"quantize auto, held-out text: {text.refusal}"}
    if text.tokens() < MIN_TOKENS:                   # refused now, not after the merge and the conversion
        return {"refusal": f"quantize auto, held-out text: about {text.tokens()} tokens, llama-perplexity needs at "
                           f"least {MIN_TOKENS}: give a longer held-out text file"}
    return {"public": {"types": list(types), "margin": margin, "rule": RULE.replace(f"{MARGIN:.0%}", f"{margin:.0%}"),
                       "text": text.public(), "chosen_file": "model-auto.gguf"}, "text": text}


def local_name(name: str) -> str:
    """The llamacpp.local_models key of an export (the Ollama name without its tag separator and slashes)."""
    return re.sub(r"[^a-z0-9._-]+", "-", str(name).lower()).strip("-.") or "carlegid-vision"


def _projector_steps(plan: ExportPlan, llama: LlamaCpp, python: str, merged: Path, folder: Path, base_mb: float) -> int:
    """FEAT-10: the projector converted from the merged folder, then registered with the model GGUF (disk MB)."""
    projector = folder / PROJECTOR
    plan.commands.append([python, str(llama.convert_hf), str(merged), "--mmproj", "--outfile", str(projector),
                          "--outtype", "f16"])
    plan.steps.append("convert the vision projector to GGUF (mmproj)")
    plan.outputs["mmproj"] = str(projector)
    gguf = plan.outputs.get("gguf") or plan.outputs["gguf_f16"]
    name = local_name(plan.name)
    plan.commands.append([sys.executable, str(Path(__file__).resolve()), "register", name, gguf, str(projector)])
    plan.steps.append(f"register the local model {name} (model GGUF + projector) in the local settings")
    plan.outputs["local_model"] = name
    plan.notes.append(f"a vision model: the projector is written to {projector.name} and llamacpp.local_models.{name} "
                      "(gguf + mmproj) to the local settings (a backup first), for CarlEgid's llama-server with "
                      f"llamacpp.vision on; the Ollama model {plan.name} reads text only")
    return int(base_mb * PROJECTOR_SHARE)


def register_local(name: str, gguf: str, mmproj: str, config_path: Path | None = None,
                   backup_dir: Path | None = None) -> str:
    """llamacpp.local_models.<name> = {gguf, mmproj} in the local settings; the backup's path ("" = none was needed)."""
    for path in (gguf, mmproj):
        if not Path(path).is_file():
            raise ValueError(f"{path} does not exist: nothing registered")
    if str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))
    from engine.core.settings.local_edit import write_local_values

    if config_path is None:
        from engine.app.launch import config_file
        from engine.core.settings.config_files import local_config_path

        config_path = local_config_path(config_file())
    if backup_dir is None:
        from engine.core.settings import get_settings

        backup_dir = Path(get_settings().paths.data_dir) / "settings_backups"
    backup = write_local_values([(("llamacpp", "local_models", name), {"gguf": str(gguf), "mmproj": str(mmproj)})],
                                Path(config_path), Path(backup_dir), REGISTER_TAG)
    return str(backup or "")


def main(argv: list[str]) -> int:
    """`lora_export.py register <name> <model.gguf> <mmproj.gguf>`: the last step of a vision export."""
    if len(argv) != 4 or argv[0] != "register":
        print("usage: lora_export.py register <name> <model.gguf> <mmproj.gguf>", file=sys.stderr)
        return 2
    try:
        backup = register_local(*argv[1:])
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"llamacpp.local_models.{argv[1]} registered (model + projector)"
          + (f"; the earlier settings kept in {backup}" if backup else ""))
    return 0


def _imatrix_steps(plan: ExportPlan, imatrix: dict) -> list[str]:
    """The importance matrix's command (unless its cached file is reused) and llama-quantize's --imatrix argument."""
    if imatrix["command"]:
        plan.commands.append(imatrix["command"])
        plan.steps.append("compute the importance matrix (llama-imatrix, waits for the GPU lease)")
    plan.outputs["imatrix"] = str(imatrix["file"])
    plan.notes.append(f"importance matrix {'reused from the cache' if imatrix['reused'] else 'computed'} "
                      f"({imatrix['public']['calibration']['source']}, about {imatrix['public']['calibration']['tokens_estimate']} "
                      f"tokens, {imatrix['public']['chunks']} chunks, -ngl {imatrix['public']['ngl']}, "
                      f"{imatrix['public']['threads']} threads)" + ("" if imatrix["reused"] else
                      f": about {imatrix['seconds'] / 60:.0f} min (a rough estimate)"))
    return ["--imatrix", str(imatrix["file"])]


def _source(plan: ExportPlan, adapter: Path, checkpoint: str) -> tuple[Path, Path]:
    """(the adapter folder to export, the run folder): the final adapter, or the checkpoint chosen (UNS-7)."""
    from lora_checkpoints import export_path, resolve                  # FEAT-16: PiSSA / OLoRA converted first

    run_dir = adapter.parent
    if not checkpoint or str(checkpoint).strip().lower() == "final":
        return adapter, run_dir
    row, refusal = resolve(run_dir, checkpoint)
    if row is None:
        plan.refusal = refusal
        return adapter, run_dir
    if row["name"] == "final":                                         # best may be the final adapter
        return adapter, run_dir
    folder = run_dir / EXPORT_DIR / row["name"]
    plan.folder, plan.state = str(folder), str(folder / STATE)
    plan.checkpoint = {key: row[key] for key in ("name", "step", "train_loss", "eval_loss", "path")}
    return export_path(row, run_dir, folder), run_dir


def _auto_refusal(route: str, llama: LlamaCpp) -> str:
    """I213 E1: quantize auto needs the merged route, the converter, llama-quantize and llama-perplexity."""
    from lora_quant_choice import find_perplexity

    if route != "merged":
        return "quantize auto: the merged route only (an adapter is applied to its Ollama base unquantised)"
    if llama.convert_hf is None or llama.quantize is None or find_perplexity(llama.quantize) is None:
        return ("quantize auto needs llama.cpp's convert_hf_to_gguf.py, llama-quantize and llama-perplexity (a "
                "llama.cpp clone with its build: set LLAMA_CPP_DIR); nothing is installed")
    return ""


def merge_trusted(run_dir: Path, base: str | None) -> bool:
    """UNS-23: the merge runs the base model's own code only for a run trained with it (plan.json) while the owner's
    approval of that exact repository + commit is still active; anything unreadable or missing: no."""
    try:
        job = json.loads((Path(run_dir) / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(job, dict) or job.get("trust_remote_code") is not True or not base:
        return False
    try:
        from engine.security.model_scan import remote_code_trusted
    except ImportError:                                                # not the engine's Python: never trusted
        return False
    return remote_code_trusted(base, job.get("remote_code_approvals"))


def _quantize_refusal(quantize: str, imatrix: bool, route: str, llama: LlamaCpp) -> str:
    """'' when the type can be made here; checked against the installed llama-quantize for the UNS-7 types."""
    if quantize == AUTO:
        return _auto_refusal(route, llama)
    if quantize and quantize not in QUANTS:
        return f"quantize {quantize}: one of {', '.join(QUANTS)}"
    if imatrix and route != "merged":
        return "imatrix: the merged route only (an adapter is applied to its Ollama base unquantised)"
    if not imatrix and (not quantize or quantize in OLLAMA_QUANTS or route != "merged"):
        return ""
    if llama.convert_hf is None or llama.quantize is None:
        return (f"{'imatrix' if imatrix else quantize} needs llama.cpp's convert_hf_to_gguf.py and llama-quantize "
                "(a llama.cpp clone with its build: set LLAMA_CPP_DIR); nothing is installed")
    listed = installed_types(llama.quantize)
    if quantize and quantize not in listed:
        return f"quantize {quantize}: the installed llama-quantize offers {', '.join(listed) or 'none of them'}"
    return ""


def plan_export(adapter_dir: Path, route: str = "adapter", ollama_base: str = "", name: str = "", quantize: str = "",
                python: str = sys.executable, base_model: str | None = None, llama: LlamaCpp | None = None,
                llamacpp_binary: str = "", checkpoint: str = "", imatrix: bool = False, calibration: str = "",
                offload: dict | None = None, perplexity_text: str = "", quant_margin: float | None = None,
                quant_types: tuple[str, ...] = (), rounding: str = "auto") -> ExportPlan:
    """The export's Modelfile, commands, estimates and notes; .refusal says why it cannot be done (nothing runs)."""
    adapter = Path(adapter_dir).expanduser().resolve()
    if adapter.parent.name == "checkpoints" and not checkpoint:     # a checkpoint folder named directly
        adapter, checkpoint = adapter.parent.parent / "adapter", adapter.name
    whole = adapter.parent / "model"                                # FEAT-14: a full fine-tuning's model
    if not (adapter / "adapter_config.json").is_file() and (whole / "config.json").is_file():
        adapter = whole
    route = str(route or "adapter").lower()
    quantize = str(quantize or "").upper()
    folder = adapter.parent / EXPORT_DIR
    default = re.sub(r"[^a-z0-9._-]+", "-", (ollama_base or adapter.parent.name).lower()) + "-carlegid-lora"
    plan = ExportPlan(route=route, name=ollama_name(name or default), folder=str(folder), state=str(folder / STATE))
    llama = llama if llama is not None else find_llamacpp(llamacpp_binary)
    plan.llama_cpp = llama.to_dict()
    source, run_dir = _source(plan, adapter, checkpoint)
    if plan.refusal:
        return plan
    full = not (source / "adapter_config.json").is_file() and (source / "config.json").is_file()   # FEAT-14
    if full and route == "adapter":
        route = plan.route = "merged"                                  # a whole model has no adapter to apply
        plan.notes.append("a fully fine-tuned model has no adapter: exported whole (the merged route, no merge)")
    if not full and not (source / "adapter_config.json").is_file():
        plan.refusal = f"{source}: not a LoRA adapter folder (adapter_config.json missing)"
    elif route not in ROUTES:
        plan.refusal = f"route {route}: one of {', '.join(ROUTES)}"
    elif refusal := _quantize_refusal(quantize, imatrix, route, llama):
        plan.refusal = refusal
    elif route == "nvfp4" and (quantize or imatrix):
        plan.refusal = "quantize and imatrix are GGUF options: the nvfp4 route has its own 4-bit format"
    elif rounding not in ROUNDINGS:
        plan.refusal = f"rounding {rounding}: one of {', '.join(ROUNDINGS)}"
    else:
        base = str(source) if full else (str(Path(base_model).expanduser().resolve()) if base_model
                                         else adapter_base(source))
        if route == "adapter":
            _adapter_route(plan, source, ollama_base, quantize, python, base, llama)
            return plan
        if route == "nvfp4":
            _nvfp4_route(plan, source, python, base, full, merge_trusted(run_dir, base))
            return plan
        matrix = None
        if quantize == AUTO:
            from lora_quant_choice import candidate_types
            choice = _quant_choice(run_dir, Path(plan.folder), perplexity_text, quant_margin,
                                   candidate_types(installed_types(llama.quantize), list(quant_types) or None))
            if choice.get("refusal"):
                plan.refusal = choice["refusal"]
                return plan
            plan.quant_choice = choice["public"]
            plan._perplexity_text = choice["text"]                     # written by write_plan, never in the plan
        if imatrix and base and Path(base).is_dir():
            matrix = plan_step(run_dir, Path(plan.folder), source, base, "Q4_K_M" if quantize == AUTO else quantize,
                               calibration, offload, llama.quantize, weights_mb(Path(base)))
            if matrix.get("refusal"):
                plan.refusal = matrix["refusal"]
                return plan
            plan.imatrix = {**matrix["public"], **({"type": "auto"} if quantize == AUTO else {})}
            plan._calibration = matrix["calibration"]                  # written by write_plan, never in the plan
        _merged_route(plan, source, ollama_base, quantize, python, base, llama, matrix, merged_already=full,
                      trusted=merge_trusted(run_dir, base), rounding=rounding)
    return plan


def write_plan(plan: ExportPlan) -> None:
    """The Modelfile and export.json (status planned); an imatrix's calibration text from the training data."""
    from lora_calibration import write_text

    for text in (getattr(plan, "_calibration", None), getattr(plan, "_perplexity_text", None)):
        if text is not None:
            write_text(text)
    if plan.outputs.get("modelfile"):                                  # the nvfp4 route has none (FEAT-16)
        Path(plan.outputs["modelfile"]).parent.mkdir(parents=True, exist_ok=True)
        Path(plan.outputs["modelfile"]).write_text(plan.modelfile, encoding="utf-8")
    write_state(plan, "planned")


def write_state(plan: ExportPlan, status: str, **extra) -> dict:
    state = {**plan.to_dict(), "status": status, "updated": time.time(), **extra}
    path = Path(plan.state)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(state, indent=1), encoding="utf-8")
    temporary.replace(path)
    return state


def run_export(plan: ExportPlan, runner: Callable[[list[str]], int] | None = None) -> int:
    """Runs the commands in order in the plan's folder; stops at the first failure (export.json says where)."""
    runner = runner or (lambda command: subprocess.run(command, cwd=plan.folder).returncode)
    for index, command in enumerate(plan.commands):
        write_state(plan, "running", step=index, step_label=plan.steps[index])
        print("$ " + plan.command_lines()[index], flush=True)
        if runner(command) != 0:
            write_state(plan, "failed", step=index, step_label=plan.steps[index])
            print(f"Command failed ({plan.steps[index]}): stopped", file=sys.stderr)
            return 1
    write_state(plan, "finished", step=len(plan.commands))
    return 0


def export_ollama(adapter_dir: Path, ollama_base: str, name: str | None, run: bool, python: str,
                  base_model: str | None = None, llamacpp_binary: str = "",
                  runner: Callable[[list[str]], int] | None = None, route: str = "adapter", quantize: str = "",
                  checkpoint: str = "", imatrix: bool = False, calibration: str = "", rounding: str = "auto",
                  offload: dict | None = None, perplexity_text: str = "", quant_margin: float | None = None) -> int:
    """The command line's export: plan, Modelfile, commands printed; run only with `run` (rounding: the merge's)."""
    plan = plan_export(adapter_dir, route, ollama_base or "", name or "", quantize, python, base_model,
                       llamacpp_binary=llamacpp_binary, checkpoint=checkpoint, imatrix=imatrix,
                       calibration=calibration, offload=offload, perplexity_text=perplexity_text,
                       quant_margin=quant_margin, rounding=rounding)
    if plan.refusal:
        print(plan.refusal, file=sys.stderr)
        return 2
    write_plan(plan)
    nvfp4 = plan.route == "nvfp4"
    print(f"NVFP4 folder: {plan.outputs['nvfp4']}" if nvfp4 else f"Modelfile written: {plan.outputs['modelfile']}")
    print(f"Estimated: {plan.disk_mb / 1024:.1f} GB of disk" + (f", {plan.ram_mb / 1024:.1f} GB of RAM for the merge"
                                                               if plan.ram_mb else ""))
    for note in plan.notes:
        print(f"NOTE: {note}")
    if not run:
        print("Commands (run them yourself, or add --run):")
        for line in plan.command_lines():
            print("  " + line)
        return 0
    if shutil.which("ollama") is None and runner is None and not nvfp4:
        print("ollama is not on the PATH", file=sys.stderr)
        return 2
    code = run_export(plan, runner)
    if code == 0 and nvfp4:
        print(f"NVFP4 folder written: {plan.outputs['nvfp4']} (serve it: vllm serve {plan.outputs['nvfp4']})")
    elif code == 0:
        print(f"Ollama model created: {plan.name}. Measure it: python scripts/bench/run_coding_bench.py --suite v2 "
              f"--model {plan.name}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
