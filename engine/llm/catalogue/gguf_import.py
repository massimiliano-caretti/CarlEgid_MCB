"""
The GGUF files of the models folder seen as Ollama imports: which file is a model (not a vision projector, a LoRA
adapter or a draft), whether its folder is already an Ollama model, and the Modelfile `ollama create` reads.

The Modelfile is written next to the GGUF, never in the system temp folder: the snap `ollama` CLI has its own
private /tmp and answered "no Modelfile or safetensors files found" for a file written there (measured 2026-11-24).
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

MODELFILE_NAME = "Modelfile.carlegid"
MODELFILE_MARK = "# Written by CarlEgid for `ollama create`; removed once the import is done"
# Diffusion GGUFs (e.g. Wan2.2) are not LLMs: recognised by name
DIFFUSION_TAGS = ("wan", "flux", "unet", "i2v", "t2v")
# A vision projector, a LoRA adapter or a speculative draft is no model of its own (names and the header's
# general.type / general.architecture, as llama.cpp's converters write them)
PROJECTOR_TAG = "mmproj"
NOT_MODEL_TAGS = ("lora", "adapter", "draft", "dflash")
NOT_MODEL_PREFIXES = ("mtp-",)
NOT_MODEL_TYPES = ("mmproj", "adapter")
NOT_MODEL_ARCHS = ("clip", "dflash")
# Files in a model folder that name the Ollama model made from it: the tag written by SPOSTA_OLLAMA.sh, a Modelfile
# of the owner, the `ollama show --modelfile` copy (its "# FROM <tag>" hint)
TAG_FILE = ".ollama_model"
MODELFILE_NAMES = ("Modelfile", "Modelfile.txt")
FROM_LINE = re.compile(r"^#?\s*FROM\s+(\S+)\s*$", re.IGNORECASE)
# The RENDERER / PARSER Ollama needs for thinking and tool calls (without them a bare template is used). Names as in
# Ollama v0.40.15, model/renderers/renderer.go (rendererForName) and model/parsers/parsers.go (ParserForName); the
# official qwen3.5 and qwen3-vl Modelfiles use the same name for both. Only families recognised with certainty:
# any other GGUF keeps its own chat template.
QWEN35 = re.compile(r"qwen[-_ ]?3[._-]?5(?!\d)")
SAFE_NAME = re.compile(r"^[a-z0-9][a-z0-9.\-]*$")


# --------------------------------------------------------------------------- #
# Which GGUF is a model
# --------------------------------------------------------------------------- #

@lru_cache(maxsize=256)
def _cached_meta(path: str, size: int, mtime_ns: int) -> dict:
    # lazy: the llamacpp package imports the model registry (engine/llm/context/context_plan.py)
    from engine.llm.backends.llamacpp.gguf_header import read_general
    try:
        return read_general(path)
    except (OSError, ValueError) as exc:            # a truncated or foreign file: judged by its name only
        logger.debug("GGUF header of %s not read: %s", path, exc)
        return {}


def gguf_meta(path: Path) -> dict:
    """The header's general keys (read once per file version; {} when unreadable)."""
    try:
        stat = path.stat()
    except OSError:
        return {}
    return _cached_meta(str(path), stat.st_size, stat.st_mtime_ns)


def is_projector(path: Path) -> bool:
    meta = gguf_meta(path)
    return (PROJECTOR_TAG in path.name.lower() or meta.get("general.type") == "mmproj"
            or meta.get("general.architecture") == "clip")


def is_model(path: Path) -> bool:
    """A language model GGUF: not diffusion, projector, adapter or draft."""
    name = path.name.lower()
    if any(tag in name for tag in DIFFUSION_TAGS + NOT_MODEL_TAGS) or name.startswith(NOT_MODEL_PREFIXES):
        return False
    if is_projector(path):
        return False
    meta = gguf_meta(path)
    return (meta.get("general.type") not in NOT_MODEL_TYPES and "adapter.type" not in meta
            and meta.get("general.architecture") not in NOT_MODEL_ARCHS)


def projector_for(model: Path) -> Path | None:
    """The vision projector beside a model, if its folder holds one."""
    found = sorted(path for path in model.parent.glob("*.gguf") if path != model and is_projector(path))
    return found[0] if found else None


# --------------------------------------------------------------------------- #
# A folder Ollama already has
# --------------------------------------------------------------------------- #

def _is_tag(value: str) -> bool:
    return bool(value) and "/" not in value and "\\" not in value and not value.lower().endswith(".gguf") \
        and not value.startswith((".", "~", "@"))


def folder_tags(folder: Path) -> set[str]:
    """The Ollama model names a folder declares (tag file, a Modelfile's FROM <tag>)."""
    tags: set[str] = set()
    try:
        tag = (folder / TAG_FILE).read_text(encoding="utf-8").strip()
        if _is_tag(tag):
            tags.add(tag)
    except OSError:
        pass
    for name in MODELFILE_NAMES:
        try:
            lines = (folder / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = FROM_LINE.match(line.strip())
            if match and _is_tag(match.group(1)):
                tags.add(match.group(1))
    return tags


def known_to_ollama(folder: Path, known_names: set[str]) -> bool:
    """True when a model this folder names is already in Ollama (an import would be a second copy)."""
    return any(tag in known_names or f"{tag}:latest" in known_names for tag in folder_tags(folder))


# --------------------------------------------------------------------------- #
# The Modelfile
# --------------------------------------------------------------------------- #

def ollama_renderer(meta: dict, label: str) -> str | None:
    """Ollama's renderer (= parser) name for a GGUF, None when the family is not recognised with certainty."""
    arch = str(meta.get("general.architecture") or "")
    text = " ".join([label] + [str(meta.get(key) or "") for key in
                               ("general.name", "general.basename", "general.base_model.0.name")]).lower()
    if arch in ("qwen35", "qwen35moe") and QWEN35.search(text):
        return "qwen3.5"
    if arch in ("qwen3vl", "qwen3vlmoe"):
        return "qwen3-vl-thinking" if "thinking" in text else "qwen3-vl-instruct" if "instruct" in text else None
    if arch in ("qwen3", "qwen3moe") and "coder" in text:
        return "qwen3-coder"
    return None


def _manifest(gguf_path: Path) -> dict:
    path = gguf_path.parent / "model.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def build_modelfile(gguf_path: Path, projector: Path | None = None) -> str:
    """The Modelfile of an import: the model, its projector, the family's renderer / parser, model.yaml parameters."""
    meta, manifest = gguf_meta(gguf_path), _manifest(gguf_path)
    lines = [MODELFILE_MARK, f"FROM {gguf_path}"] + ([f"FROM {projector}"] if projector else [])
    renderer = ollama_renderer(meta, f"{gguf_path.parent.name} {gguf_path.stem}")
    for key, command in (("renderer", "RENDERER"), ("parser", "PARSER")):
        value = str(manifest.get(key) or renderer or "")    # model.yaml may name them itself
        if SAFE_NAME.match(value):
            lines.append(f"{command} {value}")
    for key, value in (manifest.get("generation_defaults") or {}).items():
        if key == "stop":
            lines += [f'PARAMETER stop "{s}"' for s in value]
        else:
            lines.append(f"PARAMETER {key} {value}")
    if manifest.get("default_context"):
        lines.append(f"PARAMETER num_ctx {manifest['default_context']}")
    return "\n".join(lines) + "\n"


def _is_ours(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return handle.readline().rstrip("\n") == MODELFILE_MARK
    except OSError:
        return False


def write_modelfile(folder: Path, text: str) -> Path:
    """Writes the Modelfile in the model's folder, never over a file CarlEgid did not write."""
    path, number = folder / MODELFILE_NAME, 1
    while path.exists() and not _is_ours(path):
        path, number = folder / f"{MODELFILE_NAME}.{number}", number + 1
    path.write_text(text, encoding="utf-8")
    return path


def remove_modelfile(path: Path) -> None:
    if _is_ours(path):
        path.unlink(missing_ok=True)
