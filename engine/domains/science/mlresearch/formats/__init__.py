"""
Readers of the model and log files of the field, torch-free and WITHOUT EVER RUNNING CODE FROM A FILE:

  .safetensors       the JSON header: tensors, dtypes, shapes, parameter count, __metadata__
  .gguf              the header: metadata keys (large arrays such as the vocabulary only counted), tensors with
                     their ggml types and shapes, the parameter count, general.license / architecture / quantisation
  .pt .pth .ckpt .bin  PyTorch zip checkpoints (torch >= 1.6, Lightning included): data.pkl is read by a RESTRICTED
                     unpickler whose find_class never imports anything — every global becomes an inert placeholder
                     that only records its name — so tensors (dtype, shape) and the dict structure (state_dict,
                     optimizer, epoch, hyper-parameters) are listed while no object of the file is ever built. The
                     globals outside the tensor / container allowlist are reported: torch.load(weights_only=True)
                     would refuse them, and a file from an unknown source that needs them is refused for loading.
                     Legacy (non-zip) pickles are not parsed: they are reported as unsafe to load.
  .onnx              ModelProto (protobuf, read from a memory map): IR / opset versions, producer, inputs / outputs
                     with their shapes, the operator histogram, initializers and parameter count
  events.out.tfevents.*  TensorBoard event files (TFRecord frames, Event protobuf): the scalar series (simple_value
                     and the TF2 tensor scalars), first / last / min / max per tag

A minimal protobuf wire decoder (varint, 64-bit, length-delimited, 32-bit) serves ONNX and TensorBoard.
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, weights, checkpoints, protobuf, onnx_models, tensorboard_events, dispatch. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
import json
import math
import mmap
import pickle
import struct
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from engine.domains.science.mlresearch.formats.common import (
    FormatError, GGML_TYPES, GGUF_FILE_TYPES, MAX_ARRAY_KEEP, MAX_EVENTS, MAX_HEADER_BYTES, MAX_LISTED,
    MAX_PICKLE_BYTES, ONNX_TYPES, SAFETENSORS_BYTES, SAFE_GLOBALS, TORCH_STORAGES,
)
from engine.domains.science.mlresearch.formats.weights import (
    _GGUF_SCALARS, _Reader, _gguf_string, _gguf_value, read_gguf, read_safetensors,
)
from engine.domains.science.mlresearch.formats.checkpoints import (
    TensorStub, _Built, _SafeUnpickler, _materialise, _outline, _stand_in, _tensors, read_torch,
)
from engine.domains.science.mlresearch.formats.protobuf import _packed_ints, _signed, _text, _varint, fields
from engine.domains.science.mlresearch.formats.onnx_models import _onnx_value_info, read_onnx
from engine.domains.science.mlresearch.formats.tensorboard_events import _tensor_scalar, read_tensorboard
from engine.domains.science.mlresearch.formats.dispatch import inspect
