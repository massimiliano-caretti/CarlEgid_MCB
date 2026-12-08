"""
Optional accelerated backend for Mixture-of-Experts models that do not fit in VRAM.

Ollama splits a model that does not fit by WHOLE layers: the layers left in RAM
run attention, KV cache and experts on the CPU. llama.cpp's `llama-server` can
instead keep attention + KV cache of every layer on the GPU and move only the
expert tensors (the bulk of a MoE model, of which few are active per token) to
RAM (--n-cpu-moe / --cpu-moe / --override-tensor). For a MoE model larger than
the VRAM this is usually much faster.

Which experts stay in RAM (profile.plan_cpu_moe: how many; moe_placement.py: which): the GPU takes the experts with
the most benefit per byte first, i.e. of the layers that run the most times per token. An ordinary MoE runs every
layer once, so the first N layers keep theirs in RAM (--n-cpu-moe N, as llama.cpp does); a looped MoE (GGUF
<arch>.loop.start / .loop.end / .loop.count, e.g. inkling2_loop) gets its loop layers' experts on the GPU first, named
with --override-tensor. With experts in RAM, llama.cpp's op offload copies them to the GPU for prompt batches; when
those copies would not fit (a loop layer's copy is held across its passes) the server starts with --no-op-offload
(llamacpp.op_offload: auto | on | off). Both learned from the colibrì comparison measured on this computer
(docs/research/2026-12-07-colibri-compared.md).

The backend is OFF by default and opt-in per model (Settings > Models or
llamacpp.models in settings.yaml). It is used only when everything applies:
  - a `llama-server` binary is configured or on the PATH (nothing is downloaded);
  - the GGUF of the model can be reused from Ollama's blob store (readable file);
  - the model is MoE and does not fit in the VRAM available to it.
Otherwise, or if the server fails, the call goes to Ollama as before (with a warning).

It also serves the models the memory planner extends with YaRN beyond their native context
(agent.yarn: auto, off by default; engine/llm/residency/memory_planner/): Ollama does not expose the rope
scaling reliably, llama-server does (--rope-scaling yarn --rope-scale F --yarn-orig-ctx N). Those
models need no opt-in and need not be MoE; if the server is missing or fails, the extension is
dropped (the planner decides again without it) instead of sending an extended context to Ollama.

Speculative decoding (llamacpp.speculative: auto | off): when the installed llama-server lists the options in
--help, the server starts with a draft model (llamacpp.draft_model: a GGUF path or an Ollama model) or, without
one, with prompt-lookup n-gram speculation (--spec-type ngram-*): repetitive output (code edits that copy the
prompt) is drafted from the prompt itself and verified in one batch. Nothing is passed when the build does not
list the options. Ollama exposes no equivalent option today: `ollama serve --help` is checked and reported only.

Only chat calls of the opted-in models are routed here (see OllamaClient.dispatch);
embeddings and every other model stay on Ollama. The server is started lazily,
supervised (health check, restart after a crash, stop when idle or with the engine)
and stopped before every ComfyUI generation, like the Ollama models are unloaded.

Across a turn (turn_context.py, slot_state.py): a running turn that used the server holds it (no idle stop, no VRAM
given to another model between two steps), a server started inside a turn plans its context for the turn's learned
growth, and a restart the turn still needs saves and restores the slot's prompt cache. The residency policy counts
the served model as resident (engine/llm/residency/backend_resident.py), so side calls that do not fit beside it wait.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, server_args, openai_bridge, process, profile, backend. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
import asyncio
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import httpx

from engine.core.i18n import msg
from engine.llm.context.context_plan import CONTEXT_STEP, HEADROOM_RATIO, round_context
from engine.llm.context.kv_cache import KvLayout, attention_widths_from_tensors, kv_layout

from engine.llm.backends.llamacpp.common import (
    BackendBusy,
    BackendUnavailable,
    DOCS_URL,
    LOAD_ERROR,
    MB,
    ModelIncompatible,
    logger,
)
from engine.llm.backends.llamacpp.server_args import (
    NGRAM_SPEC_TYPES,
    OLLAMA_SPECULATION_HINTS,
    OPTION_NAMES,
    SPEC_TYPE_VALUE,
    ServerFeatures,
    _spec_types,
    build_server_args,
    free_port,
    ollama_speculation_options,
    parse_help,
    speculation_args,
)
from engine.llm.backends.llamacpp.openai_bridge import (
    StreamMapper,
    _ollama_tool_calls,
    openai_payload,
    to_openai_messages,
)
from engine.llm.backends.llamacpp.process import (
    BINARY_NAME,
    CRASH_WINDOW_S,
    Detection,
    HEALTH_POLL_S,
    MAX_CRASHES,
    MAX_LOG_TAIL,
    _mtime,
    _program_output,
    find_binary,
)
from engine.llm.backends.llamacpp.profile import (
    CACHE_BYTES_PER_ELEMENT,
    EXPERT_TENSOR,
    GGML_TYPE_SIZES,
    LAYER_TENSOR,
    ModelProfile,
    _elements,
    auto_reserve_mb,
    compute_buffer_bytes,
    gguf_path_from_show,
    kv_cache_bytes,
    plan_cpu_moe,
    profile_from_show,
    tensor_bytes,
)
from engine.llm.backends.llamacpp.turn_context import TurnContextMixin, speed_context
from engine.llm.backends.llamacpp.slot_state import SlotStateMixin
from engine.llm.backends.llamacpp.backend import (
    LlamaCppBackend,
    attach_llamacpp_backend,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "CONVENTIONAL_BINARIES": "process",
    "LlamaServerProcess": "process",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
