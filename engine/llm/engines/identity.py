"""
The identity of a model's weights across engines: the same weights are served by several engines only when they read
the SAME file.

  an Ollama model             its GGUF is a blob of Ollama's store (/api/show: the Modelfile's FROM), whose name
                              carries its sha256 ("sha256-<hex>"); llama.cpp reads that very file
  a llamacpp.local_models     the GGUF named in the settings (a file of the models folder, ~/00_MODELLI_LLM)
  a colibrì import            a .colibri folder made by `coli import <gguf>`: its gguf.json ("format":
                              "colibri-gguf-v1") names the GGUF it was made from and its size
  a vLLM model                a Hugging Face folder (safetensors / compressed-tensors): never a GGUF, so never "the
                              same weights" as any of the above

Two GGUFs are the same weights when they are the same file (real path) or have the same size AND the same quick
fingerprint (sha256 of the size, the first and the last MiB: the header names every tensor and its quantisation type,
so another quantisation of the same model always differs). A whole-file hash of a 20 GB file would take minutes; the
fingerprint reads 2 MiB and is cached per (path, size, mtime). Nothing here runs at start-up.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

EDGE_BYTES = 1 << 20                     # the fingerprint reads this much at the start and at the end of the file
COLIBRI_FORMAT = "colibri-gguf-v1"
COLIBRI_SUFFIX = ".colibri"
BLOB_NAME = re.compile(r"sha256[-:]([0-9a-f]{64})$")
_fingerprints: dict[tuple[str, int, int], str] = {}


@dataclass(frozen=True)
class Weights:
    """One GGUF file of weights."""
    path: str                            # its real path
    size: int                            # bytes
    digest: str = ""                     # "sha256:<hex>" when the file name carries it (an Ollama blob)

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size, "digest": self.digest}


@dataclass(frozen=True)
class ColibriImport:
    """A .colibri folder and the GGUF it was imported from."""
    folder: str
    model_id: str                        # the name colibrì serves it as (--model-id)
    weights: Weights | None              # None: its gguf.json is missing, unreadable or of an unknown format


def weights_of_file(path: str | os.PathLike | None) -> Weights | None:
    """The weights of a readable GGUF file (None: no path, not a file, unreadable)."""
    if not path:
        return None
    try:
        real = os.path.realpath(os.path.expanduser(str(path)))
        stat = os.stat(real)
    except OSError:
        return None
    if not os.path.isfile(real):
        return None
    found = BLOB_NAME.search(os.path.basename(real))
    return Weights(path=real, size=int(stat.st_size), digest=f"sha256:{found.group(1)}" if found else "")


def fingerprint(weights: Weights) -> str:
    """sha256 of the size, the first and the last EDGE_BYTES of the file ("" when it cannot be read); cached."""
    try:
        stat = os.stat(weights.path)
    except OSError:
        return ""
    key = (weights.path, int(stat.st_size), int(stat.st_mtime_ns))
    if key in _fingerprints:
        return _fingerprints[key]
    digest = hashlib.sha256(str(stat.st_size).encode())
    try:
        with open(weights.path, "rb") as handle:
            digest.update(handle.read(EDGE_BYTES))
            if stat.st_size > 2 * EDGE_BYTES:
                handle.seek(-EDGE_BYTES, os.SEEK_END)
                digest.update(handle.read(EDGE_BYTES))
    except OSError as exc:
        logger.debug("Fingerprint of %s not read: %s", weights.path, exc)
        return ""
    _fingerprints[key] = digest.hexdigest()
    return _fingerprints[key]


def same_weights(first: Weights | None, second: Weights | None) -> bool:
    """The same file, or the same bytes as far as size + digest / fingerprint can tell; never across sizes."""
    if first is None or second is None:
        return False
    if first.path == second.path:
        return True
    if first.size != second.size:
        return False                     # another quantisation (or another model): never the same
    if first.digest and second.digest:
        return first.digest == second.digest
    one, other = fingerprint(first), fingerprint(second)
    return bool(one) and one == other


def colibri_import(folder: str | os.PathLike, model_id: str = "") -> ColibriImport | None:
    """A .colibri folder (its gguf.json read; None when `folder` is not a directory)."""
    path = Path(os.path.expanduser(str(folder)))
    if not path.is_dir():
        return None
    name = model_id or path.name.removesuffix(COLIBRI_SUFFIX)
    try:
        meta = json.loads((path / "gguf.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ColibriImport(folder=str(path), model_id=name, weights=None)
    weights = None
    if isinstance(meta, dict) and meta.get("format") == COLIBRI_FORMAT and int(meta.get("parts") or 1) == 1:
        weights = weights_of_file(meta.get("gguf"))
        if weights is not None and meta.get("size") and int(meta["size"]) != weights.size:
            weights = None               # the GGUF changed since the import: not the imported weights any more
    return ColibriImport(folder=str(path), model_id=name, weights=weights)


def colibri_imports(model_path: str, model_id: str = "") -> list[ColibriImport]:
    """remote_models.colibri.model_path: one .colibri folder (named model_id when set), or a folder of them."""
    if not model_path:
        return []
    root = Path(os.path.expanduser(model_path))
    if (root / "gguf.json").is_file() or root.name.endswith(COLIBRI_SUFFIX):
        found = colibri_import(root, model_id)
        return [found] if found is not None else []
    try:
        children = sorted(child for child in root.iterdir() if child.name.endswith(COLIBRI_SUFFIX))
    except OSError:
        return []
    return [found for child in children if (found := colibri_import(child)) is not None]


def hf_folder(model_path: str) -> bool:
    """A Hugging Face model folder vLLM can read (config.json beside safetensors weights)."""
    root = Path(os.path.expanduser(model_path or ""))
    if not model_path or not (root / "config.json").is_file():
        return False
    try:
        return any(child.suffix == ".safetensors" for child in root.iterdir())
    except OSError:
        return False


def served_id(model_path: str, model_id: str = "") -> str:
    """The name a server serves a folder as: model_id, else the folder's name (".colibri" left out)."""
    return model_id or Path(os.path.expanduser(model_path or "")).name.removesuffix(COLIBRI_SUFFIX)


async def ollama_weights(ollama: Any, model: str, shown: dict | None = None) -> Weights | None:
    """The GGUF of an Ollama model (its blob, from /api/show), None when it cannot be read."""
    from engine.llm.backends.llamacpp.profile import gguf_path_from_show

    try:
        shown = shown if shown is not None else await ollama.show_model(model)
    except Exception as exc:                            # Ollama down, model gone: not known
        logger.debug("Weights of %s not read: %s", model, exc)
        return None
    return weights_of_file(gguf_path_from_show(shown or {}))


__all__ = ["COLIBRI_FORMAT", "ColibriImport", "EDGE_BYTES", "Weights", "colibri_import", "colibri_imports",
           "fingerprint", "hf_folder", "ollama_weights", "same_weights", "served_id", "weights_of_file"]
