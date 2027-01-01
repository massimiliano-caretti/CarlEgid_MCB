"""
The plan of a one-time conversion, shown to the owner BEFORE anything runs (the consent dialog): the route, the exact
commands, where the output goes, its size, the disk it needs and has, how long it should take, and what is missing.

Routes:
    gguf     convert_hf_to_gguf.py -> <models_dir>/<folder>-GGUF/<folder>-<type>.gguf (f16 / bf16 / q8_0 directly;
             Q4_K_M ... through an f16 GGUF and llama-quantize, the f16 one kept beside it). The GGUF is then imported
             into Ollama in one click, or served by CarlEgid's llama-server (llamacpp.local_models)
    ollama   `ollama create <name> -f Modelfile` with FROM <folder> (Ollama reads the safetensors itself; --quantize
             for q8_0 / q4_K_M), when there is no converter. The Modelfile goes in the -GGUF folder, never the source

Sizes come from the exact parameter count of the safetensors headers (hf_folder.py) times the bytes per weight of
the type; the time from the throughput of the previous conversions on this computer (speeds.json, learnt per
route and for llama-quantize apart), else a cautious default. The source folder is never written: its -GGUF sibling
holds everything new.
`token` binds the consent to this exact plan: a convert request must carry it.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.llm.loaders.hf_folder import OUTPUT_SUFFIX, HfFolder
from engine.llm.loaders.tools import OLLAMA_ARCHITECTURES, ConversionTools

GGUF, OLLAMA = "gguf", "ollama"
DIRECT_TYPES = ("f16", "bf16", "q8_0")                  # convert_hf_to_gguf.py --outtype
OLLAMA_TYPES = ("f16", "q8_0", "q4_K_M")                # ollama create --quantize (f16 = as it is)
BYTES_PER_WEIGHT = {"f32": 4.0, "f16": 2.0, "bf16": 2.0, "q8_0": 34 / 32, "Q8_0": 34 / 32, "Q6_K": 6.5625 / 8,
                    "Q5_K_M": 5.69 / 8, "Q5_K_S": 5.54 / 8, "Q4_K_M": 4.89 / 8, "q4_K_M": 4.89 / 8, "Q4_K_S": 4.58 / 8,
                    "Q3_K_M": 3.91 / 8, "Q2_K": 3.0 / 8, "IQ4_XS": 4.25 / 8}
DEFAULT_MB_S = {GGUF: 80.0, "quantize": 60.0, OLLAMA: 80.0}   # cautious: a laptop disk, the CPU busy with a chat
DISK_MARGIN = 2 * 1024 ** 3                             # left free after the conversion
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def output_dir(folder: HfFolder) -> Path:
    source = Path(folder.path)
    return source.parent / f"{source.name}{OUTPUT_SUFFIX}"


def output_file(folder: HfFolder, kind: str) -> Path:
    return output_dir(folder) / f"{SAFE_NAME.sub('-', folder.name)}-{kind}.gguf"


def ollama_name(folder: HfFolder, kind: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", folder.name.lower()).strip("-") + f"-{kind.lower()}:local"


def estimate_bytes(folder: HfFolder, kind: str) -> int:
    per = BYTES_PER_WEIGHT.get(kind) or BYTES_PER_WEIGHT.get(kind.upper(), 2.0)
    return int(folder.parameter_count * per) + 16 * 1024 ** 2          # + header, tokenizer, metadata


def read_speeds(path: Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {key: float(value) for key, value in data.items() if isinstance(value, (int, float)) and value > 0} \
        if isinstance(data, dict) else {}


def _seconds(moved: int, speed_mb_s: float) -> int:
    return int(moved / (speed_mb_s * 1024 ** 2)) + 5


def types_for(route: str, tools: ConversionTools) -> list[str]:
    if route == OLLAMA:
        return list(OLLAMA_TYPES)
    direct = {kind.lower() for kind in DIRECT_TYPES}             # llama-quantize's Q8_0 is the converter's q8_0
    return list(DIRECT_TYPES) + [kind for kind in tools.quantize_types if kind.lower() not in direct]


def _problems(folder: HfFolder, tools: ConversionTools, route: str, kind: str) -> list[str]:
    found = [folder.problem] if folder.problem else []          # a msg() of hf_folder.inspect
    if folder.mlx_quantized:
        found.append(msg("MLX-quantised weights: only MLX can run this folder (no GGUF converter reads them)"))
    if route == GGUF:
        if not tools.converter:
            found.append(msg("llama.cpp's convert_hf_to_gguf.py was not found: point model_folders.converter at a "
                             "llama.cpp source checkout (CarlEgid never downloads it)"))
        elif tools.architectures is not None and folder.architecture not in tools.architectures:
            found.append(msg("This converter does not know the {architecture} architecture",
                             architecture=folder.architecture or "?"))
        if tools.converter and not tools.python:
            found.append(msg("No Python here has torch, transformers and gguf for the converter: set "
                             "model_folders.converter_python"))
        if kind not in DIRECT_TYPES and not tools.quantize:
            found.append(msg("{type} needs llama-quantize, which was not found", type=kind))
        elif kind not in DIRECT_TYPES and tools.quantize_types and kind not in tools.quantize_types:
            found.append(msg("This llama-quantize does not list {type}", type=kind))
    elif route == OLLAMA:
        if not tools.ollama:
            found.append(msg("The ollama command was not found"))
        if kind not in OLLAMA_TYPES:
            found.append(msg("ollama create makes {types} only", types=", ".join(OLLAMA_TYPES)))
    else:
        found.append(msg("Unknown route {route}", route=route))
    return found


def _commands(folder: HfFolder, tools: ConversionTools, route: str, kind: str) -> tuple[list[list[str]], list[str]]:
    """(commands, outputs). The outputs are written as <file>.partial and renamed only when complete."""
    if route == OLLAMA:
        modelfile = output_dir(folder) / "Modelfile.carlegid"
        command = [tools.ollama or "ollama", "create", ollama_name(folder, kind), "-f", str(modelfile)]
        if kind != "f16":
            command += ["--quantize", kind]
        return [command], []
    direct = kind if kind in DIRECT_TYPES else "f16"
    first = output_file(folder, direct)
    commands = [[tools.python or "python", tools.converter or "convert_hf_to_gguf.py", folder.path,
                 "--outfile", f"{first}.partial", "--outtype", direct]]
    outputs = [str(first)]
    if kind not in DIRECT_TYPES:
        final = output_file(folder, kind)
        commands.append([tools.quantize or "llama-quantize", str(first), f"{final}.partial", kind])
        outputs.append(str(final))
    return commands, outputs


def make_plan(folder: HfFolder, tools: ConversionTools, route: str, kind: str, speeds: dict[str, float] | None = None,
              disk_free: int | None = None) -> dict[str, Any]:
    speeds = speeds or {}
    commands, outputs = _commands(folder, tools, route, kind)
    problems = _problems(folder, tools, route, kind)
    sizes = {path: estimate_bytes(folder, Path(path).stem.rsplit("-", 1)[-1]) for path in outputs}
    final_bytes = estimate_bytes(folder, kind)
    needed = sum(sizes.values()) if route == GGUF else final_bytes
    if route == GGUF:
        seconds = _seconds(folder.weights_bytes + sizes[outputs[0]], speeds.get(GGUF, DEFAULT_MB_S[GGUF]))
        if len(outputs) > 1:
            seconds += _seconds(sizes[outputs[0]] + sizes[outputs[1]], speeds.get("quantize", DEFAULT_MB_S["quantize"]))
    else:
        seconds = _seconds(folder.weights_bytes + final_bytes, speeds.get(OLLAMA, DEFAULT_MB_S[OLLAMA]))
    if disk_free is None:
        try:
            disk_free = shutil.disk_usage(Path(folder.path).parent).free
        except OSError:
            disk_free = 0
    if disk_free and needed + DISK_MARGIN > disk_free:
        problems.append(msg("Not enough free disk: about {needed} GB needed (+2 GB kept free), {free} GB free",
                            needed=f"{needed / 1024 ** 3:.1f}", free=f"{disk_free / 1024 ** 3:.1f}"))
    existing = [path for path in outputs if Path(path).exists()]
    if existing:
        problems.append(msg("Already converted: {file}", file=Path(existing[-1]).name))
    notes = []
    if route == OLLAMA and folder.architecture not in OLLAMA_ARCHITECTURES:
        notes.append(msg("Ollama does not document {architecture} for a safetensors import: it may refuse it",
                         architecture=folder.architecture or "?"))
    if route == GGUF and len(outputs) > 1:
        notes.append(msg("The f16 GGUF ({size} GB) stays beside the {type} one", size=f"{sizes[outputs[0]] / 1024 ** 3:.1f}",
                         type=kind))
    plan = {"folder": folder.name, "source": folder.path, "route": route, "type": kind, "commands": commands,
            "outputs": outputs, "output_dir": str(output_dir(folder)), "output_bytes": final_bytes,
            "disk_needed": needed, "disk_free": disk_free, "seconds": seconds,
            "measured_speed": route in speeds, "parameters": folder.parameter_count, "source_bytes": folder.weights_bytes,
            "source_dtype": folder.dtype, "architecture": folder.architecture, "problems": problems, "notes": notes,
            "ollama_name": ollama_name(folder, kind) if route == OLLAMA else None}
    plan["token"] = hashlib.sha256(json.dumps([folder.path, route, kind, commands, outputs, final_bytes],
                                              sort_keys=True).encode()).hexdigest()[:24]
    return plan


__all__ = ["BYTES_PER_WEIGHT", "DIRECT_TYPES", "GGUF", "OLLAMA", "OLLAMA_TYPES", "estimate_bytes", "make_plan",
           "ollama_name", "output_dir", "output_file", "read_speeds", "types_for"]
