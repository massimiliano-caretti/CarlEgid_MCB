"""
What this computer has to turn a Hugging Face folder into a GGUF, found by looking (never installed, never downloaded):

    converter         llama.cpp's convert_hf_to_gguf.py (model_folders.converter, else the training export's search:
                      $LLAMA_CPP_DIR, the folders above llama-server, ~/llama.cpp: scripts/training/lora_ollama.py)
    architectures     the ones that converter registers (its @ModelBase.register lines, read once per version), so an
                      unsupported folder is said before anything runs
    python            a Python with torch + transformers (+ the gguf package, or the gguf-py folder beside the
                      converter): model_folders.converter_python, else the conda / mamba environments of this computer
    quantize          llama-quantize and the types it lists (Q4_K_M ...), from an f16 GGUF
    ollama            the ollama CLI: `ollama create` imports a safetensors folder by itself for the architectures it
                      documents (the route when there is no converter)
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import sys
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

REGISTER = re.compile(r"@ModelBase\.register\(([^)]*)\)")
QUOTED = re.compile(r"""["']([A-Za-z0-9_]+)["']""")
NEEDED = ("torch", "transformers", "numpy")
# The architectures Ollama documents for a safetensors import (docs/import.md, v0.40): the others may still work
OLLAMA_ARCHITECTURES = ("LlamaForCausalLM", "MistralForCausalLM", "MixtralForCausalLM", "GemmaForCausalLM",
                        "Gemma2ForCausalLM", "Gemma3ForCausalLM", "Gemma3ForConditionalGeneration", "Phi3ForCausalLM")


@dataclass
class ConversionTools:
    converter: str | None = None
    python: str | None = None
    quantize: str | None = None
    quantize_types: list[str] = field(default_factory=list)
    ollama: str | None = None
    architectures: list[str] | None = None          # None = the converter's list was not read

    def to_dict(self) -> dict:
        data = asdict(self)
        data["architectures"] = len(self.architectures) if self.architectures is not None else None
        return data


def _site_packages(python: Path) -> list[Path]:
    prefix = python.parent.parent
    patterns = [prefix / "lib" / "python3*" / "site-packages", prefix / "Lib" / "site-packages"]
    return [Path(site) for pattern in patterns for site in glob.glob(str(pattern))]


def has_modules(python: Path, modules: tuple[str, ...]) -> bool:
    """Cheap filesystem check: every module's folder in one site-packages of that interpreter (nothing imported)."""
    return any(all((site / module).is_dir() for module in modules) for site in _site_packages(python))


def _candidates(current: Path) -> list[Path]:
    prefix = current.parent.parent
    envs = prefix.parent if prefix.parent.name == "envs" else prefix / "envs"
    found = [current] + sorted(envs.glob("*/bin/python")) + sorted(envs.glob("*/python.exe"))
    if prefix.parent.name == "envs":
        found.append(prefix.parent.parent / "bin" / "python")
    return [path for path in found if path.is_file()]


def find_python(converter: str | None, configured: str = "", current: str | None = None) -> str | None:
    """
    The Python for the converter: configured, else one with torch + transformers + numpy and the gguf package (or the
    converter's own gguf-py folder); sentencepiece preferred (many tokenizers need it).
    """
    if configured:
        path = Path(os.path.expanduser(configured))
        return str(path) if path.is_file() else None
    local_gguf = bool(converter) and (Path(converter).parent / "gguf-py").is_dir()
    ranked = []
    for candidate in _candidates(Path(current or sys.executable)):
        if not has_modules(candidate, NEEDED):
            continue
        if not (local_gguf or has_modules(candidate, ("gguf",))):
            continue
        ranked.append((has_modules(candidate, ("sentencepiece",)), has_modules(candidate, ("gguf",)), str(candidate)))
    return max(ranked)[2] if ranked else None


def _sources(converter: str) -> list[Path]:
    """The converter and, in newer llama.cpp, its conversion/ package (one module per family)."""
    script = Path(converter)
    return [script] + sorted((script.parent / "conversion").glob("*.py"))


@lru_cache(maxsize=8)
def _registered(path: str, stamp: tuple) -> tuple[str, ...]:
    names: set[str] = set()
    for source in _sources(path):
        text = source.read_text(encoding="utf-8", errors="replace")
        names.update(name for match in REGISTER.finditer(text) for name in QUOTED.findall(match.group(1)))
    return tuple(sorted(names))


def converter_architectures(converter: str | None) -> list[str] | None:
    if not converter:
        return None
    try:
        stamp = tuple(os.stat(source).st_mtime_ns for source in _sources(converter))
        return list(_registered(converter, stamp))
    except OSError:
        return None


def find_tools(settings: Any, lora: Any = None, *, which=shutil.which,
               server_binary: str | None = None) -> ConversionTools:
    """
    Everything above, looked up now (the panel opens it on demand; nothing at start-up). lora: the training scripts
    as a module (engine/domains/science/mlresearch.load_train_lora, given by the caller): its find_llamacpp and
    installed_types; None = only model_folders.converter and the PATH. server_binary: the llama-server CarlEgid
    itself runs when llamacpp.binary is "" (a release found under ~/.local/opt is on no PATH), so the llama-quantize
    shipped beside it is found too.
    """
    config = getattr(settings, "model_folders", None)
    configured = os.path.expanduser(str(getattr(config, "converter", "") or ""))
    llamacpp = None
    if lora is not None:
        binary = str(getattr(getattr(settings, "llamacpp", None), "binary", "") or "") or str(server_binary or "")
        try:
            llamacpp = lora.find_llamacpp(binary)
        except Exception:                               # a broken search: the converter is not known
            llamacpp = None
    converter = configured if configured and os.path.isfile(configured) else (
        str(llamacpp.convert_hf) if getattr(llamacpp, "convert_hf", None) else None)
    quantize = str(llamacpp.quantize) if getattr(llamacpp, "quantize", None) else which("llama-quantize")
    types: list[str] = []
    if quantize and lora is not None:
        types = list(lora.installed_types(Path(quantize)))
    return ConversionTools(converter=converter,
                           python=find_python(converter, str(getattr(config, "converter_python", "") or "")),
                           quantize=quantize, quantize_types=types, ollama=which("ollama"),
                           architectures=converter_architectures(converter))


__all__ = ["ConversionTools", "OLLAMA_ARCHITECTURES", "converter_architectures", "find_python", "find_tools",
           "has_modules"]
