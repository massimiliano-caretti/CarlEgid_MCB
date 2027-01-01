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
  a Strata run config         strata-<model>.json (`strata launch`): its "args" name the model file (--native or
                              --model; --pack for a pack made from a GGUF) and "model_name" the name it serves. A GGUF
                              (one made with --model-path reads the owner's own file where it is) is compared like any
                              GGUF; a Strata pack (.strata, or --pack) is another file in another quantisation

Two GGUFs are the same weights when they are the same file (real path) or have the same size AND the same quick
fingerprint (sha256 of the size, the first and the last MiB: the header names every tensor and its quantisation type,
so another quantisation of the same model always differs). A whole-file hash of a 20 GB file would take minutes; the
fingerprint reads 2 MiB and is cached per (path, size, mtime). Nothing here runs at start-up.

A twin is the one exception, declared by the owner: a GGUF of llamacpp.local_models with `same_as: <ollama model>` is
another file of that model (e.g. Unsloth's Qwen3.5-9B Q4_K_M with its MTP head for Ollama's qwen3.5:9b, Q4_K_M too).
The owner's word, never a guess: the two files' own names disagree (that Ollama blob calls itself "Source", based on
"Qwen3.5 9B Base"; Unsloth's "Qwen3.5-9B", based on "Qwen3.5 9B") and a fine-tune of the same shape (an uncensored
Qwen3.5-9B) would pass any test of the header. twin_problem checks that its answers are of the same quality.

A Strata pack is the other exception, declared by the owner too (remote_models.strata.same_as: {<Strata model>:
<model>}): another quantisation of the model, so its answers are NOT of the same quality. It is measured and proposed
all the same (the owner asked for it), and pack_note says so in plain words wherever it is offered: a faster measure
of a pack is a change of quality as well as speed, never shown as a speed change alone.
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
STRATA_CONFIG = re.compile(r"^strata-.+\.json$")       # Strata's run configs in its data folder
STRATA_PACK_SUFFIX = ".strata"
STRATA_MODEL_FLAGS = ("--native", "--model")           # the model file of a run config's "args"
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


@dataclass(frozen=True)
class StrataConfig:
    """A Strata run config and the model file it serves."""
    path: str                            # the run config (strata-<model>.json)
    model_id: str                        # the name Strata serves it as (its model_name; "" = not named)
    model_file: str                      # the file its engine reads ("" = none named)
    weights: Weights | None              # that file's (None: missing, unreadable or a folder)
    pack: bool                           # a Strata pack: another quantisation, never the same weights as a GGUF
    exe: str = ""                        # its engine program: a path, or "component:<name>" (an installed component)
    cwd: str = ""                        # the Terminal's folder it runs in (its name is the Terminal's version)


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


def token(weights: Weights | None) -> str:
    """The weights' identity in the stable mapping (logical name <-> runtime id <-> weights, RT-3): "gguf:" and the
    first 16 hex digits of the quick fingerprint, the same for two copies of one file whatever their names or
    folders (an Ollama blob and the GGUF a colibrì import was made from); "" = not known."""
    found = fingerprint(weights) if weights is not None else ""
    return f"gguf:{found[:16]}" if found else ""


def folder_token(path: str | os.PathLike | None) -> str:
    """A Hugging Face folder's identity (vLLM): "hf:" and its real path's name ("" = no folder)."""
    real = os.path.realpath(os.path.expanduser(str(path))) if path else ""
    return f"hf:{os.path.basename(real)}" if real and os.path.isdir(real) else ""


TWIN_SIZE_TOLERANCE = 0.15               # a twin's GGUF within this share of the model's size (an MTP head: one block)
TWIN_CAPABILITIES = ("tools", "thinking")   # what a twin must keep (vision: the turn stays on today's engine)


def _quant(value: Any) -> str:
    return str(value or "").strip().upper()


def twin_problem(model: Any, twin: Any, local: Any, weights: Weights | None, twin_weights: Weights | None) -> str:
    """
    Why the twin `local` (a llamacpp.local_models entry, its ModelInfo `twin`, its GGUF `twin_weights`) cannot stand
    for the Ollama model `model` (ModelInfo, its blob `weights`) on llama.cpp: "" = it can. Its answers must be of the
    same quality, so:
      - a speculative draft (its MTP head or a draft file): it changes no answer at temperature 0, every drafted token
        being checked by the model itself, and it is the twin's reason to be; without one llama.cpp reads the Ollama
        model's own file, the same weights;
      - no adapter applied (a LoRA changes the answers), the model's tools and thinking kept;
      - the same architecture and quantisation type (general.file_type, Ollama's quantization_level: Q4_K_M =
        Q4_K_M, IQ4_XS != Q8_0): another quantisation changes the answers in either direction, a choice of model
        for the owner, never a speed proposal; unknown = refused. Two files of one type may still mix their tensors
        differently (Unsloth's Q4_K_M keeps some in Q5_K / Q8_0): the proposal says that answers may differ slightly;
      - a file of about the same size (TWIN_SIZE_TOLERANCE): same_as naming a model of another size is a mistake.
    The very file of the model needs no check of architecture, quantisation or size.
    """
    if model is None or twin is None or local is None:
        return "not in the model list (its header is not read yet)"
    if not getattr(local, "draft_type", ""):
        return "it has no speculative draft: llama.cpp reads the Ollama model's own file instead"
    if getattr(local, "default_adapter", ""):
        return f"it applies the adapter {local.default_adapter}, which changes the answers"
    missing = [name for name in TWIN_CAPABILITIES if name in (getattr(model, "capabilities", None) or [])
               and name not in (getattr(twin, "capabilities", None) or [])]
    if missing:
        return f"it lacks {' and '.join(missing)}"
    if twin_weights is None or weights is None:
        return "its GGUF or the model's is not readable"
    if same_weights(weights, twin_weights):
        return ""
    architecture, twin_architecture = getattr(model, "architecture", ""), getattr(twin, "architecture", "")
    if (architecture or "") != (twin_architecture or ""):
        return f"another architecture ({twin_architecture or '?'}, the model is {architecture or '?'})"
    quant, twin_quant = _quant(getattr(model, "quantization", "")), _quant(getattr(twin, "quantization", ""))
    if not quant or not twin_quant:
        return "the quantisation of one of the two is not known"
    if quant != twin_quant:
        return f"another quantisation ({twin_quant}, the model is {quant}): another model"
    if abs(twin_weights.size - weights.size) > TWIN_SIZE_TOLERANCE * weights.size:
        return (f"its GGUF has {twin_weights.size / 1e9:.1f} GB, the model's {weights.size / 1e9:.1f} GB: a model "
                f"of another size")
    return ""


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


def strata_config(path: str | os.PathLike, model_id: str = "") -> StrataConfig | None:
    """A Strata run config (None: not readable, or not a run config: no "args" list or no "exe"). Its model file is
    the --pack of its args when it has one (a pack made from a GGUF), else --native / --model."""
    file = Path(os.path.expanduser(str(path)))
    try:
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("args"), list) or not data.get("exe"):
        return None
    args = [str(item) for item in data["args"]]
    flag_value = {flag: args[index + 1] for index, flag in enumerate(args[:-1]) if flag.startswith("--")}
    packed = flag_value.get("--pack", "")
    model_file = packed or next((flag_value[flag] for flag in STRATA_MODEL_FLAGS if flag in flag_value), "")
    pack = bool(packed) or model_file.lower().endswith(STRATA_PACK_SUFFIX)
    return StrataConfig(path=str(file), model_id=str(model_id or data.get("model_name") or ""), model_file=model_file,
                        weights=weights_of_file(model_file), pack=pack, exe=str(data.get("exe")),
                        cwd=str(data.get("cwd") or ""))


def strata_engine_versions(environ=None) -> list[str]:
    """The engine components Strata has installed (a run config's "component:<name>" is the newest of them): the
    folders <components>/[shapes/<shape>/]engine/<version>, where <components> is STRATA_COMPONENTS_DIR, else
    $XDG_DATA_HOME/strata/components, else ~/.local/share/strata/components. Another version measures again."""
    environ = os.environ if environ is None else environ
    data = Path(environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    root = Path(environ.get("STRATA_COMPONENTS_DIR") or data / "strata" / "components")
    found = [*root.glob("engine/*"), *root.glob("shapes/*/engine/*")]
    return sorted(str(path.relative_to(root)) for path in found if path.is_dir())


def strata_configs(model_path: str, model_id: str = "") -> list[StrataConfig]:
    """remote_models.strata.model_path: one run config (named model_id when set), or a folder of them (strata-*.json,
    each named by its own model_name)."""
    if not model_path:
        return []
    root = Path(os.path.expanduser(model_path))
    if root.is_file():
        found = strata_config(root, model_id)
        return [found] if found is not None else []
    try:
        children = sorted(child for child in root.iterdir() if STRATA_CONFIG.match(child.name) and child.is_file())
    except OSError:
        return []
    return [found for child in children if (found := strata_config(child)) is not None]


def pack_note(model: str, config: StrataConfig) -> str:
    """What an option and a proposal say of a Strata run config the owner declared another file of `model`."""
    kind = "a Strata pack, another quantisation" if config.pack else "another GGUF"
    return (f"Strata reads another file of {model}: {os.path.basename(config.model_file)} ({kind}), not the same "
            f"weights. Its answers differ: a faster measure is a change of quality as well as of speed.")


async def ollama_weights(ollama: Any, model: str, shown: dict | None = None) -> Weights | None:
    """The GGUF of an Ollama model (its blob, from /api/show), None when it cannot be read."""
    from engine.llm.backends.llamacpp.profile import gguf_path_from_show

    try:
        shown = shown if shown is not None else await ollama.show_model(model)
    except Exception as exc:                            # Ollama down, model gone: not known
        logger.debug("Weights of %s not read: %s", model, exc)
        return None
    return weights_of_file(gguf_path_from_show(shown or {}))


__all__ = ["COLIBRI_FORMAT", "ColibriImport", "EDGE_BYTES", "StrataConfig", "TWIN_CAPABILITIES", "TWIN_SIZE_TOLERANCE",
           "Weights", "colibri_import", "colibri_imports", "fingerprint", "hf_folder", "ollama_weights", "pack_note",
           "folder_token", "same_weights", "served_id", "strata_config", "strata_configs", "strata_engine_versions",
           "token", "twin_problem", "weights_of_file"]
