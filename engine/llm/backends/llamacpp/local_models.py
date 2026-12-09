"""
Plain GGUF models served by llama-server without Ollama (llamacpp.local_models, off / empty by default).

Each entry names a GGUF file, optional LoRA adapters, an optional speculative draft, the GPU layers and an optional
vision projector (mmproj, loaded while llamacpp.vision is on: switches.py). The draft is a file of its own
(draft: {type, path}: --spec-type <type> --model-draft <path>) or, for multi-token prediction, the MTP head inside the
model's own GGUF (draft: {type: mtp} with no path: --spec-type draft-mtp alone; llama.cpp b13043 runs it for qwen35 /
qwen35moe / qwen3next and others, the head being the extra block <arch>.nextn_predict_layers counts). MTP stays off
with more than one slot (llamacpp.parallel > 1) and a model with an MTP draft is text only (its mmproj ignored): the
combination is refused with a log line, never passed to llama-server. A DFlash-family drafter (dflash, dflash2,
dspark: a small block-diffusion model that reads the target's hidden states, llama.cpp docs/speculative.md) is a
file too; it runs whole on the GPU (--spec-draft-ngl 999) and, without n_max, drafts its trained block size less one
(<arch>.block_size of its header: 7 for Inkling-2-Mini's DFlash2). A type this llama-server does not list in --help
is never passed: the model runs without a draft and draft_plan says why. same_as names the Ollama model this GGUF is
another file of (the same base model and quantisation, e.g. with its MTP head): the engine selector then offers it as
that model's llama.cpp engine, measured and proposed by the calibration (engine/llm/engines/identity.py). One model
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
DRAFT_TYPES = ("draft-mtp", "draft-dflash", "draft-dflash2", "draft-dspark", "draft-eagle3", "draft-simple")
MTP = "draft-mtp"
EMBEDDED_DRAFT_TYPES = (MTP,)                                   # may live inside the model's own GGUF (no path)
DFLASH_FAMILY = ("draft-dflash", "draft-dflash2", "draft-dspark")   # block drafters fed by the target's hidden states
DRAFT_GPU_FLAGS = ("--spec-draft-ngl", "--gpu-layers-draft", "--n-gpu-layers-draft")   # -ngld, newest name first
NO_DRAFT = "none"                                               # draft.type: none = the draft file kept, not used

# Why a configured draft is not passed (draft_plan; Settings > Models shows it, the log line says it)
NOT_LISTED, NO_DRAFT_FLAG, NOT_READABLE, ONE_SLOT, NO_HEAD = ("not_listed", "no_model_draft", "not_readable",
                                                            "parallel", "no_head")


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
    draft_path: str = ""                                        # "" with an EMBEDDED_DRAFT_TYPES type = in the gguf
    draft_n_max: int = 0                                        # tokens drafted per step (0 = llamacpp.draft_max)
    draft_n_min: int = 0                                        # 0 = llama.cpp's default
    n_gpu_layers: int | None = None                             # None = planned from the free VRAM
    thinking: bool = True
    context: int = 0                                            # 0 = llamacpp.context / ollama.num_ctx
    mmproj: str = ""                                            # vision projector GGUF ("" = text only)
    same_as: str = ""                                           # the Ollama model this GGUF is another file of
                                                                # (engines/identity.twin_problem; "" = none)

    def adapter_ids(self) -> dict[str, int]:
        return {key: index for index, key in enumerate(self.adapters)}

    @property
    def draft_embedded(self) -> bool:
        """The draft is the model's own MTP head (no file of its own)."""
        return self.draft_type in EMBEDDED_DRAFT_TYPES and not self.draft_path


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
    draft_type, draft_path, n_max, n_min = _draft(name, raw.get("draft"))
    mmproj = _path(raw.get("mmproj"))
    if mmproj and draft_type == MTP:
        logger.warning("llamacpp.local_models.%s: an MTP draft and a projector (mmproj) together are not supported by "
                       "llama-server: the model is served text only, its mmproj ignored", name)
        mmproj = ""
    return LocalModel(name=str(name), gguf=_path(raw.get("gguf")), adapters=adapters, default_adapter=default,
                      draft_type=draft_type, draft_path=draft_path, draft_n_max=n_max, draft_n_min=n_min,
                      n_gpu_layers=_gpu_layers(raw.get("n_gpu_layers", "auto")),
                      thinking=bool(raw.get("thinking", True)), context=int(raw.get("context") or 0), mmproj=mmproj,
                      same_as=str(raw.get("same_as") or "").strip())


def _count(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def draft_type_name(value: Any) -> str:
    """A draft type as llama.cpp names it: mtp, dflash, ... = draft-mtp, draft-dflash, ...; none and "" unchanged."""
    text = str(value or "").strip().lower()
    return f"draft-{text}" if text and text != NO_DRAFT and not text.startswith("draft-") else text


def _draft(name: str, raw: Any) -> tuple[str, str, int, int]:
    """(type, path, n_max, n_min) of a draft: {type, path, n_max, n_min}; type mtp = draft-mtp; no type = no draft;
    no path = the model's own head, for an embedded type only."""
    draft = raw if isinstance(raw, dict) else {}
    draft_type, draft_path = draft_type_name(draft.get("type")), _path(draft.get("path"))
    draft_type = "" if draft_type == NO_DRAFT else draft_type
    if draft_type and draft_type not in DRAFT_TYPES:
        logger.warning("llamacpp.local_models.%s.draft.type %r is not one of %s: no draft", name, draft_type,
                       DRAFT_TYPES)
        draft_type = ""
    if draft_type and not draft_path and draft_type not in EMBEDDED_DRAFT_TYPES:
        logger.warning("llamacpp.local_models.%s.draft: %s needs a path (only %s may be inside the model's GGUF): "
                       "no draft", name, draft_type, EMBEDDED_DRAFT_TYPES)
        draft_type = ""
    if not draft_type:
        return "", "", 0, 0
    return draft_type, draft_path, _count(draft.get("n_max")), _count(draft.get("n_min"))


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


def has_mtp_head(model_info: dict | None) -> bool:
    """The GGUF carries a multi-token-prediction head: <arch>.nextn_predict_layers > 0 (the extra block whose
    blk.N.nextn.* tensors llama.cpp's draft-mtp reads)."""
    return any(key.endswith(".nextn_predict_layers") and _count(value) > 0 for key, value in (model_info or {}).items())


def trained_block_size(draft_info: dict | None) -> int:
    """A DFlash-family drafter's trained block size (<arch>.block_size of its header; 0 = not read)."""
    return max((_count(value) for key, value in (draft_info or {}).items() if key.endswith(".block_size")), default=0)


@dataclass(frozen=True)
class DraftPlan:
    """The model's own draft for one start: its llama-server args, or [] and why (one of the reasons above)."""
    args: list[str] = field(default_factory=list)
    reason: str = ""                                            # "" = used (or no draft configured)


def draft_plan(model: LocalModel, features, parallel: int = 1, model_info: dict | None = None,
               draft_max: int = 0, draft_info: dict | None = None) -> DraftPlan:
    """
    The model's own speculative draft, only with the options this build lists:
      a draft file          --spec-type <type> --model-draft <path>; a DFlash-family drafter also --spec-draft-ngl 999
                            (its whole on the GPU: it reads the target's hidden states from a device buffer)
      its own MTP head      --spec-type draft-mtp (no --model-draft: the head is in the model's GGUF), only when the
                            header (model_info, None = not read) says the GGUF has one
    then --spec-draft-n-max (the model's n_max, else draft_max, else a DFlash-family drafter's trained block size less
    one, from its header draft_info) and --spec-draft-n-min. An MTP draft with more than one slot (parallel > 1) is
    refused: llama-server's MTP context follows one sequence.
    """
    if not model.draft_type:
        return DraftPlan()
    if model.draft_type not in features.spec_types:
        logger.info("Draft %s of %s not used: this llama-server does not list it", model.draft_type, model.name)
        return DraftPlan(reason=NOT_LISTED)
    if model.draft_type == MTP and parallel > 1:
        logger.warning("MTP draft of %s not used: llamacpp.parallel is %d and MTP needs one slot (parallel: 1)",
                       model.name, parallel)
        return DraftPlan(reason=ONE_SLOT)
    if model.draft_embedded:
        if model_info is not None and not has_mtp_head(model_info):
            logger.warning("MTP draft of %s not used: its GGUF has no MTP head (no nextn_predict_layers)", model.name)
            return DraftPlan(reason=NO_HEAD)
        args = ["--spec-type", model.draft_type]
    elif not os.access(model.draft_path, os.R_OK):
        return DraftPlan(reason=NOT_READABLE)
    elif not features.has("--model-draft"):
        logger.info("Draft %s of %s not used: this llama-server does not list --model-draft", model.draft_type,
                    model.name)
        return DraftPlan(reason=NO_DRAFT_FLAG)
    else:
        args = ["--spec-type", model.draft_type, "--model-draft", model.draft_path]
        gpu_flag = next((flag for flag in DRAFT_GPU_FLAGS if features.has(flag)), None)
        if model.draft_type in DFLASH_FAMILY and gpu_flag:
            args += [gpu_flag, "999"]
    block = trained_block_size(draft_info) if model.draft_type in DFLASH_FAMILY else 0
    n_max = model.draft_n_max or max(0, int(draft_max or 0)) or max(0, block - 1)
    if n_max and features.has("--spec-draft-n-max"):
        args += ["--spec-draft-n-max", str(n_max)]
    if model.draft_n_min and features.has("--spec-draft-n-min"):
        args += ["--spec-draft-n-min", str(model.draft_n_min)]
    return DraftPlan(args)


def draft_args(model: LocalModel, features, parallel: int = 1, model_info: dict | None = None,
               draft_max: int = 0, draft_info: dict | None = None) -> list[str]:
    """The args of draft_plan ([] = no draft for this start)."""
    return draft_plan(model, features, parallel, model_info, draft_max, draft_info).args
