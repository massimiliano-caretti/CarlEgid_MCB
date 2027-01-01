"""
Engine side of the optional directional steering backend (torch-free).

Steered models are Hugging Face folders (safetensors) registered by the owner in Settings > Steering
(or steering.models in settings.yaml), each with an optional direction file (.f32 ds4-compatible,
.npy or .safetensors), its scales and the decoder layers it applies to. They appear in the model selector as "<name>:steered", or under their plain
name when no direction is set (a fine-tuning run's adapter chatted with as it is, FEAT-3). Only chat calls of these models are
routed here (OllamaClient.backends); every other model, and everything when no steered model is
registered, stays on Ollama exactly as before.

The model runs in a separate worker process (engine/llm/activation_steering/worker.py) started with the Python of
an environment that has torch + transformers: started at the first use, stopped when idle and before
every ComfyUI generation (GPU release hook), refused with a clear message when it would not fit in
the VRAM. The steering scale can change while an answer is generated (live slider): the new value
applies from the next token.

Research lab (owner, Settings > Steering): build a direction from target / contrast prompts and
compare scales on fixed prompts, with the loaded model of the worker. Both hold the same GPU
coordination as an answer (shared GPU use, one job at a time per worker) and are refused while a
chat answer is being written.

Steering is meant for style and behaviour (verbosity, tone, formality). Refusal ablation is not a
supported use.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: models, worker_process, registry, lab, steering_backend. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import asyncio
import glob
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import httpx

from engine.core.i18n import msg
from engine.llm.activation_steering.chat_format import OutputSplitter, to_template_messages
from engine.llm.activation_steering.directions import SUFFIXES, DirectionFileError, LayerSpecError, check_size, parse_layers, read_metadata
from engine.llm.activation_steering.model_files import ModelFolder, ModelFolderError, read_model_folder

from engine.llm.activation_steering.backend.models import (
    DEVICES, DURATIONS, PROJECT_ROOT, QUANTIZATIONS, SCALE_LIMIT, SUFFIX, SteeredModel, SteeringError, TOKEN_HEADER,
    logger, model_name, plain_name, steered_name, _NeverRaised, _chunk, _error_text, _stop_quietly,
)
from engine.llm.activation_steering.backend.worker_process import (
    WorkerProcess, find_worker_python, free_port, _transformers_version, _version,
)
from engine.llm.activation_steering.backend.registry import (
    RegistryMixin,
)
from engine.llm.activation_steering.backend.lab import (
    LabMixin,
)
from engine.llm.activation_steering.backend.steering_backend import (
    SteeringBackend, attach_steering_backend,
)
