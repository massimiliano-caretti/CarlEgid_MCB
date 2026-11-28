"""
Plain GGUF models served by llama-server without Ollama (llamacpp.local_models, off / empty by default).

Each entry names a GGUF file, optional LoRA adapters, an optional speculative draft, the GPU layers and an optional
vision projector (mmproj, loaded while llamacpp.vision is on: switches.py). One model
answers to several names (aliases), all served by ONE llama-server process that loads every adapter unapplied
(--lora a,b --lora-init-without-apply); each request selects its adapter with the request's "lora" field (or, on a
build that refuses it, POST /lora-adapters before the request, serialised):

    <name>          the default adapter (default_adapter; none when it is empty)
    <name>-<key>    the adapter <key> (one alias per adapter)
    <name>-base     no adapter
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from engine.llm.backends.llamacpp.common import logger
from engine.llm.catalogue.model_registry import LLAMACPP_SOURCE as LOCAL_SOURCE   # noqa: F401 (ModelInfo.source)

BASE_SUFFIX = "base"
DRAFT_TYPES = ("draft-mtp", "draft-dflash", "draft-eagle3", "draft-simple")
NO_DRAFT = "none"                                               # draft.type: none = the draft file kept, not used


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class LocalModel:
    name: str
    gguf: str
    adapters: dict[str, str] = field(default_factory=dict)     # key -> GGUF path, in --lora order (= adapter id)
    default_adapter: str = ""
    draft_type: str = ""                                        # one of DRAFT_TYPES ("" = no draft)
    draft_path: str = ""
    n_gpu_layers: int | None = None                             # None = planned from the free VRAM
    thinking: bool = True
    context: int = 0                                            # 0 = llamacpp.context / ollama.num_ctx
    mmproj: str = ""                                            # vision projector GGUF ("" = text only)

    def adapter_ids(self) -> dict[str, int]:
        return {key: index for index, key in enumerate(self.adapters)}


def _path(value: Any) -> str:
    return os.path.expanduser(str(value or "").strip())


def _gpu_layers(value: Any) -> int | None:
    if isinstance(value, bool) or value in (None, "", "auto"):
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        logger.warning("llamacpp.local_models n_gpu_layers %r is not auto or a number: auto", value)
        return None


def parse_local_model(name: str, raw: Any) -> LocalModel | None:
    """One entry of llamacpp.local_models (None, with a warning, when it has no gguf)."""
    if not isinstance(raw, dict) or not str(raw.get("gguf") or "").strip():
        logger.warning("llamacpp.local_models.%s has no gguf path: ignored", name)
        return None
    adapters = {}
    for key, path in (raw.get("adapters") or {}).items():
        path = _path(path)
        if "," in path:                                         # --lora separates the files with commas
            logger.warning("Adapter %s of %s ignored: its path contains a comma", key, name)
        elif path:
            adapters[str(key)] = path
    default = str(raw.get("default_adapter") or "")
    if default and default not in adapters:
        logger.warning("llamacpp.local_models.%s.default_adapter %r is not one of its adapters: none", name, default)
        default = ""
    draft = raw.get("draft") if isinstance(raw.get("draft"), dict) else {}
    draft_type, draft_path = str(draft.get("type") or ""), _path(draft.get("path"))
    draft_type = "" if draft_type == NO_DRAFT else draft_type
    if draft_type and draft_type not in DRAFT_TYPES:
        logger.warning("llamacpp.local_models.%s.draft.type %r is not one of %s: no draft", name, draft_type,
                       DRAFT_TYPES)
        draft_type = ""
    return LocalModel(name=str(name), gguf=_path(raw.get("gguf")), adapters=adapters, default_adapter=default,
                      draft_type=draft_type if draft_path else "", draft_path=draft_path if draft_type else "",
                      n_gpu_layers=_gpu_layers(raw.get("n_gpu_layers", "auto")),
                      thinking=bool(raw.get("thinking", True)), context=int(raw.get("context") or 0),
                      mmproj=_path(raw.get("mmproj")))


def parse_local_models(raw: Any) -> dict[str, LocalModel]:
    models = {}
    for name, entry in (raw or {}).items() if isinstance(raw, dict) else ():
        model = parse_local_model(str(name), entry)
        if model is not None:
            models[model.name] = model
    return models


# --------------------------------------------------------------------------- #
# Aliases
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class LocalAlias:
    model: LocalModel
    adapter: str                                                # "" = no adapter


def local_aliases(models: dict[str, LocalModel]) -> dict[str, LocalAlias]:
    """Every name a local model answers to (see the module docstring)."""
    aliases: dict[str, LocalAlias] = {}
    for model in models.values():
        aliases[model.name] = LocalAlias(model, model.default_adapter)
        for key in model.adapters:
            aliases[f"{model.name}-{key}"] = LocalAlias(model, key)
        aliases[f"{model.name}-{BASE_SUFFIX}"] = LocalAlias(model, "")
    return aliases


def lora_selection(alias: LocalAlias) -> list[dict]:
    """The request's "lora" field: every loaded adapter, scale 1 for the chosen one and 0 for the others."""
    return [{"id": index, "scale": 1.0 if key == alias.adapter else 0.0}
            for key, index in alias.model.adapter_ids().items()]


# --------------------------------------------------------------------------- #
# Server arguments of a local model
# --------------------------------------------------------------------------- #

def local_args(model: LocalModel, features, template_file: str = "") -> list[str]:
    """Adapters (loaded, not applied), the thinking switch and the owner's chat template (UNS-13,
    engine/llm/catalogue/model_overrides.py; "" = the GGUF's own), only with the options this build lists."""
    args: list[str] = []
    if template_file and features.has("--chat-template-file"):
        args += ["--chat-template-file", template_file]
    readable = [path for path in model.adapters.values() if os.access(path, os.R_OK)]
    if model.adapters and features.has("--lora"):
        if len(readable) != len(model.adapters):               # a missing file would shift every adapter id
            logger.warning("Adapters of %s not loaded: some files are not readable", model.name)
        else:
            args += ["--lora", ",".join(readable)]
            if features.has("--lora-init-without-apply"):
                args += ["--lora-init-without-apply"]
    if not model.thinking and features.has("--chat-template-kwargs"):
        args += ["--chat-template-kwargs", json.dumps({"enable_thinking": False})]
    return args


def draft_args(model: LocalModel, features) -> list[str]:
    """The model's own speculative draft (--spec-type <type> -md <path>) when this build lists both."""
    if not model.draft_type or not os.access(model.draft_path, os.R_OK):
        return []
    if model.draft_type not in features.spec_types or not features.has("--model-draft"):
        logger.info("Draft %s of %s not used: this llama-server does not list it", model.draft_type, model.name)
        return []
    return ["--spec-type", model.draft_type, "--model-draft", model.draft_path]
