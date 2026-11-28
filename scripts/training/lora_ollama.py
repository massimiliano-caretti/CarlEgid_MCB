"""
The Ollama side of train_lora.py: where llama.cpp's converters are (detected, never installed), the adapter route's
Modelfile and commands (lora_export.py plans both routes and runs them, only on request).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

QUANTIZE_BINARY = "llama-quantize.exe" if sys.platform == "win32" else "llama-quantize"


@dataclass
class LlamaCpp:
    """What of llama.cpp this computer has (None = not found)."""
    root: Path | None = None
    convert_lora: Path | None = None            # convert_lora_to_gguf.py: a PEFT adapter -> a GGUF adapter
    convert_hf: Path | None = None              # convert_hf_to_gguf.py: a Hugging Face folder -> a GGUF model
    quantize: Path | None = None                # llama-quantize: f16 GGUF -> Q4_K_M / Q5_K_M / Q6_K / Q8_0

    def to_dict(self) -> dict:
        return {key: str(value) if value else None for key, value in self.__dict__.items()}


def _roots(llamacpp_binary: str) -> list[Path]:
    """$LLAMA_CPP_DIR, the folders above llamacpp.binary / llama-server, ~/llama.cpp and two usual clones."""
    roots: list[Path] = []
    if os.environ.get("LLAMA_CPP_DIR"):
        roots.append(Path(os.path.expanduser(os.environ["LLAMA_CPP_DIR"])))
    for binary in (llamacpp_binary, shutil.which("llama-server") or ""):
        if binary:
            path = Path(os.path.expanduser(binary)).resolve()
            roots += list(path.parents)[:4]                     # build/bin/llama-server -> the repository root
    return roots + [Path.home() / "llama.cpp", Path.home() / "src" / "llama.cpp", Path.home() / "git" / "llama.cpp"]


def find_llamacpp(llamacpp_binary: str = "") -> LlamaCpp:
    found = LlamaCpp()
    for root in _roots(llamacpp_binary):
        for attribute, script in (("convert_lora", "convert_lora_to_gguf.py"), ("convert_hf", "convert_hf_to_gguf.py")):
            if getattr(found, attribute) is None and (root / script).is_file():
                setattr(found, attribute, root / script)
                found.root = found.root or root
        if found.quantize is None:
            found.quantize = next((root / sub / QUANTIZE_BINARY for sub in ("build/bin", "bin", ".")
                                   if (root / sub / QUANTIZE_BINARY).is_file()), None)
    if found.quantize is None and shutil.which(QUANTIZE_BINARY):
        found.quantize = Path(shutil.which(QUANTIZE_BINARY))
    return found


def find_converter(llamacpp_binary: str = "") -> Path | None:
    """llama.cpp's convert_lora_to_gguf.py (find_llamacpp)."""
    return find_llamacpp(llamacpp_binary).convert_lora


def ollama_steps(adapter_dir: Path, ollama_base: str, name: str, converter: Path | None, python: str,
                 base_model: str | None, out_dir: Path | None = None) -> tuple[str, list[list[str]], list[str]]:
    """The adapter route: (Modelfile text, commands to run, notes); out_dir holds the files (default: the adapter's)."""
    notes: list[str] = []
    commands: list[list[str]] = []
    out_dir = Path(out_dir) if out_dir is not None else adapter_dir
    if converter is not None and base_model:
        gguf = out_dir / "adapter.gguf"
        commands.append([python, str(converter), "--base", base_model, "--outfile", str(gguf), str(adapter_dir)])
        modelfile = f"FROM {ollama_base}\nADAPTER ./adapter.gguf\n"
    else:
        modelfile = f"FROM {ollama_base}\nADAPTER {adapter_dir}\n"
        if converter is None:
            notes.append("llama.cpp's convert_lora_to_gguf.py was not found: the Modelfile points at the safetensors "
                         "adapter, which Ollama imports directly only for some architectures (Llama, Mistral, Gemma). "
                         "For a GGUF adapter: git clone https://github.com/ggml-org/llama.cpp && "
                         "pip install -r llama.cpp/requirements.txt, then run this again (or set LLAMA_CPP_DIR).")
        else:
            notes.append("the base model folder is unknown (adapter_config.json base_model_name_or_path): pass "
                         "--base-model to convert the adapter to GGUF")
    commands.append(["ollama", "create", name, "-f", str(out_dir / "Modelfile")])
    notes.append(f"{ollama_base} must be built from the same base weights the adapter was trained on.")
    return modelfile, commands, notes


def _quote(part: str) -> str:
    return part if re.fullmatch(r"[\w./:=@+-]+", part) else "'" + part.replace("'", "'\\''") + "'"
